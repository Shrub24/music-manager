"""Plan USB delivery on the host and run the plan through a stick executor.

Planning decides every operation from the generation, the stick's current contents and
the per-stick records; execution only carries the plan out. Both halves share the
executor contract so the same plan can run locally, over SSH, or in the app.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

from .executor import DeliveryError, Executor
from .generation import Generation
from .plan import AudioCounts, DeliveryPlan, Operation, OperationResult, staged


@dataclass(frozen=True)
class PushResult:
    files: tuple[str, ...]
    bytes: int
    applied: bool
    audio_reused: int
    audio_missing: int
    audio_changed: int
    audio_copied: int
    plan: DeliveryPlan | None = None


@dataclass(frozen=True)
class PullResult:
    snapshot: Path
    sha256: str
    changed: bool


class StickState:
    """What was installed on one stick, plus every database delivered to or pulled from it."""

    def __init__(self, state_dir: Path, stick: uuid.UUID | None, format: str = "engine") -> None:
        self.identity = stick
        self.stick = state_dir / (str(stick) if stick is not None else "unmarked")
        self.path = self.stick
        if format != "engine":
            self.path /= format
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)

    def hashes(self, record: str) -> dict[str, str]:
        path = self.path / record
        if not path.is_file():
            return {}
        return cast(dict[str, str], json.loads(path.read_text())["files"])

    def record(self, record: str, files: Mapping[str, str | tuple[str | None, str]]) -> None:
        _write(self.path / record, json.dumps({"files": dict(files)}).encode())

    def audio_index(self) -> dict[str, str]:
        """Stick paths by SHA-256 of the audio verified on this stick, across every format."""
        index: dict[str, str] = {}
        for record in (*self.stick.glob("audio.json"), *self.stick.glob("*/audio.json")):
            files = cast(dict[str, str], json.loads(record.read_text())["files"])
            index.update({digest: name for name, digest in files.items()})
        return index

    def accept(self, sha256: str) -> None:
        """Allow the next push to replace this stick database, whose edits were reviewed."""
        _write(self.path / "reviewed", sha256.encode())

    def accepted(self) -> str | None:
        record = self.path / "reviewed"
        return record.read_text() if record.is_file() else None

    def save_preview(self, document: Mapping[str, object]) -> None:
        """Remember the last preview run's plan so its apply can name it."""
        _write(self.path / "preview.json", json.dumps(dict(document)).encode())

    def preview(self) -> dict[str, object] | None:
        path = self.path / "preview.json"
        return None if not path.is_file() else cast(dict[str, object], json.loads(path.read_text()))

    def database(self, sha256: str) -> Path:
        return self.path / "databases" / f"{sha256}.db"

    def keep(self, data: bytes) -> tuple[str, Path]:
        digest = hashlib.sha256(data).hexdigest()
        path = self.database(digest)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        if not path.is_file():
            _write(path, data)
        return digest, path


def pull(executor: Executor, state: StickState, activation: str) -> PullResult:
    digest, snapshot = state.keep(executor.read(activation))
    return PullResult(snapshot, digest, digest != state.hashes("installed.json").get(activation))


