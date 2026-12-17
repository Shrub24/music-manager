"""Run the configured refresh units in order and report one outcome."""

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, time
from typing import cast

from .config import RefreshConfig
from .runs import Run, RunStatus, StageStatus


@dataclass(frozen=True)
class Step:
    unit: str
    status: StageStatus
    seconds: float
    detail: str | None = None
    report: dict[str, object] | None = None


def run(config: RefreshConfig, record: Run) -> tuple[RunStatus, list[Step]]:
    steps: list[Step] = []
    for unit in config.units:
        if steps and steps[-1].status != "succeeded":
            previous = steps[-1]
            steps.append(Step(unit, "skipped", 0.0))
            with record.stage(unit) as stage:
                stage.outcome("skipped", f"An earlier unit did not succeed: {previous.unit}")
            continue
        began, wall = monotonic(), time()
        with record.stage(unit) as stage:
            # A oneshot start returns when the unit finishes; its own conflicts still apply.
            started_unit = subprocess.run(
                ["systemctl", "start", unit], capture_output=True, text=True, check=False
            )
            report = _report(config.reports.get(unit), wall)
            status: StageStatus = "succeeded" if started_unit.returncode == 0 else "failed"
            if report is not None and report.get("status") == "partial":
                status = "partial"
            detail = None if status == "succeeded" else _detail(unit, started_unit.stderr)
            stage.outcome(status, detail)
            steps.append(Step(unit, status, round(monotonic() - began, 1), detail, report))
    return _outcome(steps), steps


def _outcome(steps: list[Step]) -> RunStatus:
    statuses = {step.status for step in steps}
    if "failed" in statuses:
        return "failed"
    return "partial" if "partial" in statuses else "succeeded"


def _report(path: Path | None, since: float) -> dict[str, object] | None:
    # A report left by an earlier run would describe the wrong outcome.
    if path is None or not path.is_file() or path.stat().st_mtime < since:
        return None
    return cast(dict[str, object], json.loads(path.read_text()))


def _detail(unit: str, stderr: str) -> str:
    result = subprocess.run(
        ["systemctl", "show", "--property=Result", "--value", unit],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    message = stderr.strip().splitlines()[-1] if stderr.strip() else ""
    return "; ".join(filter(None, (f"result={result}" if result else "", message)))
