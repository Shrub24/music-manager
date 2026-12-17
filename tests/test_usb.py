"""Engine USB build and SFTP delivery against the real Engine 3.0.2 schema and OpenSSH."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import uuid
from contextlib import closing, nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest
from engine_blobs import REAL_BEAT_DATA, REAL_LOOPS, REAL_QUICK_CUES
from paramiko import SFTPClient
from stick import RecordingStick
from typer.testing import CliRunner, Result

from music_manager import cli
from music_manager import runs as runs_module
from music_manager.config import UsbConfig
from music_manager.formats.engine import usb
from music_manager.formats.engine.performance import (
    QuickCue,
    decode_beat_data,
    decode_quick_cues,
    encode_beat_data,
    encode_quick_cues,
)
from music_manager.formats.engine.usb import DATABASE, EngineUsbError
from music_manager.model.performance import Snapshot
from music_manager.usb import generation
from music_manager.usb import pioneer as pioneer_usb
from music_manager.usb import sftp as ssh_delivery
from music_manager.usb.delivery import StickState, pull, push
from music_manager.usb.executor import DeliveryError
from music_manager.usb.generation import Entry, Generation
from music_manager.usb.manager import Manager, marker
from music_manager.usb.pioneer import DATABASES
from music_manager.usb.plan import STAGING
from music_manager.usb.sftp import MARKER, SshExecutor, enter_stick

SCHEMA = (Path(__file__).parent / "fixtures" / "engine_3_0_2_schema.sql").read_text()
SOURCE = uuid.UUID("8ae3af13-4aae-44e6-91c2-8abc483ba2c9")
STICK = uuid.UUID("a895a763-930c-424a-96d7-c82333e69c9c")


class Library:
    """A closed Engine media library with real schema and triggers, and audio beside it."""

    def __init__(self, root: Path) -> None:
        self.path = root / "Engine Library"
        self.music = root / "library"
        self.database = self.path / "Database2" / "m.db"
        self.database.parent.mkdir(parents=True)
        (self.path / "Artwork").mkdir()
        self.music.mkdir()
        with self.connect() as db:
            db.executescript(SCHEMA)
            db.execute(
                "INSERT INTO Information (uuid, schemaVersionMajor, schemaVersionMinor,"
                " schemaVersionPatch) VALUES (?, 3, 0, 2)",
                (str(SOURCE),),
            )

    def connect(self) -> closing[sqlite3.Connection]:
        connection = sqlite3.connect(self.database, isolation_level=None)
        connection.execute("PRAGMA recursive_triggers = ON")
        return closing(connection)

    def track(self, name: str, audio: bytes, *, analyzed: bool = True) -> int:
        (self.music / name).write_bytes(audio)
        with self.connect() as db:
            cursor = db.execute(
                "INSERT INTO Track (path, filename, isAnalyzed) VALUES (?, ?, ?)",
                (f"../library/{name}", name, int(analyzed)),
            )
            track_id = int(cursor.lastrowid or 0)
            if analyzed:
                db.execute(
                    "UPDATE PerformanceData SET beatData = ?, quickCues = ?, loops = ?"
                    " WHERE trackId = ?",
                    (REAL_BEAT_DATA, REAL_QUICK_CUES, REAL_LOOPS, track_id),
                )
        overview = self.path / "Database2" / "OverviewData" / str(SOURCE) / f"{track_id}.rgb"
        overview.parent.mkdir(parents=True, exist_ok=True)
        overview.write_bytes(b"rgb" + audio)
        return track_id

    def playlist(self, title: str, parent: int = 0) -> int:
        with self.connect() as db:
            cursor = db.execute(
                "INSERT INTO Playlist (title, parentListId, isPersisted, nextListId,"
                " lastEditTime, isExplicitlyExported) VALUES (?, ?, 1, 0, '2026-01-01', 1)",
                (title, parent),
            )
            return int(cursor.lastrowid or 0)

    def add(self, playlist: int, *tracks: int) -> None:
        with self.connect() as db:
            for track in tracks:
                entity = db.execute(
                    "INSERT INTO PlaylistEntity (listId, trackId, databaseUuid, nextEntityId,"
                    " membershipReference) VALUES (?, ?, ?, 0, 0)",
                    (playlist, track, str(SOURCE)),
                ).lastrowid
                db.execute(
                    "UPDATE PlaylistEntity SET nextEntityId = ?"
                    " WHERE listId = ? AND nextEntityId = 0 AND id <> ?",
                    (entity, playlist, entity),
                )


def _rows(database: Path, sql: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(sql).fetchall()


def _build(library: Library, output: Path, root: str | None = "Sync") -> Generation:
    return usb.build(library.path, output, root).generation


def test_assemble_selected_playlists_from_prepared_engine_library(tmp_path: Path) -> None:
    library = Library(tmp_path)
    first = library.track("one.mp3", b"one")
    second = library.track("two.mp3", b"two")
    folder = library.playlist("Sync")
    library.add(library.playlist("Keep", folder), first)
    library.add(library.playlist("Drop", folder), second)
    prepared = _build(library, tmp_path / "out")
    subset = usb.adopt(prepared, None, tmp_path / "subset", frozenset({("Sync", "Keep")}))

    assert _rows(subset.local(DATABASE), "SELECT title FROM Playlist ORDER BY id") == [
        ("Sync",),
        ("Keep",),
    ]
    assert _rows(subset.local(DATABASE), "SELECT trackId FROM PlaylistEntity") == [(first,)]
    assert _rows(subset.local(DATABASE), "PRAGMA foreign_key_check") == []
    assert {name for name in subset.files if name.endswith(".mp3")} == {
        "Engine Library/Music/one.mp3"
    }
    assert _rows(prepared.local(DATABASE), "SELECT count(*) FROM Track") == [(2,)]


def test_manager_delivers_selected_playlists_only_after_confirmation(
    tmp_path: Path, stick: tuple[_Harness, Path]
) -> None:
    client, root = stick
    library = Library(tmp_path)
    first = library.track("one.mp3", b"one")
    second = library.track("two.mp3", b"two")
    folder = library.playlist("Sync")
    library.add(library.playlist("One", folder), first)
    library.add(library.playlist("Two", folder), second)
    output = tmp_path / "exports"
    _build(library, output / "engine")
    manager = Manager(
        UsbConfig(library.path, output, tmp_path / "state", "Sync", ("engine",)),
        tmp_path / "state",
        str(root),
        lambda: nullcontext(client.executor),
    )

    local, remote = manager.inspect("engine")
    selection = {("Sync", "One")}
    assert marker(("Sync", "One"), selection, local, remote) == "+"
    declined = manager.export("engine", selection, (local, remote), lambda _plan, _sha: False)
    assert declined.files and not declined.applied
    assert not (root / MARKER).exists() and not (root / DATABASE).exists()
    delivered = manager.export("engine", selection, (local, remote), lambda _plan, _sha: True)
    assert delivered.applied
    assert _rows(root / DATABASE, "SELECT trackId FROM PlaylistEntity") == [(first,)]
    assert set(manager.inspect("engine")[1]) == selection
    assert not (root / "Engine Library/Music/two.mp3").exists()

    local, remote = manager.inspect("engine")
    second_selection = {("Sync", "Two")}

    def changed_stick(*_: object) -> bool:
        with closing(sqlite3.connect(root / DATABASE)) as database, database:
            database.execute("UPDATE Playlist SET title = 'Edited' WHERE title = 'One'")
        return True

    with pytest.raises(DeliveryError, match="changed"):
        manager.export("engine", second_selection, (local, remote), changed_stick)
    assert _rows(root / DATABASE, "SELECT title FROM Playlist WHERE parentListId <> 0") == [
        ("Edited",)
    ]
    assert not (root / "Engine Library/Music/two.mp3").exists()


def test_build_publishes_engine_when_pioneer_fails_and_reports_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path)
    library.add(library.playlist("Sync"), library.track("one.mp3", b"one"))
    output = tmp_path / "exports"
    config = tmp_path / "usb.toml"
    config.write_text(
        f'[runs]\ndir = "{tmp_path / "runs"}"\n'
        f'[usb]\nlibrary = "{library.path}"\noutput_dir = "{output}"\n'
        f'state_dir = "{tmp_path / "state"}"\nplaylist_root = "Sync"\n'
    )

    def unsupported(*_: object) -> Generation:
        raise generation.GenerationError("07 Pls Stop.opus: unsupported codec")

    monkeypatch.setattr(cli.pioneer, "build", unsupported)
    report = tmp_path / "build.json"
    result = CliRunner().invoke(
        cli.app, ["usb", "build", "--config", str(config), "--report-file", str(report)]
    )

    assert result.exit_code == 1, result.output
    engine = generation.current(output / "engine")
    document = json.loads(report.read_text())
    assert document["status"] == "partial"
    by_format = {entry["format"]: entry for entry in document["formats"]}
    assert by_format["engine"]["generation"] == engine.path.name
    assert by_format["engine"]["error"] is None
    assert by_format["pioneer"]["generation"] is None
    assert "Pls Stop.opus" in by_format["pioneer"]["error"]

    _, recorded = _latest_run(tmp_path / "runs")
    assert recorded["status"] == "partial"
    assert [stage["status"] for stage in recorded["stages"]] == ["succeeded", "failed"]
    assert recorded["stages"][1]["detail"] == "07 Pls Stop.opus: unsupported codec"
    assert recorded["payload"]["formats"] == document["formats"]


def test_prepared_start_is_previewed_and_projected_only_to_the_stick(tmp_path: Path) -> None:
    library = Library(tmp_path)
    first = library.track("one.mp3", b"one")
    second = library.track("two.mp3", b"two")
    library.add(library.playlist("Sync"), first, second)
    with library.connect() as db:
        grid = decode_beat_data(REAL_BEAT_DATA)
        a, b = grid.adjusted_grid[:2]
        sample = 1200.0
        markers = (
            replace(a, sample=sample - 4000, beat=-4),
            replace(b, sample=sample + 4000, beat=4),
        )
        db.execute(
            "UPDATE PerformanceData SET beatData = ?",
            (encode_beat_data(replace(grid, grid_set=True, adjusted_grid=markers)),),
        )
    before = library.database.read_bytes()
    args = [
        "engine-start-cues",
        "--engine-database",
        str(library.database),
        "--engine-managed-root",
        "Sync",
        "--track-id",
        str(first),
    ]
    runner = CliRunner()
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert library.database.read_bytes() == before
    result = runner.invoke(cli.app, [*args, "--apply"])
    assert result.exit_code == 0, result.output
    source = usb.capture(library.database)
    by_id = {track.ref.track_id: track.performance for track in source.tracks}
    assert by_id[first].hot_cues[1].position == pytest.approx(sample / grid.sample_rate)
    assert 1 not in by_id[second].hot_cues
    before = library.database.read_bytes()
    result = runner.invoke(cli.app, [*args, "--apply"])
    assert result.exit_code == 0, result.output
    assert library.database.read_bytes() == before
    staged = usb.capture(_build(library, tmp_path / "out").local(DATABASE))
    exported = {track.ref.track_id: track.performance for track in staged.tracks}
    assert exported[first].main_cue == by_id[first].hot_cues[1].position
    assert exported[second].main_cue == by_id[second].main_cue
    assert library.database.read_bytes() == before


def test_build_exports_the_selected_tree_with_stable_device_and_media_paths(
    tmp_path: Path,
) -> None:
    library = Library(tmp_path)
    one = library.track("one.mp3", b"one")
    two = library.track("two.mp3", b"two")
    other = library.track("other.mp3", b"other")
    root = library.playlist("Sync")
    library.add(library.playlist("Set", root), two, one)
    library.add(library.playlist("Elsewhere"), other)
    before = library.database.read_bytes()

    first = _build(library, tmp_path / "out")
    staged = first.tree / DATABASE
    assert [row[0] for row in _rows(staged, "SELECT title FROM Playlist ORDER BY id")] == [
        "Sync",
        "Set",
    ]
    tracks = {int(str(i)): str(path) for i, path in _rows(staged, "SELECT id, path FROM Track")}
    assert set(tracks) == {one, two}
    (device,) = _rows(staged, "SELECT uuid FROM Information")
    assert uuid.UUID(str(device[0])) != SOURCE
    assert _rows(staged, "SELECT DISTINCT originDatabaseUuid FROM Track") == [(str(SOURCE),)]
    for track_id, path in tracks.items():
        entry = first.files[f"Engine Library/{path}"]
        assert entry.source == (library.music / ("one.mp3" if track_id == one else "two.mp3"))
        assert not (first.tree / "Engine Library" / str(path)).exists()
    assert library.database.read_bytes() == before

    second = _build(library, tmp_path / "out")
    assert generation.current(tmp_path / "out").path == second.path
    assert _rows(second.tree / DATABASE, "SELECT uuid FROM Information") == [device]
    assert {k: v.sha256 for k, v in second.files.items() if k != DATABASE} == {
        k: v.sha256 for k, v in first.files.items() if k != DATABASE
    }


def test_failed_build_keeps_the_previous_generation(tmp_path: Path) -> None:
    library = Library(tmp_path)
    root = library.playlist("Sync")
    library.add(root, library.track("one.mp3", b"one"))
    published = _build(library, tmp_path / "out")
    library.add(root, library.track("new.mp3", b"new", analyzed=False))
    with pytest.raises(EngineUsbError, match="no saved beat grid"):
        _build(library, tmp_path / "out")
    assert generation.current(tmp_path / "out").path == published.path
    assert [p.name for p in (tmp_path / "out" / "generations").iterdir()] == [published.path.name]


class _Harness:
    """The SSH executor plus the raw client's recording controls used by these tests."""

    def __init__(self, client: RecordingStick, root: Path) -> None:
        self.executor = SshExecutor(client, str(root))
        self.client = client

    @property
    def published(self) -> list[str]:
        return [
            name
            for name in self.client.published
            if not name.startswith(f"{STAGING}/")
            and not name.rsplit("/", 1)[-1].startswith(".playlist-sync-")
        ]

    @property
    def fail_on(self) -> str | None:
        return self.client.fail_on

    def clear_published(self) -> None:
        self.client.published.clear()

    @fail_on.setter
    def fail_on(self, value: str | None) -> None:
        self.client.fail_on = value


