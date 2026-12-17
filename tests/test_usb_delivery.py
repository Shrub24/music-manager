"""Shared delivery contract: the same plan behaviour through every executor."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest

from music_manager.usb import generation
from music_manager.usb.delivery import StickState, execute, plan_delivery, push
from music_manager.usb.executor import DeliveryError, Executor, LocalExecutor
from music_manager.usb.generation import Entry, Generation
from music_manager.usb.plan import staged
from music_manager.usb.sftp import SshExecutor

DATABASE = "Engine Library/Database2/m.db"
SECOND_DATABASE = "Engine Library/Database2/other.db"
AUDIO = "Engine Library/Music/one.mp3"


@dataclass
class Harness:
    executor: Executor
    root: Path

    def read(self, name: str) -> bytes:
        return (self.root / name).read_bytes()

    def write(self, name: str, data: bytes) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def corrupt(self, name: str) -> None:
        self.write(staged(name), b"corrupt")


@pytest.fixture(params=["local", "ssh"])
def harness(request: pytest.FixtureRequest, tmp_path: Path) -> Harness:
    if request.param == "local":
        root = tmp_path / "stick"
        root.mkdir()
        result = Harness(LocalExecutor(root), root)
    else:
        client, root = request.getfixturevalue("raw_stick")
        result = Harness(SshExecutor(client, str(root)), root)
    result.executor.enter_stick(mark=True)
    return result


def _generation(
    tmp_path: Path,
    *,
    database: bytes = b"database-one",
    audio: bytes = b"one",
    second_database: bytes | None = None,
) -> Generation:
    path = generation.start(tmp_path / "exports")
    entries: dict[str, Entry] = {}
    for name, data, media in (
        (DATABASE, database, False),
        (AUDIO, audio, True),
        *(((SECOND_DATABASE, second_database, False),) if second_database is not None else ()),
    ):
        target = path / generation.TREE / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        entries[name] = Entry(
            hashlib.sha256(data).hexdigest(), len(data), target if media else None
        )
    activation = (DATABASE, *((SECOND_DATABASE,) if second_database is not None else ()))
    return generation.publish(path, entries, activation)


class _Interrupt:
    """Executor that loses the connection while installing one target."""

    def __init__(self, inner: Executor, target: str) -> None:
        self.inner = inner
        self.target = target

    def install(self, name: str, sha256: str, *, database: bool = False) -> None:
        if name == self.target:
            raise OSError("connection lost")
        self.inner.install(name, sha256, database=database)

    def __getattr__(self, attribute: str) -> Any:
        return getattr(self.inner, attribute)


class _Corrupt:
    """Executor that corrupts one staged file just before installing it."""

    def __init__(self, inner: Executor, target: str, corrupt: Callable[[str], None]) -> None:
        self.inner = inner
        self.target = target
        self.corrupt = corrupt
        self.done = False

    def install(self, name: str, sha256: str, *, database: bool = False) -> None:
        if name == self.target and not self.done:
            self.corrupt(name)
            self.done = True
        self.inner.install(name, sha256, database=database)

    def __getattr__(self, attribute: str) -> Any:
        return getattr(self.inner, attribute)


def _state(harness: Harness, tmp_path: Path) -> StickState:
    identity = harness.executor.enter_stick(mark=False)
    return StickState(tmp_path / "state", identity)


def test_a_changed_database_after_planning_installs_nothing(
    harness: Harness, tmp_path: Path
) -> None:
    built = _generation(tmp_path)
    state = _state(harness, tmp_path)
    plan = plan_delivery(harness.executor, built, state, preview=True)
    harness.write(DATABASE, b"edited on the player")

    with pytest.raises(DeliveryError, match="changed after planning"):
        execute(harness.executor, plan, state, built)

    assert harness.read(DATABASE) == b"edited on the player"
    assert not (harness.root / AUDIO).exists()


def test_an_interrupted_delivery_keeps_the_library_and_a_replan_reuses_files(
    harness: Harness, tmp_path: Path
) -> None:
    state = _state(harness, tmp_path)
    first = _generation(tmp_path)
    push(harness.executor, first, state, apply=True)
    installed = harness.read(DATABASE)

    second = _generation(tmp_path, database=b"database-two", audio=b"two")
    interrupted = cast(Executor, _Interrupt(harness.executor, DATABASE))
    plan = plan_delivery(interrupted, second, state)
    with pytest.raises(OSError, match="connection lost"):
        execute(interrupted, plan, state, second)

    assert harness.read(DATABASE) == installed
    assert harness.read(AUDIO) == b"two"

    retry = plan_delivery(harness.executor, second, state)
    assert [operation.kind for operation in retry.operations] == ["install"]
    assert retry.operations[0].target == DATABASE
    execute(harness.executor, retry, state, second)
    assert harness.read(DATABASE) == second.local(DATABASE).read_bytes()


def test_a_corrupt_staged_file_blocks_database_install(harness: Harness, tmp_path: Path) -> None:
    state = _state(harness, tmp_path)
    first = _generation(tmp_path)
    push(harness.executor, first, state, apply=True)
    installed = harness.read(DATABASE)

    second = _generation(tmp_path, database=b"database-two", audio=b"two")
    corrupting = cast(Executor, _Corrupt(harness.executor, AUDIO, harness.corrupt))
    plan = plan_delivery(corrupting, second, state)
    with pytest.raises(DeliveryError, match="does not match the plan"):
        execute(corrupting, plan, state, second)

    assert harness.read(DATABASE) == installed


def test_databases_install_after_every_other_operation(harness: Harness, tmp_path: Path) -> None:
    built = _generation(tmp_path, second_database=b"other")
    state = _state(harness, tmp_path)
    plan = plan_delivery(harness.executor, built, state)

    installs = [operation for operation in plan.operations if operation.kind == "install"]
    activation = len(built.activation)
    assert tuple(operation.target for operation in installs[-activation:]) == built.activation
    assert all(not operation.database for operation in installs[:-activation])


def test_a_repeat_delivery_plans_nothing(harness: Harness, tmp_path: Path) -> None:
    built = _generation(tmp_path)
    state = _state(harness, tmp_path)
    push(harness.executor, built, state, apply=True)

    assert plan_delivery(harness.executor, built, state).operations == ()
    assert push(harness.executor, built, state, apply=True).files == ()