def plan_delivery(
    executor: Executor,
    generation: Generation,
    state: StickState,
    *,
    reviewed: str | None = None,
    rescan: bool = False,
    preview: bool = False,
) -> DeliveryPlan:
    """Decide the operations for one generation, without writing to the stick.

    ``reviewed`` is the SHA-256 of a stick database that may be replaced although it is
    not the one this tool installed.
    """
    previous = state.hashes("installed.json")
    pending_file = state.path / "pending.json"
    pending = (
        cast(dict[str, list[str | None]], json.loads(pending_file.read_text())["files"])
        if pending_file.is_file()
        else {}
    )
    desired = {name: entry.sha256 for name, entry in generation.files.items()}
    databases: dict[str, str | None] = {}
    switching: dict[str, tuple[str | None, str]] = {}
    for name in generation.activation:
        digest: str | None = None
        try:
            data = executor.read(name)
        except FileNotFoundError:
            pass
        else:
            digest = hashlib.sha256(data).hexdigest()
            copy = state.keep(data)
            known = (previous.get(name), *pending.get(name, ()))
            if len(generation.activation) == 1:
                known += (reviewed, state.accepted())
            if digest not in known:
                raise DeliveryError(
                    f"The stick database {name} is not the one last installed; saved it to {copy}. "
                    "Review its edits before replacing it."
                    + (
                        f" Engine database SHA-256: {digest}"
                        if len(generation.activation) == 1
                        else ""
                    )
                )
        databases[name] = digest
        switching[name] = (digest, desired[name])

    media = tuple(name for name, entry in generation.files.items() if entry.source is not None)
    audio_cache = "audio.json"
    scan = state.path / "audio-scan.json"
    key = hashlib.sha256(
        json.dumps(
            [executor.root, switching, {name: desired[name] for name in media}], sort_keys=True
        ).encode()
    ).hexdigest()
    saved = (
        cast(dict[str, dict[str, str]], json.loads(scan.read_text())).get(key)
        if media and not rescan and scan.is_file()
        else None
    )
    digests = saved if saved is not None else {} if rescan else state.hashes(audio_cache)
    to_hash = tuple(name for name in media if name not in digests) if saved is None else ()
    if to_hash:
        digests.update(executor.hash(to_hash))
    digests = {name: digests[name] for name in media if name in digests}
    missing = sum(name not in digests for name in media)
    changed = sum(name in digests and digests[name] != desired[name] for name in media)
    reused = len(media) - missing - changed
    index = state.audio_index() | {digest: name for name, digest in digests.items()}
    # Audio another format already holds is copied on the stick instead of sent again.
    copies = {
        name: index[desired[name]]
        for name in media
        if digests.get(name) != desired[name] and index.get(desired[name], name) != name
    }
    assets = sorted(
        name
        for name, entry in generation.files.items()
        if name not in generation.activation
        and name not in copies
        and (
            digests.get(name) != desired[name]
            if entry.source is not None
            else previous.get(name) != desired[name] or name in pending
        )
    )
    analysis = tuple(name for name in assets if name.startswith("PIONEER/USBANLZ/"))
    found = executor.hash(analysis) if analysis else {}
    for name in (*assets, *copies):
        if name not in analysis:
            switching[name] = (previous.get(name), desired[name])
            continue
        digest = found.get(name)
        if digest not in (None, previous.get(name), desired[name], *pending.get(name, ())):
            raise DeliveryError(f"Pioneer analysis has changed on the stick: {name}")
        if digest == desired[name]:
            assets.remove(name)
        switching[name] = (digest, desired[name])

    if preview and media:
        _write(scan, json.dumps({key: digests}).encode())

    changed_databases = [name for name in generation.activation if databases[name] != desired[name]]
    received = (*assets, *changed_databases)
    waiting = executor.hash(tuple(staged(name) for name in received)) if received else {}
    operations: list[Operation] = []
    for name in assets:
        entry = generation.files[name]
        if waiting.get(staged(name)) != entry.sha256:
            operations.append(_send(generation, name))
        operations.append(Operation("install", name, entry.sha256, previous=previous.get(name)))
    for name in copies:
        entry = generation.files[name]
        operations.append(
            Operation(
                "copy",
                name,
                desired[name],
                source=copies[name],
                fallback=str(generation.local(name)),
                size=entry.size,
            )
        )
    for name in changed_databases:
        entry = generation.files[name]
        if waiting.get(staged(name)) != entry.sha256:
            operations.append(_send(generation, name))
        operations.append(
            Operation(
                "install",
                name,
                entry.sha256,
                previous=switching[name][0],
                database=True,
            )
        )
    return DeliveryPlan(
        stick=state.identity,
        databases=databases,
        audio=AudioCounts(reused, missing, changed, len(copies)),
        operations=tuple(operations),
    )


