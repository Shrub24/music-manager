"""Run records: one directory per operator action, readable by any later client.

The process doing the work writes its own run, so no queue or daemon is involved:
``<root>/<run id>/`` holds ``request.json`` (what was asked), ``events.jsonl``
(one JSON object per line, appended as work proceeds) and ``report.json`` (the
versioned outcome, written last). A directory with no report belongs to an
interrupted run and the reader reports it as such.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Any, Final, Literal, cast

from .fs import write_atomic
from .reporting import utc_now

REQUEST_VERSION: Final = 1
REPORT_VERSION: Final = 1
REQUEST: Final = "request.json"
EVENTS: Final = "events.jsonl"
REPORT: Final = "report.json"
INTERRUPTED: Final = "interrupted"
PROGRESS_INTERVAL: Final = 1.0

type RunStatus = Literal["succeeded", "partial", "failed", "refused"]
type StageStatus = Literal["succeeded", "partial", "failed", "refused", "skipped"]
type EventKind = Literal["stage_start", "stage_end", "progress", "warning", "error"]


def new_id(moment: datetime | None = None) -> str:
    """A run id that sorts by time; the suffix keeps concurrent runs distinct."""
    stamp = (moment or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{stamp}-{secrets.token_hex(3)}"


class Run:
    """One operator action being recorded under its own directory."""

    def __init__(
        self,
        root: Path,
        command: str,
        arguments: Mapping[str, object],
        *,
        requester: str | None = None,
        run_id: str | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.id = run_id or new_id()
        self.path = root / self.id
        self.command = command
        self.started = utc_now()
        self.finished_at: str | None = None
        self.stages: list[dict[str, object]] = []
        self.clock = clock
        self._began = clock()
        self._last_progress = clock() - PROGRESS_INTERVAL
        self.path.mkdir(mode=0o700, parents=True)
        self._write(
            REQUEST,
            {
                "version": REQUEST_VERSION,
                "run": self.id,
                "command": command,
                "arguments": dict(arguments),
                "requester": requester,
                "started": self.started,
            },
        )

    @property
    def finished(self) -> bool:
        return self.finished_at is not None

    def event(
        self,
        kind: EventKind,
        *,
        stage: str | None = None,
        message: str | None = None,
        counters: Mapping[str, int] | None = None,
        **fields: object,
    ) -> dict[str, object]:
        """Append one event line; the log is only ever appended to."""
        entry: dict[str, object] = {"time": utc_now(), "kind": kind}
        if stage is not None:
            entry["stage"] = stage
        if message is not None:
            entry["message"] = message
        if counters:
            entry["counters"] = dict(counters)
        entry.update({key: value for key, value in fields.items() if value is not None})
        with (self.path / EVENTS).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry) + "\n")
        return entry

    def progress(self, stage: str, sent: int, total: int, message: str | None = None) -> None:
        """Record byte progress at most once per interval; the final state always lands."""
        moment = self.clock()
        if sent < total and moment - self._last_progress < PROGRESS_INTERVAL:
            return
        self._last_progress = moment
        self.event(
            "progress", stage=stage, message=message, counters={"sent": sent, "total": total}
        )

    @contextmanager
    def stage(self, name: str) -> Generator[Stage]:
        """Record a named step; its outcome is written even when the step raises."""
        record = Stage(self, name, self.clock())
        self.event("stage_start", stage=name)
        try:
            yield record
        except BaseException as exc:
            record.close("failed", str(exc) or type(exc).__name__)
            raise
        else:
            record.close(record.status, record.detail)

    def artifact(self, name: str, document: object) -> str:
        """Write a JSON artefact beside the log and return the name to reference it."""
        text = (
            document
            if isinstance(document, str)
            else json.dumps(document, indent=2, sort_keys=True) + "\n"
        )
        write_atomic(self.path / name, text.encode("utf-8"))
        return name

    def finish(
        self,
        status: RunStatus,
        *,
        payload: object | None = None,
        artifacts: Mapping[str, str] | None = None,
        previews: Mapping[str, object] | None = None,
        counters: Mapping[str, int] | None = None,
        error: Mapping[str, object] | None = None,
        next_action: str | None = None,
    ) -> dict[str, object]:
        """Write the final report exactly once."""
        if self.finished_at is not None:
            raise RuntimeError(f"Run {self.id} already has a report")
        self.finished_at = utc_now()
        document: dict[str, object] = {
            "version": REPORT_VERSION,
            "run": self.id,
            "command": self.command,
            "status": status,
            "started": self.started,
            "finished": self.finished_at,
            "seconds": round(self.clock() - self._began, 3),
            "stages": self.stages,
        }
        optional: dict[str, object | None] = {
            "counters": dict(counters) if counters else None,
            "artifacts": dict(artifacts) if artifacts else None,
            "previews": dict(previews) if previews else None,
            "payload": payload,
            "error": dict(error) if error else None,
            "next_action": next_action,
        }
        document.update({key: value for key, value in optional.items() if value is not None})
        self._write(REPORT, document)
        return document

    def _write(self, name: str, document: object) -> None:
        write_atomic(self.path / name, (json.dumps(document, indent=2) + "\n").encode("utf-8"))


@dataclass
class Stage:
    """One named step of a run, closed with a status and optional counters."""

    run: Run
    name: str
    began: float
    status: StageStatus = "succeeded"
    detail: str | None = None
    counters: dict[str, int] = field(default_factory=dict[str, int])

    def outcome(self, status: StageStatus, detail: str | None = None) -> None:
        self.status, self.detail = status, detail

    def count(self, **counters: int) -> None:
        self.counters.update(counters)

    def progress(self, sent: int, total: int, message: str | None = None) -> None:
        self.run.progress(self.name, sent, total, message)

    def warning(self, message: str, *, code: str | None = None, detail: str | None = None) -> None:
        self.run.event("warning", stage=self.name, message=message, code=code, detail=detail)

    def error(self, message: str, *, code: str | None = None, detail: str | None = None) -> None:
        self.run.event("error", stage=self.name, message=message, code=code, detail=detail)

    def close(self, status: StageStatus, detail: str | None) -> None:
        seconds = round(self.run.clock() - self.began, 3)
        self.run.event(
            "stage_end",
            stage=self.name,
            status=status,
            seconds=seconds,
            detail=detail,
            counters=self.counters or None,
        )
        entry: dict[str, object] = {"stage": self.name, "status": status, "seconds": seconds}
        if detail is not None:
            entry["detail"] = detail
        if self.counters:
            entry["counters"] = dict(self.counters)
        self.run.stages.append(entry)


@contextmanager
def begin(
    root: Path,
    command: str,
    arguments: Mapping[str, object],
    *,
    requester: str | None = None,
    refused: tuple[type[BaseException], ...] = (),
    next_action: str | None = None,
) -> Generator[Run]:
    """Record one operator action; an escaping exception still leaves a final report."""
    run = Run(root, command, arguments, requester=requester)
    try:
        yield run
    except BaseException as exc:
        if not run.finished:
            run.finish(
                "refused" if isinstance(exc, refused) else "failed",
                error={"type": type(exc).__name__, "message": str(exc) or type(exc).__name__},
                next_action=next_action,
            )
        raise
    else:
        if not run.finished:
            raise RuntimeError(f"Run {run.id} ended without a report")


@dataclass(frozen=True)
class RunSummary:
    id: str
    command: str | None
    started: str | None
    finished: str | None
    status: str


@dataclass(frozen=True)
class RunRecord:
    summary: RunSummary
    request: Mapping[str, Any] | None
    report: Mapping[str, Any] | None
    events: tuple[Mapping[str, Any], ...]


def list_runs(root: Path) -> tuple[RunSummary, ...]:
    """Every run under ``root``, newest first (ids sort by time)."""
    if not root.is_dir():
        return ()
    return tuple(
        _summary(path)
        for path in sorted(root.iterdir(), key=lambda entry: entry.name, reverse=True)
        if path.is_dir() and _is_run(path)
    )


def load_run(root: Path, run_id: str) -> RunRecord:
    """One run with its request, report and parsed event log."""
    if not run_id or Path(run_id).name != run_id:
        raise ValueError(f"Invalid run id: {run_id!r}")
    path = root / run_id
    if not path.is_dir():
        raise FileNotFoundError(path)
    return RunRecord(
        _summary(path), _read(path / REQUEST), _read(path / REPORT), _events(path / EVENTS)
    )


def _is_run(path: Path) -> bool:
    return any((path / name).exists() for name in (REQUEST, EVENTS, REPORT))


def _summary(path: Path) -> RunSummary:
    request = _read(path / REQUEST)
    report = _read(path / REPORT)
    return RunSummary(
        id=path.name,
        command=_text(request, "command"),
        started=_text(request, "started"),
        finished=_text(report, "finished"),
        status=_text(report, "status") or INTERRUPTED,
    )


def _read(path: Path) -> Mapping[str, Any] | None:
    if not path.is_file():
        return None
    return cast(Mapping[str, Any], json.loads(path.read_text(encoding="utf-8")))


def _text(document: Mapping[str, Any] | None, key: str) -> str | None:
    value = None if document is None else document.get(key)
    return None if value is None else str(value)


def _events(path: Path) -> tuple[Mapping[str, Any], ...]:
    if not path.is_file():
        return ()
    lines = path.read_text(encoding="utf-8").splitlines()
    parsed: list[Mapping[str, Any]] = []
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            parsed.append(cast(Mapping[str, Any], json.loads(line)))
        except json.JSONDecodeError:
            # A crash can leave only the last line half written; earlier lines are intact.
            if index != len(lines) - 1:
                raise
    return tuple(parsed)
