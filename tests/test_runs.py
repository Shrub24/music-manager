"""Run records: request, append-only events and a final report per operator action."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from music_manager import runs
from music_manager.runs import INTERRUPTED, Run, begin, list_runs, load_run, new_id


class Clock:
    def __init__(self) -> None:
        self.seconds = 0.0

    def __call__(self) -> float:
        return self.seconds


def _events(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in (path / runs.EVENTS).read_text().splitlines()]


def _report(path: Path) -> dict[str, object]:
    return json.loads((path / runs.REPORT).read_text())


def _latest_report(root: Path) -> dict[str, object]:
    (newest, *_) = list_runs(root)
    record = load_run(root, newest.id)
    assert record.report is not None
    return dict(record.report)


def test_run_ids_sort_by_time_and_stay_unique() -> None:
    moment = datetime(2026, 2, 13, 10, 15, 30, tzinfo=UTC)

    assert new_id(moment) < new_id(moment.replace(second=31))
    assert len({new_id(moment) for _ in range(100)}) == 100


def test_a_run_records_its_request_events_and_report(tmp_path: Path) -> None:
    with begin(tmp_path, "usb push", {"root": "/stick", "apply": False}, requester="me") as run:
        with run.stage("deliver engine") as stage:
            stage.progress(1, 10, "Transferring assets")
            stage.count(files=1)
        run.finish("succeeded", counters={"files": 1})

    request = json.loads((run.path / runs.REQUEST).read_text())
    assert request["command"] == "usb push"
    assert request["arguments"] == {"root": "/stick", "apply": False}
    assert request["requester"] == "me"
    assert request["started"]

    events = _events(run.path)
    assert [event["kind"] for event in events] == ["stage_start", "progress", "stage_end"]
    assert events[1]["counters"] == {"sent": 1, "total": 10}
    assert events[2]["status"] == "succeeded"

    report = _report(run.path)
    assert report["version"] == 1
    assert report["run"] == run.id
    assert report["status"] == "succeeded"
    assert report["stages"] == [
        {
            "stage": "deliver engine",
            "status": "succeeded",
            "seconds": 0.0,
            "counters": {"files": 1},
        }
    ]
    assert report["counters"] == {"files": 1}


def test_a_raising_stage_fails_its_run_with_the_reason(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="stick vanished"):
        with begin(tmp_path, "usb push", {}, next_action="Preview again.") as run:
            with run.stage("deliver engine"):
                raise RuntimeError("stick vanished")

    report = _latest_report(tmp_path)
    assert report["status"] == "failed"
    assert report["error"] == {"type": "RuntimeError", "message": "stick vanished"}
    assert report["next_action"] == "Preview again."
    assert report["stages"] == [
        {"stage": "deliver engine", "status": "failed", "seconds": 0.0, "detail": "stick vanished"}
    ]


def test_an_error_named_as_a_refusal_is_classified_as_refused(tmp_path: Path) -> None:
    class Refused(RuntimeError):
        pass

    with pytest.raises(Refused):
        with begin(tmp_path, "usb push", {}, refused=(Refused,)):
            raise Refused("database changed")

    assert _latest_report(tmp_path)["status"] == "refused"


def test_a_run_ends_with_exactly_one_report(tmp_path: Path) -> None:
    with begin(tmp_path, "usb build", {}) as run:
        run.finish("succeeded")
        with pytest.raises(RuntimeError, match="already has a report"):
            run.finish("succeeded")

    with pytest.raises(RuntimeError, match="ended without a report"):
        with begin(tmp_path, "usb build", {}):
            pass


def test_progress_is_throttled_but_the_final_state_lands(tmp_path: Path) -> None:
    clock = Clock()
    run = Run(tmp_path, "usb push", {"apply": True}, clock=clock)
    clock.seconds = 2.0
    run.progress("deliver engine", sent=10, total=100)
    clock.seconds = 2.2
    run.progress("deliver engine", sent=20, total=100)
    clock.seconds = 3.5
    run.progress("deliver engine", sent=30, total=100)
    clock.seconds = 3.6
    run.progress("deliver engine", sent=100, total=100)

    assert [event["counters"] for event in _events(run.path)] == [
        {"sent": 10, "total": 100},
        {"sent": 30, "total": 100},
        {"sent": 100, "total": 100},
    ]


def test_runs_list_newest_first_and_load_one(tmp_path: Path) -> None:
    moment = datetime(2026, 2, 13, 10, 15, 30, tzinfo=UTC)
    older = Run(tmp_path, "usb build", {}, run_id=new_id(moment))
    newer = Run(tmp_path, "usb push", {}, run_id=new_id(moment.replace(minute=16)))
    newer.finish("succeeded")

    summaries = list_runs(tmp_path)
    assert [summary.id for summary in summaries] == [newer.id, older.id]
    assert summaries[0].command == "usb push"
    assert summaries[1].status == INTERRUPTED

    record = load_run(tmp_path, newer.id)
    assert record.report is not None and record.report["status"] == "succeeded"
    assert record.request is not None and record.request["command"] == "usb push"


def test_a_run_without_a_report_is_interrupted(tmp_path: Path) -> None:
    run = Run(tmp_path, "usb push", {})
    run.event("stage_start", stage="deliver engine")

    summary = list_runs(tmp_path)[0]
    assert summary.status == INTERRUPTED
    assert summary.finished is None

    record = load_run(tmp_path, run.id)
    assert record.report is None
    assert [event["stage"] for event in record.events] == ["deliver engine"]


def test_a_torn_last_event_line_is_ignored(tmp_path: Path) -> None:
    run = Run(tmp_path, "usb push", {})
    run.event("stage_start", stage="one")
    with (run.path / runs.EVENTS).open("a") as stream:
        stream.write('{"time": "torn')

    assert [event["kind"] for event in load_run(tmp_path, run.id).events] == ["stage_start"]


def test_loading_rejects_an_id_that_escapes_the_runs_root(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        load_run(tmp_path, "../outside")
    with pytest.raises(FileNotFoundError):
        load_run(tmp_path, "missing")
