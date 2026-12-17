"""SSH/SFTP stick executor.

The executor carries out a delivery plan on the device the stick is plugged into: it
hashes files in one remote command, copies audio on the stick, receives files into
staging over SFTP, and installs them by atomic rename. Planning lives in
:mod:`music_manager.usb.delivery`; the stick-level contract is in
:mod:`music_manager.usb.executor`.
"""

from __future__ import annotations

import hashlib
import re
import stat
import uuid
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from paramiko import SFTPClient, SSHClient

from ..config import UsbDeviceConfig
from .executor import MARKER, DeliveryError, stick_lock
from .plan import STAGING, staged

_CHUNK = 1024 * 1024


class SshExecutor:
    """Stick operations over an SFTP session rooted at the device."""

    def __init__(self, sftp: SFTPClient, root: str) -> None:
        self.sftp = sftp
        self.root = root
        self._replace_checked = False

    def list_sticks(self) -> tuple[str, ...]:
        return (self.root,)

    def enter_stick(self, mark: bool) -> uuid.UUID | None:
        return enter_stick(self.sftp, self.root, mark=mark)

    def read(self, name: str) -> bytes:
        return _read(self.sftp, name)

    def hash(self, names: tuple[str, ...]) -> dict[str, str]:
        return remote_hashes(self.sftp, names)

    def copy_on_stick(self, copies: Mapping[str, tuple[str, str]]) -> list[str]:
        return _copy_on_stick(self.sftp, copies)

    def receive(self, source: Path, name: str, sha256: str) -> None:
        target = staged(name)
        _make_dirs(self.sftp, PurePosixPath(target), set())
        _upload(self.sftp, source, target, sha256)

    def install(self, name: str, sha256: str, *, database: bool = False) -> None:
        _make_dirs(self.sftp, PurePosixPath(name), set())
        if database and not self._replace_checked:
            _check_replace(self.sftp, name, set())
            self._replace_checked = True
        source = staged(name)
        digest = remote_hashes(self.sftp, (source,)).get(source)
        if digest is None:
            raise DeliveryError(f"Staged file is missing: {name}")
        if digest != sha256:
            raise DeliveryError(f"Staged file does not match the plan: {name}")
        self.sftp.posix_rename(source, name)

    def remove_staging(self) -> None:
        _remove_tree(self.sftp, STAGING)


@contextmanager
def session(device: UsbDeviceConfig, state_dir: Path) -> Generator[SFTPClient]:
    """SFTP to the device, pinned to its known host key; one session per state directory."""
    with stick_lock(state_dir), SSHClient() as ssh:
        ssh.load_host_keys(str(device.known_hosts))
        ssh.connect(
            device.host,
            port=device.port,
            username=device.user,
            key_filename=str(device.key_file),
            look_for_keys=False,
            allow_agent=False,
            timeout=15,
        )
        with ssh.open_sftp() as sftp:
            channel = sftp.get_channel()
            assert channel is not None
            channel.settimeout(60)
            yield sftp


def enter_stick(sftp: SFTPClient, root: str, *, mark: bool) -> uuid.UUID | None:
    """Enter the stick at ``root`` and return the ID in its marker, writing one if ``mark``."""
    sftp.chdir(root)
    try:
        with sftp.open(MARKER, "rb") as stream:
            return uuid.UUID(stream.read(64).decode().strip())
    except FileNotFoundError:
        if not mark:
            return None
    stick = uuid.uuid4()
    with sftp.open(MARKER, "wx") as stream:
        stream.write(f"{stick}\n")
    return stick


def _upload(sftp: SFTPClient, source: Path, name: str, sha256: str) -> None:
    temp = str(PurePosixPath(name).with_name(f".playlist-sync-{sha256[:32]}.part"))
    digest = hashlib.sha256()
    try:
        with source.open("rb") as local, sftp.open(temp, "wb") as remote:
            remote.set_pipelined(True)
            while block := local.read(_CHUNK):
                digest.update(block)
                remote.write(block)
        if digest.hexdigest() != sha256:
            raise DeliveryError(f"Source changed since the build; rebuild: {source}")
        # Plain SFTP rename needs a hard link, which FAT32 lacks.
        sftp.posix_rename(temp, name)
    finally:
        if _mode(sftp, temp) is not None:
            sftp.remove(temp)


def remote_hashes(sftp: SFTPClient, names: tuple[str, ...]) -> dict[str, str]:
    """SHA-256 of stick files, hashed on the device in one command; absent files are omitted."""
    command = (
        "command -v sha256sum >/dev/null || exit 1; "
        'while IFS= read -r path; do if [ -e "$path" ]; then '
        '[ -f "$path" ] && sha256sum < "$path" || exit 1; '
        "else echo -; fi; done"
    )
    rows = _remote_command(sftp, command, _paths(sftp, names)).splitlines()
    if len(rows) != len(names):
        raise DeliveryError("Unexpected number of stick file hashes")
    hashes: dict[str, str] = {}
    for name, row in zip(names, rows, strict=True):
        if row == "-":
            continue
        match = re.fullmatch(r"([0-9a-f]{64})\s+-", row)
        if match is None:
            raise DeliveryError(f"Invalid stick file hash for {name}")
        hashes[name] = match[1]
    return hashes


