"""Stick executor contract and the local implementation for a mounted stick.

The executor is the only code that touches the stick. It carries out a
:class:`~music_manager.usb.plan.DeliveryPlan` operation by operation and reports what it
did; the SSH/SFTP implementation lives in :mod:`music_manager.usb.sftp`.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import shutil
import uuid
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

from .plan import STAGING, staged

MARKER = ".playlist-sync-stick"
_CHUNK = 1024 * 1024


class DeliveryError(RuntimeError):
    """Raised when delivery must stop without replacing the stick's library."""


class Executor(Protocol):
    """Operations a stick executor must provide; both local and SSH implement them."""

    root: str

    def list_sticks(self) -> tuple[str, ...]:
        """Stick roots this executor can reach; discovery itself stays downstream."""
        ...

    def enter_stick(self, mark: bool) -> uuid.UUID | None:
        """Enter the stick root and return its marker UUID, writing one when ``mark``."""
        ...

    def read(self, name: str) -> bytes:
        """Read a stick file, refusing a library that was not closed cleanly."""
        ...

    def hash(self, names: tuple[str, ...]) -> dict[str, str]:
        """SHA-256 of each existing stick file; absent files are omitted."""
        ...

    def copy_on_stick(self, copies: Mapping[str, tuple[str, str]]) -> list[str]:
        """Copy and verify each target from its stick source; return targets that failed."""
        ...

    def receive(self, source: Path, name: str, sha256: str) -> None:
        """Send a host file into staging for ``name``, verifying the source hash."""
        ...

    def install(self, name: str, sha256: str, *, database: bool = False) -> None:
        """Verify the staged hash and rename it into place."""
        ...

    def remove_staging(self) -> None:
        """Remove the staging tree after a completed delivery."""
        ...


class LocalExecutor:
    """Plain file operations on a mounted stick."""

    def __init__(self, root: str | Path) -> None:
        self.path = Path(root)
        self.root = str(self.path.resolve())

    def list_sticks(self) -> tuple[str, ...]:
        return (self.root,)

    def enter_stick(self, mark: bool) -> uuid.UUID | None:
        marker = self.path / MARKER
        try:
            return uuid.UUID(marker.read_text().strip())
        except FileNotFoundError:
            if not mark:
                return None
        stick = uuid.uuid4()
        with marker.open("x") as stream:
            stream.write(f"{stick}\n")
        return stick

    def read(self, name: str) -> bytes:
        path = self.path / name
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = path.with_name(path.name + suffix)
            if not sidecar.exists():
                continue
            if suffix == "-journal" and sidecar.stat().st_size == 0:
                continue
            raise DeliveryError(f"{name}{suffix} is present: the library was not closed cleanly")
        return path.read_bytes()

    def hash(self, names: tuple[str, ...]) -> dict[str, str]:
        digests: dict[str, str] = {}
        for name in names:
            path = self.path / name
            if path.is_file():
                digests[name] = _file_sha256(path)
        return digests

    def copy_on_stick(self, copies: Mapping[str, tuple[str, str]]) -> list[str]:
        failed: list[str] = []
        for target, (source, sha256) in copies.items():
            origin, destination = self.path / source, self.path / target
            if not origin.is_file():
                failed.append(target)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            temp = destination.with_name(f".playlist-sync-{sha256[:32]}.part")
            shutil.copyfile(origin, temp)
            if _file_sha256(temp) != sha256:
                temp.unlink()
                failed.append(target)
                continue
            _durable_replace(temp, destination)
        return failed

    def receive(self, source: Path, name: str, sha256: str) -> None:
        target = self.path / staged(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f".{target.name}.part")
        digest = hashlib.sha256()
        with source.open("rb") as local, temp.open("wb") as remote:
            while block := local.read(_CHUNK):
                digest.update(block)
                remote.write(block)
        if digest.hexdigest() != sha256:
            temp.unlink()
            raise DeliveryError(f"Source changed since the build; rebuild: {source}")
        _durable_replace(temp, target)

    def install(self, name: str, sha256: str, *, database: bool = False) -> None:
        source = self.path / staged(name)
        if not source.is_file():
            raise DeliveryError(f"Staged file is missing: {name}")
        if _file_sha256(source) != sha256:
            raise DeliveryError(f"Staged file does not match the plan: {name}")
        target = self.path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target)
        _sync_dir(target.parent)

    def remove_staging(self) -> None:
        shutil.rmtree(self.path / STAGING, ignore_errors=True)


@contextmanager
def stick_lock(state_dir: Path) -> Generator[None]:
    """Exclude other runs on the same stick identity, whatever the transport."""
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state_dir / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _durable_replace(temp: Path, target: Path) -> None:
    """Rename ``temp`` over ``target`` only once its bytes and the rename are on disk."""
    with temp.open("rb") as stream:
        os.fsync(stream.fileno())
    os.replace(temp, target)
    _sync_dir(target.parent)


def _sync_dir(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