def execute(
    executor: Executor,
    plan: DeliveryPlan,
    state: StickState,
    generation: Generation,
    *,
    progress: Callable[[str, int, int], None] | None = None,
) -> DeliveryPlan:
    """Carry out ``plan`` in order, recording a result per operation."""
    present = executor.hash(tuple(plan.databases)) if plan.databases else {}
    for name, planned in plan.databases.items():
        if present.get(name) != planned:
            raise DeliveryError(f"{name} changed after planning; preview again")

    results: list[OperationResult] = []
    if not plan.operations:
        executor.remove_staging()
        state.record(
            "installed.json", {name: entry.sha256 for name, entry in generation.files.items()}
        )
        (state.path / "pending.json").unlink(missing_ok=True)
        return plan
    switching = {
        operation.target: (operation.previous, operation.sha256)
        for operation in plan.operations
        if operation.kind == "install"
    }
    # SFTP renames are atomic individually, not as a group.
    state.record("pending.json", switching)
    media = tuple(name for name, entry in generation.files.items() if entry.source is not None)
    (state.path / "audio-scan.json").unlink(missing_ok=True)
    total = sum(operation.size for operation in plan.operations if operation.kind == "send")
    sent = 0
    audio_recorded = False
    for operation in plan.operations:
        if operation.kind == "copy":
            if progress is not None:
                progress("Copying audio on the stick", sent, total)
            failed = executor.copy_on_stick(
                {operation.target: (operation.source or "", operation.sha256)}
            )
            if failed:
                if operation.fallback is None:
                    raise DeliveryError(f"Could not copy on the stick: {operation.target}")
                executor.receive(Path(operation.fallback), operation.target, operation.sha256)
                executor.install(operation.target, operation.sha256)
        elif operation.kind == "send":
            if progress is not None:
                progress("Transferring assets", sent, total)
            if operation.source is None:
                raise DeliveryError(f"No source for {operation.target}")
            executor.receive(Path(operation.source), operation.target, operation.sha256)
            if operation.database:
                state.keep(generation.local(operation.target).read_bytes())
            sent += operation.size
        else:
            if operation.database and media and not audio_recorded:
                state.record("audio.json", _audio_cache(generation))
                audio_recorded = True
            if progress is not None:
                stage = "Publishing library" if operation.database else "Installing assets"
                progress(stage, sent, total)
            executor.install(operation.target, operation.sha256, database=operation.database)
        results.append(OperationResult(operation.kind, operation.target, "done", operation.sha256))
    if media and not audio_recorded:
        state.record("audio.json", _audio_cache(generation))
    executor.remove_staging()
    state.record("installed.json", {name: entry.sha256 for name, entry in generation.files.items()})
    (state.path / "pending.json").unlink(missing_ok=True)
    return replace(plan, results=tuple(results))


def push(
    executor: Executor,
    generation: Generation,
    state: StickState,
    *,
    apply: bool,
    reviewed: str | None = None,
    rescan: bool = False,
    confirm: Callable[[PushResult], bool] | None = None,
    progress: Callable[[str, int, int], None] | None = None,
    register: Callable[[], StickState] | None = None,
) -> PushResult:
    plan = plan_delivery(
        executor, generation, state, reviewed=reviewed, rescan=rescan, preview=not apply
    )
    preview = _result(plan)
    if not apply:
        return preview
    if confirm is not None and not confirm(preview):
        return replace(preview, applied=False)
    if register is not None:
        state = register()
    plan = execute(executor, plan, state, generation, progress=progress)
    return replace(preview, applied=bool(preview.files), plan=plan)


def _audio_cache(generation: Generation) -> dict[str, str]:
    return {
        name: entry.sha256 for name, entry in generation.files.items() if entry.source is not None
    }


def _send(generation: Generation, name: str) -> Operation:
    entry = generation.files[name]
    return Operation(
        "send", name, entry.sha256, source=str(generation.local(name)), size=entry.size
    )


def _result(plan: DeliveryPlan) -> PushResult:
    files = tuple(
        dict.fromkeys(
            operation.target
            for operation in plan.operations
            if operation.kind in ("copy", "install")
        )
    )
    size = sum(operation.size for operation in plan.operations if operation.kind == "send")
    return PushResult(
        files,
        size,
        False,
        plan.audio.reused,
        plan.audio.missing,
        plan.audio.changed,
        plan.audio.copied,
        plan,
    )


def _write(path: Path, data: bytes) -> None:
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_bytes(data)
    os.replace(temp, path)