def _copy_on_stick(sftp: SFTPClient, copies: Mapping[str, tuple[str, str]]) -> list[str]:
    """Copy, verify and rename each target from its stick source; return targets that failed."""
    names = tuple(copies)
    stdin = b""
    for name in names:
        source, digest = copies[name]
        temp = str(PurePosixPath(name).with_name(f".playlist-sync-{digest[:32]}.part"))
        stdin += _paths(sftp, (source, temp, name)) + f"{digest}\n".encode()
    command = (
        "while IFS= read -r src && IFS= read -r tmp && IFS= read -r dst && IFS= read -r sum; do "
        'mkdir -p "${dst%/*}" && cp "$src" "$tmp" && got=$(sha256sum < "$tmp") || exit 1; '
        'if [ "${got%% *}" = "$sum" ]; then mv -f "$tmp" "$dst" || exit 1; echo ok; '
        'else rm -f "$tmp"; echo bad; fi; done'
    )
    status = _remote_command(sftp, command, stdin).splitlines()
    if len(status) != len(names) or set(status) - {"ok", "bad"}:
        raise DeliveryError("Unexpected result from copying audio on the stick")
    return [name for name, row in zip(names, status, strict=True) if row == "bad"]


def _paths(sftp: SFTPClient, names: tuple[str, ...]) -> bytes:
    root = sftp.getcwd()
    assert root is not None
    if any("\n" in name for name in names):
        raise DeliveryError("Stick paths cannot contain newlines")
    return "".join(f"{PurePosixPath(root) / name}\n" for name in names).encode()


def _remote_command(sftp: SFTPClient, command: str, stdin: bytes) -> str:
    sftp_channel = sftp.get_channel()
    assert sftp_channel is not None
    transport = sftp_channel.get_transport()
    with transport.open_session(timeout=15) as channel:
        channel.settimeout(120)
        channel.set_combine_stderr(True)
        channel.exec_command(command)
        channel.sendall(stdin)
        channel.shutdown_write()
        with channel.makefile("rb") as output:
            result = output.read().decode(errors="replace")
        if channel.recv_exit_status() != 0:
            raise DeliveryError(f"Stick command failed over SSH: {result.strip()}")
        return result


def _check_replace(sftp: SFTPClient, activation: str, made: set[str]) -> None:
    """Database-last publication relies on atomic replacement; prove it before sending."""
    _make_dirs(sftp, PurePosixPath(activation), made)
    parent = PurePosixPath(activation).parent
    new, old = (str(parent / f".playlist-sync-probe-{name}") for name in ("new", "old"))
    try:
        for path, value in ((new, b"new"), (old, b"old")):
            with sftp.open(path, "wb") as stream:
                stream.write(value)
        sftp.posix_rename(new, old)
        with sftp.open(old, "rb") as stream:
            if stream.read() != b"new":
                raise DeliveryError("The SFTP server cannot replace an existing file")
    finally:
        for path in (new, old):
            if _mode(sftp, path) is not None:
                sftp.remove(path)


def _read(sftp: SFTPClient, name: str) -> bytes:
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = name + suffix
        try:
            attrs = sftp.lstat(sidecar)
        except FileNotFoundError:
            continue
        if suffix == "-journal" and attrs.st_size == 0:
            continue
        raise DeliveryError(f"{sidecar} is present: the library was not closed cleanly")
    with sftp.open(name, "rb") as stream:
        stream.prefetch()
        return stream.read()


def _mode(sftp: SFTPClient, name: str) -> int | None:
    try:
        return sftp.lstat(name).st_mode
    except FileNotFoundError:
        return None


def _make_dirs(sftp: SFTPClient, path: PurePosixPath, made: set[str]) -> None:
    for parent in reversed(path.parents):
        name = str(parent)
        if name == "." or name in made:
            continue
        mode = _mode(sftp, name)
        if mode is None:
            sftp.mkdir(name)
        elif not stat.S_ISDIR(mode):
            raise DeliveryError(f"Not a directory on the stick: {name}")
        made.add(name)


def _remove_tree(sftp: SFTPClient, path: str) -> None:
    try:
        entries = sftp.listdir_attr(path)
    except FileNotFoundError:
        return
    for entry in entries:
        child = f"{path}/{entry.filename}"
        if stat.S_ISDIR(entry.st_mode or 0):
            _remove_tree(sftp, child)
        else:
            sftp.remove(child)
    sftp.rmdir(path)