@pytest.fixture
def stick(raw_stick: tuple[RecordingStick, Path]) -> tuple[_Harness, Path]:
    client, root = raw_stick
    return _Harness(client, root), root


def _latest_run(root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """The newest run's request and report."""
    (newest, *_) = runs_module.list_runs(root)
    record = runs_module.load_run(root, newest.id)
    assert record.request is not None and record.report is not None
    return dict(record.request), dict(record.report)


def _state(stick: _Harness, root: Path, tmp_path: Path) -> StickState:
    root.mkdir(exist_ok=True)
    return StickState(tmp_path / "state", enter_stick(stick.client, str(root), mark=True))


def _media(published: list[str]) -> list[str]:
    return [name for name in published if name.startswith("Engine Library/Music/")]


def test_push_is_incremental_resumable_and_database_last(
    tmp_path: Path, stick: tuple[_Harness, Path]
) -> None:
    sftp, root = stick
    library = Library(tmp_path)
    playlist = library.playlist("Sync")
    library.add(playlist, library.track("one.mp3", b"one"))
    state = _state(sftp, root, tmp_path)

    built = _build(library, tmp_path / "out")
    preview = push(sftp.executor, built, state, apply=False)
    assert DATABASE in preview.files and not (root / DATABASE).exists()
    push(sftp.executor, built, state, apply=True)
    installed = (root / DATABASE).read_bytes()
    assert installed == (built.tree / DATABASE).read_bytes()
    sftp.clear_published()
    assert push(sftp.executor, built, state, apply=True).files == ()
    assert sftp.published == []

    library.add(playlist, library.track("new.mp3", b"new"))
    updated = _build(library, tmp_path / "out")
    sftp.fail_on = DATABASE
    with pytest.raises(OSError, match="connection lost"):
        push(sftp.executor, updated, state, apply=True)
    assert (root / DATABASE).read_bytes() == installed
    (media,) = _media(sftp.published)
    assert (root / media).read_bytes() == b"new"

    sftp.fail_on = None
    sftp.clear_published()
    push(sftp.executor, updated, state, apply=True)
    assert _media(sftp.published) == []
    assert sftp.published[-1] == DATABASE
    assert (root / DATABASE).read_bytes() == (updated.tree / DATABASE).read_bytes()


def test_existing_stick_audio_is_kept_and_changed_audio_is_replaced_in_place(
    tmp_path: Path, stick: tuple[_Harness, Path]
) -> None:
    sftp, root = stick
    library = Library(tmp_path)
    library.add(
        library.playlist("Sync"), library.track("one.mp3", b"one"), library.track("two.mp3", b"two")
    )
    built = _build(library, tmp_path / "out")
    database = root / DATABASE
    database.parent.mkdir(parents=True)
    database.write_bytes((built.tree / DATABASE).read_bytes())
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE Track SET path = 'Music/Old/' || filename")
    music = root / "Engine Library/Music/Old"
    music.mkdir(parents=True)
    (music / "one.mp3").write_bytes(b"one")
    (music / "two.mp3").write_bytes(b"old")
    state = _state(sftp, root, tmp_path)
    stale = hashlib.sha256(database.read_bytes()).hexdigest()

    adopted = usb.adopt(built, database, tmp_path / "adopted")
    sftp.clear_published()
    preview = push(sftp.executor, adopted, state, apply=False, reviewed=stale)
    assert (preview.audio_reused, preview.audio_missing, preview.audio_changed) == (1, 0, 1)
    assert (music / "two.mp3").read_bytes() == b"old"
    push(sftp.executor, adopted, state, apply=True, reviewed=stale)

    assert _media(sftp.published) == ["Engine Library/Music/Old/two.mp3"]
    assert (music / "one.mp3").read_bytes() == b"one"
    assert (music / "two.mp3").read_bytes() == b"two"
    assert not (root / "Engine Library/Music/one.mp3").exists()
    assert _rows(database, "SELECT path FROM Track ORDER BY id") == [
        ("Music/Old/one.mp3",),
        ("Music/Old/two.mp3",),
    ]
    assert (root / "Engine Library/Database2/OverviewData").is_dir()


def test_pioneer_refresh_preserves_edits_and_resumes_a_partial_database_switch(
    tmp_path: Path, stick: tuple[_Harness, Path]
) -> None:
    sftp, root = stick
    stick_id = enter_stick(sftp.client, str(root), mark=True)
    state = StickState(tmp_path / "state", stick_id, "pioneer")
    analysis = "PIONEER/USBANLZ/P001/track/ANLZ0000.DAT"
    audio = "Contents/audio.mp3"

    def build(version: bytes) -> Generation:
        path = generation.start(tmp_path / "pioneer")
        files: dict[str, Entry] = {}
        for name in (audio, analysis, *DATABASES):
            data = b"audio" if name == audio else version + name.encode()
            target = path / generation.TREE / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            files[name] = Entry(hashlib.sha256(data).hexdigest(), len(data))
        return generation.publish(path, files, DATABASES)

    initial = build(b"old")
    push(sftp.executor, initial, state, apply=True)
    assert sftp.published[-3:] == list(DATABASES)
    updated = build(b"new")
    (root / analysis).write_bytes(b"player edit")
    with pytest.raises(DeliveryError, match="Pioneer analysis has changed"):
        push(sftp.executor, updated, state, apply=True)
    assert (root / analysis).read_bytes() == b"player edit"
    (root / analysis).write_bytes(initial.local(analysis).read_bytes())

    sftp.clear_published()
    sftp.fail_on = DATABASES[1]
    with pytest.raises(OSError, match="connection lost"):
        push(sftp.executor, updated, state, apply=True)
    assert sftp.published[-2:] == [analysis, DATABASES[0]]
    assert (root / DATABASES[0]).read_bytes() == updated.local(DATABASES[0]).read_bytes()
    assert (root / DATABASES[1]).read_bytes() == initial.local(DATABASES[1]).read_bytes()

    sftp.fail_on = None
    push(sftp.executor, updated, state, apply=True)
    assert all((root / name).read_bytes() == updated.local(name).read_bytes() for name in DATABASES)
    assert push(sftp.executor, updated, state, apply=True).files == ()


def test_pioneer_audio_already_on_the_stick_is_copied_there_not_sent(
    tmp_path: Path, stick: tuple[_Harness, Path]
) -> None:
    sftp, root = stick
    stick_id = enter_stick(sftp.client, str(root), mark=True)
    engine_audio = "Engine Library/Music/A/one.mp3"
    (root / engine_audio).parent.mkdir(parents=True)
    (root / engine_audio).write_bytes(b"one")
    StickState(tmp_path / "state", stick_id).record(
        "audio.json",
        {
            engine_audio: hashlib.sha256(b"one").hexdigest(),
            "Engine Library/Music/stale.mp3": "0" * 64,
        },
    )
    state = StickState(tmp_path / "state", stick_id, "pioneer")
    path = generation.start(tmp_path / "pioneer")
    files: dict[str, Entry] = {}
    for name, data in (
        ("Contents/A/one.mp3", b"one"),
        ("Contents/B/two.mp3", b"two"),
        *((database, database.encode()) for database in DATABASES),
    ):
        target = path / generation.TREE / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        media = target if name.startswith("Contents/") else None
        files[name] = Entry(hashlib.sha256(data).hexdigest(), len(data), media)
    built = generation.publish(path, files, DATABASES)

    preview = push(sftp.executor, built, state, apply=False)
    assert (preview.audio_missing, preview.audio_copied) == (2, 1)
    assert preview.bytes == 3 + sum(len(name) for name in DATABASES)
    assert not (root / "Contents").exists()
    push(sftp.executor, built, state, apply=True)

    assert (root / "Contents/A/one.mp3").read_bytes() == b"one"
    assert (root / "Contents/B/two.mp3").read_bytes() == b"two"
    assert "Contents/A/one.mp3" not in sftp.published
    assert "Contents/B/two.mp3" in sftp.published
    assert not list(root.rglob("*.part"))
    assert push(sftp.executor, built, state, apply=False).files == ()


def test_pioneer_audio_is_delivered_as_media(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def helper(*args: str | Path) -> str:
        work = Path(args[3])
        for name in ("Contents/A/one.mp3", *DATABASES):
            (work / name).parent.mkdir(parents=True, exist_ok=True)
            (work / name).write_bytes(name.encode())
        return ""

    monkeypatch.setattr(pioneer_usb, "_helper", helper)

    def dumps(_: object) -> str:
        return "{}"

    monkeypatch.setattr(pioneer_usb, "dumps", dumps)
    path = tmp_path / "generation"
    (path / generation.TREE).mkdir(parents=True)
    built = pioneer_usb.assemble(cast(Snapshot, None), tmp_path, tmp_path / "out", path)
    assert built.local("Contents/A/one.mp3") == built.tree / "Contents/A/one.mp3"
    assert built.files["Contents/A/one.mp3"].source is not None
    assert all(built.files[name].source is None for name in DATABASES)


def test_a_stale_stick_copy_source_falls_back_to_sending(
    tmp_path: Path, stick: tuple[_Harness, Path]
) -> None:
    sftp, root = stick
    stick_id = enter_stick(sftp.client, str(root), mark=True)
    (root / "Engine Library/Music").mkdir(parents=True)
    (root / "Engine Library/Music/one.mp3").write_bytes(b"edited")
    StickState(tmp_path / "state", stick_id).record(
        "audio.json", {"Engine Library/Music/one.mp3": hashlib.sha256(b"one").hexdigest()}
    )
    state = StickState(tmp_path / "state", stick_id, "pioneer")
    path = generation.start(tmp_path / "pioneer")
    files: dict[str, Entry] = {}
    for name, data in (("Contents/one.mp3", b"one"), *((d, d.encode()) for d in DATABASES)):
        target = path / generation.TREE / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        media = target if name.startswith("Contents/") else None
        files[name] = Entry(hashlib.sha256(data).hexdigest(), len(data), media)
    built = generation.publish(path, files, DATABASES)

    push(sftp.executor, built, state, apply=True)
    assert (root / "Contents/one.mp3").read_bytes() == b"one"
    assert "Contents/one.mp3" in sftp.published
    assert not list(root.rglob("*.part"))


def test_each_stick_gets_its_own_identity_and_delivery(
    tmp_path: Path, stick: tuple[_Harness, Path]
) -> None:
    sftp, root = stick
    library = Library(tmp_path)
    library.add(library.playlist("Sync"), library.track("one.mp3", b"one"))
    built = _build(library, tmp_path / "out")
    first = _state(sftp, root / "a", tmp_path)
    push(sftp.executor, built, first, apply=True)
    (root / "b").mkdir()
    assert enter_stick(sftp.client, str(root / "b"), mark=False) is None
    assert not (root / "b" / MARKER).exists()

    second = _state(sftp, root / "b", tmp_path)
    assert second.path != first.path
    sftp.clear_published()
    push(sftp.executor, built, second, apply=True)
    assert len(_media(sftp.published)) == 1
    assert enter_stick(sftp.client, str(root / "a"), mark=False) == uuid.UUID(first.path.name)


def test_edited_stick_database_is_kept_until_reviewed(
    tmp_path: Path, stick: tuple[_Harness, Path]
) -> None:
    sftp, root = stick
    library = Library(tmp_path)
    library.add(library.playlist("Sync"), library.track("one.mp3", b"one"))
    state = _state(sftp, root, tmp_path)
    push(sftp.executor, _build(library, tmp_path / "out"), state, apply=True)
    assert pull(sftp.executor, state, DATABASE).changed is False

    with closing(sqlite3.connect(root / DATABASE)) as db, db:
        db.execute("UPDATE PerformanceData SET quickCues = NULL")
    edited = (root / DATABASE).read_bytes()
    pulled = pull(sftp.executor, state, DATABASE)
    assert pulled.changed and pulled.snapshot.read_bytes() == edited

    rebuilt = _build(library, tmp_path / "out")
    with pytest.raises(DeliveryError, match="not the one last installed"):
        push(sftp.executor, rebuilt, state, apply=True)
    assert (root / DATABASE).read_bytes() == edited

    push(sftp.executor, rebuilt, state, apply=True, reviewed=hashlib.sha256(edited).hexdigest())
    assert (root / DATABASE).read_bytes() == (rebuilt.tree / DATABASE).read_bytes()


def test_a_stick_delivered_locally_is_recognised_over_ssh(
    tmp_path: Path, stick: tuple[_Harness, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    sftp, root = stick
    library = Library(tmp_path)
    library.add(library.playlist("Sync"), library.track("one.mp3", b"one"))
    output = tmp_path / "out"
    _build(library, output / "engine")
    config = tmp_path / "usb.toml"
    config.write_text(
        f'[runs]\ndir = "{tmp_path / "runs"}"\n'
        f'[usb]\nlibrary = "{library.path}"\noutput_dir = "{output}"\n'
        f'state_dir = "{tmp_path / "state"}"\nplaylist_root = "Sync"\nformats = ["engine"]\n'
        '[usb.device]\nhost = "unused"\nuser = "unused"\n'
        'key_file = "unused"\nknown_hosts = "unused"\n'
    )

    def session(_: object, __: object) -> nullcontext[RecordingStick]:
        return nullcontext(sftp.client)

    monkeypatch.setattr(cli.sftp, "session", session)
    runner = CliRunner()
    delivered = runner.invoke(
        cli.app,
        ["usb", "push", "--config", str(config), "--root", str(root), "--local", "--apply"],
    )
    assert delivered.exit_code == 0, delivered.output
    assert "applied=true" in delivered.output

    # The same stick over the other transport: its records are the stick's, not the link's.
    repeated = runner.invoke(cli.app, ["usb", "push", "--config", str(config), "--root", str(root)])
    assert repeated.exit_code == 0, repeated.output
    assert "files=0 bytes=0" in repeated.output


@pytest.mark.parametrize(
    ("suffix", "content", "allowed"),
    [
        ("-journal", b"", True),
        ("-journal", b"pending", False),
        ("-wal", b"", False),
        ("-shm", b"", False),
    ],
)
def test_pull_checks_sqlite_sidecars(
    tmp_path: Path, stick: tuple[_Harness, Path], suffix: str, content: bytes, allowed: bool
) -> None:
    sftp, root = stick
    state = _state(sftp, root, tmp_path)
    database = root / DATABASE
    database.parent.mkdir(parents=True)
    database.write_bytes(b"database")
    sidecar = database.with_name(database.name + suffix)
    sidecar.write_bytes(content)

    if allowed:
        assert pull(sftp.executor, state, DATABASE).snapshot.read_bytes() == b"database"
    else:
        with pytest.raises(DeliveryError, match="library was not closed cleanly"):
            pull(sftp.executor, state, DATABASE)
    assert sidecar.read_bytes() == content


def _grids(database: Path) -> dict[int, bytes]:
    rows = _rows(database, "SELECT trackId, beatData FROM PerformanceData")
    return {cast(int, track): cast(bytes, blob) for track, blob in rows}


def _edit_on_player(database: Path, track_id: int) -> None:
    """A hot cue in slot 2 and the grid moved one second. The default main cue also moves, as
    real Engine sticks show, though no reviewed field covers it."""
    with closing(sqlite3.connect(database)) as db, db:
        beat, cues = db.execute(
            "SELECT beatData, quickCues FROM PerformanceData WHERE trackId = ?", (track_id,)
        ).fetchone()
        grid = decode_beat_data(beat)
        moved = tuple(replace(m, sample=m.sample + grid.sample_rate) for m in grid.adjusted_grid)
        hot = decode_quick_cues(cues)
        slots = list(hot.cues)
        slots[1] = QuickCue("Drop", 2 * grid.sample_rate, (255, 200, 30, 10))
        db.execute(
            "UPDATE PerformanceData SET beatData = ?, quickCues = ? WHERE trackId = ?",
            (
                encode_beat_data(replace(grid, adjusted_grid=moved)),
                encode_quick_cues(replace(hot, cues=tuple(slots), default_main_cue=0.0)),
                track_id,
            ),
        )


def test_review_and_approve_an_unmarked_stick(
    tmp_path: Path, stick: tuple[_Harness, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    sftp, root = stick
    library = Library(tmp_path)
    edited = library.track("one.mp3", b"one")
    library.add(library.playlist("Sync"), edited)
    output = tmp_path / "out"
    built = _build(library, output / "engine")
    database = root / DATABASE
    database.parent.mkdir(parents=True)
    database.write_bytes(built.local(DATABASE).read_bytes())
    _edit_on_player(database, edited)
    with closing(sqlite3.connect(database)) as db, db:
        cues = decode_quick_cues(db.execute("SELECT quickCues FROM PerformanceData").fetchone()[0])
        db.execute(
            "UPDATE PerformanceData SET quickCues = ?",
            (encode_quick_cues(replace(cues, adjusted_main_cue=0.0, main_cue_adjusted=True)),),
        )
    original = database.read_bytes()
    before = library.database.read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    config = tmp_path / "usb.toml"
    config.write_text(
        f'[runs]\ndir = "{tmp_path / "runs"}"\n'
        f'[usb]\nlibrary = "{library.path}"\noutput_dir = "{output}"\n'
        f'state_dir = "{tmp_path / "state"}"\n'
        '[usb.device]\nhost = "unused"\nuser = "unused"\n'
        'key_file = "unused"\nknown_hosts = "unused"\n'
    )

    def session(_: object, __: object) -> nullcontext[RecordingStick]:
        return nullcontext(sftp.client)

    monkeypatch.setattr(cli.sftp, "session", session)

    def run(command: str, *args: str) -> Result:
        return CliRunner().invoke(
            cli.app,
            [
                "usb",
                command,
                "--config",
                str(config),
                "--root",
                str(root),
                *args,
            ],
        )

    result = run("review", "--diff")
    assert result.exit_code == 0, result.output
    assert "1 main cues ignored" in result.output
    assert "Main cue:" not in result.output
    _, reviewed = _latest_run(tmp_path / "runs")
    assert reviewed["status"] == "succeeded"
    changes = reviewed["payload"]["changes"]
    (main,) = [entry for entry in changes if entry["field"] == "main_cue"]
    assert main["device"] == 0.0 and main["selected"] is False
    assert library.database.read_bytes() == before
    code = usb.review(library.path, database).approval
    assert code in result.output
    result = run("review", "--approve", code)
    assert result.exit_code == 0, result.output
    assert digest in result.output
    _, approved = _latest_run(tmp_path / "runs")
    assert approved["payload"]["applied"] is True
    assert approved["stages"][0]["stage"] == "approve"
    assert approved["stages"][0]["counters"] == {"applied": 2}
    after = usb.review(library.path, database)
    assert after.selected == ()
    assert [change.field for change in after.changes] == ["main_cue"]
    assert not (root / MARKER).exists()
    assert database.read_bytes() == original

    rebuilt = _build(library, output / "engine")
    (audio_name,) = _media(list(rebuilt.files))
    audio = root / audio_name
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"one")
    assert run("push", "--format", "engine").exit_code != 0
    _, refused = _latest_run(tmp_path / "runs")
    assert refused["status"] == "refused"
    assert "not the one last installed" in refused["error"]["message"]
    result = run("push", "--format", "engine", "--reviewed", digest)
    assert result.exit_code == 0, result.output
    assert not (root / MARKER).exists()
    assert database.read_bytes() == original
    request, preview = _latest_run(tmp_path / "runs")
    assert request["arguments"]["apply"] is False
    assert (tmp_path / "runs" / str(preview["run"]) / "plan-engine.json").is_file()

    def forbidden_scan(_: SFTPClient, command: str, stdin: bytes) -> str:
        if any(
            b"Music/" in line and b"/.music-manager-staging/" not in line
            for line in stdin.splitlines()
        ):
            pytest.fail("push did not reuse the audio hashes")
        return subprocess.run(
            ["sh", "-c", command], input=stdin, capture_output=True, check=True
        ).stdout.decode()

    with monkeypatch.context() as patch:
        patch.setattr(ssh_delivery, "_remote_command", forbidden_scan)
        result = run("push", "--format", "engine", "--reviewed", digest, "--apply")
        assert result.exit_code == 0, result.output
        request, applied = _latest_run(tmp_path / "runs")
        assert request["arguments"]["apply"] is True
        assert applied["previews"]["engine"]["run"] == preview["run"]
        assert applied["previews"]["engine"]["plan_sha256"]
        result = run("push", "--format", "engine")
        assert result.exit_code == 0 and "files=0 bytes=0" in result.output
    assert (root / MARKER).is_file()
    assert database.read_bytes() == rebuilt.local(DATABASE).read_bytes()

    audio.write_bytes(b"old")
    result = run("push", "--format", "engine", "--rescan")
    assert result.exit_code == 0 and "files=1 bytes=3" in result.output
    assert audio.read_bytes() == b"old"
    with monkeypatch.context() as patch:
        patch.setattr(ssh_delivery, "_remote_command", forbidden_scan)
        result = run("push", "--format", "engine", "--apply")
        assert result.exit_code == 0, result.output
    assert audio.read_bytes() == b"one"


def test_review_writes_player_edits_into_engine_and_releases_the_stick(
    tmp_path: Path, stick: tuple[_Harness, Path]
) -> None:
    sftp, root = stick
    library = Library(tmp_path)
    edited, untouched = library.track("one.mp3", b"one"), library.track("two.mp3", b"two")
    library.add(library.playlist("Sync"), edited, untouched)
    state = _state(sftp, root, tmp_path)
    push(sftp.executor, _build(library, tmp_path / "out"), state, apply=True)
    _edit_on_player(root / DATABASE, edited)
    before = _grids(library.database)

    pulled = pull(sftp.executor, state, DATABASE)
    pending = usb.review(library.path, pulled.snapshot)
    assert [(c.ref.track_id, c.field, c.slot) for c in pending.changes] == [
        (edited, "grid", None),
        (edited, "hot_cues", 2),
    ]
    with pytest.raises(EngineUsbError, match="changed since the review"):
        usb.apply_review(library.path, pulled.snapshot, "0" * 16)

    usb.apply_review(library.path, pulled.snapshot, pending.approval)
    state.accept(pulled.sha256)
    assert usb.review(library.path, pulled.snapshot).changes == ()
    after = _grids(library.database)
    assert after[untouched] == before[untouched]
    (cues,) = _rows(
        library.database, f"SELECT quickCues FROM PerformanceData WHERE trackId = {edited}"
    )
    assert decode_quick_cues(cast(bytes, cues[0])).default_main_cue == (
        decode_quick_cues(REAL_QUICK_CUES).default_main_cue
    )

    rebuilt = _build(library, tmp_path / "out")
    push(sftp.executor, rebuilt, state, apply=True)
    assert (root / DATABASE).read_bytes() == (rebuilt.tree / DATABASE).read_bytes()
