"""Typer CLI entry point for music-manager."""

from __future__ import annotations

import json
import os
import sqlite3
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from time import monotonic
from typing import cast

import typer

from . import refresh as refresh_workflow
from . import runs
from .config import (
    DEFAULT_CONFIG_PATH,
    AppConfig,
    ConfigError,
    UsbConfig,
    UsbDeviceConfig,
    apply_export_overrides,
    apply_import_overrides,
    load_config,
    load_refresh_config,
    load_runs_dir,
    load_usb_config,
    load_usb_device_config,
)
from .contracts import AdapterWarning, SyncResult
from .formats.engine import usb
from .formats.engine.analysis import managed_analysis_saved
from .formats.engine.performance import capture
from .formats.engine.start_cues import prepare
from .formats.rekordbox.performance import write_snapshot
from .model.performance import select
from .paths.uri import FileUriMapping
from .reporting import utc_now, write_run_report
from .services import run_export, run_import
from .usb import build_report, generation, pioneer, review_report, sftp, terminal
from .usb.delivery import StickState, pull, push
from .usb.executor import DeliveryError, Executor, LocalExecutor, stick_lock
from .usb.manager import OPERATION_ERRORS, Connect, Manager
from .usb.sftp import SshExecutor

app = typer.Typer(
    help="Sync playlists between Traktor NML and M3U through a rebuildable local store.",
    no_args_is_help=True,
)


@app.command()
def version() -> None:
    """Show the current bootstrap version marker."""
    typer.echo("music-manager bootstrap")


@app.command(name="refresh")
def refresh_command(config: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config")) -> None:
    """Run the configured refresh units in order; stop at the first failure."""
    try:
        settings = load_refresh_config(config)
        with runs.begin(
            load_runs_dir(config),
            "refresh",
            {"config": str(config), "units": list(settings.units)},
            requester=_requester(),
            next_action="Fix the failing unit, then run refresh again.",
        ) as run:
            outcome, steps = refresh_workflow.run(settings, run)
            run.finish(
                outcome,
                payload={"steps": [step.__dict__ for step in steps]},
                next_action=None
                if outcome == "succeeded"
                else "Fix the failing unit, then run refresh again.",
            )
    except ConfigError as exc:
        typer.echo(f"ERROR code=config_error detail={exc}", err=True)
        raise typer.Exit(code=1) from exc
    for step in steps:
        line = f"STEP unit={step.unit} status={step.status} seconds={step.seconds}"
        typer.echo(line + (f" detail={step.detail}" if step.detail else ""))
        formats = cast(
            list[dict[str, object]], step.report.get("formats", []) if step.report else []
        )
        for entry in formats:
            kept = entry.get("previous") or "none"
            state = (
                f"generation={entry['generation']}"
                if entry.get("error") is None
                else f"failed previous={kept} detail={entry['error']}"
            )
            typer.echo(f"  format={entry['format']} {state}")
    typer.echo(f"SUMMARY status={outcome}")
    if outcome != "succeeded":
        raise typer.Exit(code=1)


@app.command(name="import")
def import_command(  # noqa: A001 - shadows built-in intentionally for CLI name
    format: str = typer.Option(..., "--format", help="Source format: nml, m3u"),  # noqa: A002
    config: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config"),
    store: Path | None = typer.Option(None, "--store"),
    collection: Path | None = typer.Option(None, "--collection"),
    import_dir: Path | None = typer.Option(None, "--import-dir"),
    report_file: Path | None = typer.Option(
        None,
        "--report-file",
        help="Write a JSON run report to this path after the run",
    ),
    fail_on_warning: bool = typer.Option(
        False, "--fail-on-warning", help="Exit with status 2 if any warnings are emitted"
    ),
) -> None:
    """Read a source format wholesale into the store."""
    _run(
        "import_failed",
        lambda cfg: run_import(cfg, format),
        lambda cfg: apply_import_overrides(
            cfg,
            format=format,
            store_path=store,
            collection_path=collection,
            import_dir=import_dir,
        ),
        config,
        command_name="import",
        format=format,
        report_file=report_file,
        fail_on_warning=fail_on_warning,
    )


@app.command()
def export(
    format: str = typer.Option(  # noqa: A002
        ..., "--format", help="Target format: m3u, nml, itunes, rekordbox, engine"
    ),
    config: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config"),
    store: Path | None = typer.Option(None, "--store"),
    output_dir: Path | None = typer.Option(None, "--output-dir"),
    collection: Path | None = typer.Option(None, "--collection"),
    sandbox_name: str | None = typer.Option(None, "--sandbox-name"),
    output_file: Path | None = typer.Option(None, "--output-file"),
    location_base: str | None = typer.Option(
        None,
        "--location-base",
        help="Absolute file: URI base for consumer Locations",
    ),
    check_base_path: Path | None = typer.Option(
        None,
        "--check-base-path",
        help="Local mount used only for missing-file warnings",
    ),
    engine_database: Path | None = typer.Option(
        None,
        "--engine-database",
        help="Existing Engine DJ media database (m.db) target",
    ),
    engine_track_prefix: str | None = typer.Option(
        None,
        "--engine-track-prefix",
        help="Engine track path prefix, default ..",
    ),
    engine_managed_root: str | None = typer.Option(
        None,
        "--engine-managed-root",
        help="Owned Engine top-level playlist, default 'Playlist Sync'",
    ),
    engine_check_base_path: Path | None = typer.Option(
        None,
        "--engine-check-base-path",
        help="Local mount used only for missing-file warnings",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Rehearse the export against isolated temporary targets"
    ),
    report_file: Path | None = typer.Option(
        None,
        "--report-file",
        help="Write a JSON run report to this path after the run",
    ),
    fail_on_warning: bool = typer.Option(
        False, "--fail-on-warning", help="Exit with status 2 if any warnings are emitted"
    ),
) -> None:
    """Write the store to a target format; store-only, no source format is read."""
    _run(
        "export_failed",
        lambda cfg: run_export(cfg, format, dry_run=dry_run),
        lambda cfg: apply_export_overrides(
            cfg,
            format=format,
            store_path=store,
            collection_path=collection,
            output_dir=output_dir,
            sandbox_name=sandbox_name,
            output_file=output_file,
            location_base=location_base,
            check_base_path=check_base_path,
            engine_database=engine_database,
            engine_track_prefix=engine_track_prefix,
            engine_managed_root=engine_managed_root,
            engine_check_base_path=engine_check_base_path,
        ),
        config,
        command_name="export",
        format=format,
        report_file=report_file,
        fail_on_warning=fail_on_warning,
        dry_run=dry_run,
    )


@app.command(name="engine-analysis")
def engine_analysis(
    config: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config"),
    engine_database: Path | None = typer.Option(
        None, "--engine-database", help="Engine DJ media database (m.db) to read"
    ),
    engine_managed_root: str | None = typer.Option(
        None, "--engine-managed-root", help="Owned Engine top-level playlist"
    ),
) -> None:
    """Print JSON mapping each managed Engine track ID to whether its analysis is saved.

    Read-only and safe while Engine DJ is open; exits 75 if the database stays locked.
    """
    try:
        engine = apply_export_overrides(
            load_config(config),
            format="engine",
            engine_database=engine_database,
            engine_managed_root=engine_managed_root,
        ).engine
        assert engine.database_path is not None
        saved = managed_analysis_saved(engine.database_path, engine.managed_root)
    except sqlite3.OperationalError as exc:
        if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
            typer.echo(f"ERROR code=engine_analysis_failed detail={exc}", err=True)
            raise typer.Exit(code=1) from exc
        typer.echo("ERROR code=engine_busy detail=database is locked", err=True)
        raise typer.Exit(code=75) from exc
    except ConfigError as exc:
        typer.echo(f"ERROR code=config_error detail={exc}", err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        typer.echo(f"ERROR code=engine_analysis_failed detail={exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(json.dumps({str(track_id): done for track_id, done in saved.items()}))


@app.command(name="engine-start-cues")
def engine_start_cues(
    engine_database: Path = typer.Option(..., "--engine-database"),
    engine_managed_root: str = typer.Option("Playlist Sync", "--engine-managed-root"),
    track_ids: list[int] | None = typer.Option(None, "--track-id"),
    apply: bool = typer.Option(False, "--apply"),
) -> None:
    """Preview or seed empty Hot Cue A slots while Engine is closed."""
    changes = _usb_step(
        lambda: prepare(engine_database, engine_managed_root, track_ids or (), apply=apply)
    )
    for path, seconds in changes:
        typer.echo(f"{seconds:.3f}s  {path}")
    typer.echo(f"SUMMARY start_cues={len(changes)} applied={str(apply).lower()}")


usb_app = typer.Typer(help="Build USB library exports and deliver them to a stick.")
app.add_typer(usb_app, name="usb")


USB_FORMAT_OPTION = typer.Option(None, "--format", help="Select engine or pioneer (repeatable)")
USB_LOCAL_OPTION = typer.Option(
    False, "--local", help="Treat --root as a path mounted on this machine"
)


def _usb_target(settings: UsbConfig, config: Path, root: str, local: bool) -> Connect:
    if local:
        return lambda: _local_executor(settings.state_dir, root)
    device = load_usb_device_config(config)
    return lambda: _ssh_executor(device, settings.state_dir, root)


@contextmanager
def _local_executor(state_dir: Path, root: str) -> Generator[Executor, None, None]:
    with stick_lock(state_dir):
        yield LocalExecutor(root)


@contextmanager
def _ssh_executor(
    device: UsbDeviceConfig, state_dir: Path, root: str
) -> Generator[Executor, None, None]:
    with sftp.session(device, state_dir) as client:
        yield SshExecutor(client, root)


@usb_app.command(name="build")
def usb_build(
    config: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config"),
    formats: list[str] | None = USB_FORMAT_OPTION,
    report_file: Path | None = typer.Option(
        None, "--report-file", help="Write a JSON report of each format's outcome"
    ),
) -> None:
    """Stage USB generations from the closed Engine library.

    A failed format keeps its previous generation and does not stop the others."""

    def build(run: runs.Run) -> list[build_report.Outcome]:
        settings = load_usb_config(config, formats)
        outcomes: list[build_report.Outcome] = []
        with generation.lock(settings.output_dir):
            for name in settings.formats:
                output = settings.output_dir / name
                args = (settings.library, output, settings.playlist_root)
                previous = build_report.published_name(output)
                began = monotonic()
                built: str | None = None
                error: str | None = None
                with run.stage(f"build {name}") as stage:
                    try:
                        built = (
                            usb.build(*args).generation
                            if name == "engine"
                            else pioneer.build(*args)
                        ).path.name
                    except OPERATION_ERRORS as exc:
                        error = str(exc)
                        stage.outcome("failed", error)
                        stage.error(error, code=type(exc).__name__)
                seconds = round(monotonic() - began, 1)
                outcome = build_report.Outcome(name, previous, built, error, seconds)
                outcomes.append(outcome)
                typer.echo(outcome.summary())
        return outcomes

    def record(run: runs.Run) -> list[build_report.Outcome]:
        outcomes = build(run)
        status = build_report.status(outcomes)
        run.finish(
            status,
            payload={"formats": [asdict(outcome) for outcome in outcomes]},
            counters={
                "formats": len(outcomes),
                "failed": sum(outcome.error is not None for outcome in outcomes),
            },
            next_action=None
            if status == "succeeded"
            else "Fix the failing format, then build again.",
        )
        return outcomes

    started = utc_now()
    outcomes = _usb_step(
        lambda: _recorded(config, "usb build", {"config": str(config), "formats": formats}, record)
    )
    if report_file is not None:
        build_report.write(report_file, started, utc_now(), outcomes)
    if any(outcome.error is not None for outcome in outcomes):
        raise typer.Exit(code=1)


@usb_app.command(name="rekordbox-xml")
def usb_rekordbox_xml(
    output: Path = typer.Option(..., "--output-file"),
    location_base: str = typer.Option(
        ..., "--location-base", help="Engine Library folder's file: URI in rekordbox"
    ),
    config: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config"),
) -> None:
    """Export the closed Engine library to XML for a native rekordbox reference build."""

    def run() -> None:
        settings = load_usb_config(config)
        locations = FileUriMapping(location_base)
        snapshot = select(capture(settings.library / "Database2/m.db"), settings.playlist_root)
        write_snapshot(snapshot, locations, output)
        typer.echo(f"SUMMARY tracks={len(snapshot.tracks)} output={output}")

    _usb_step(run)


@usb_app.command(name="push")
def usb_push(
    root: str = typer.Option(..., "--root", help="Stick root path"),
    config: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config"),
    formats: list[str] | None = USB_FORMAT_OPTION,
    local: bool = USB_LOCAL_OPTION,
    apply: bool = typer.Option(False, "--apply", help="Write to the stick; default previews"),
    files: bool = typer.Option(False, "--files", help="List every file to send"),
    rescan: bool = typer.Option(False, "--rescan", help="Ignore cached Engine audio hashes"),
    reviewed: str | None = typer.Option(
        None, "--reviewed", help="SHA-256 of an edited Engine stick database that may be replaced"
    ),
) -> None:
    """Send the selected libraries to the same stick, databases last."""

    def deliver(run: runs.Run) -> None:
        settings = load_usb_config(config, formats)
        if "engine" not in settings.formats and (reviewed is not None or rescan):
            raise ConfigError("--reviewed and --rescan apply only to Engine")
        connect = _usb_target(settings, config, root, local)
        artifacts: dict[str, str] = {}
        previews: dict[str, object] = {}
        counters = {"files": 0, "bytes": 0}
        with generation.lock(settings.output_dir):
            exports = {
                name: generation.current(settings.output_dir / name) for name in settings.formats
            }
            with connect() as executor:
                stick = executor.enter_stick(mark=False)

                def register(format_name: str) -> StickState:
                    nonlocal stick
                    stick = executor.enter_stick(mark=True)
                    return StickState(settings.state_dir, stick, format_name)

                for name, export in exports.items():
                    with run.stage(f"deliver {name}") as stage:
                        state = StickState(settings.state_dir, stick, name)
                        preview = state.preview() if apply else None
                        if name == "engine":
                            try:
                                pulled = pull(executor, state, usb.DATABASE)
                            except FileNotFoundError:
                                pass
                            else:
                                export = usb.adopt(export, pulled.snapshot, state.path / "adopted")
                        result = push(
                            executor,
                            export,
                            state,
                            apply=apply,
                            reviewed=reviewed,
                            rescan=rescan,
                            register=(lambda: register(name)) if stick is None else None,
                            progress=lambda label, sent, total: stage.progress(sent, total, label),
                        )
                        for path in result.files if files else ():
                            typer.echo(path)
                        for group, count in Counter(p.split("/")[0] for p in result.files).items():
                            typer.echo(f"  {group}: {count} files")
                        if name == "engine":
                            typer.echo(
                                f"Audio: {result.audio_reused} verified/reused, "
                                f"{result.audio_missing} missing, {result.audio_changed} changed, "
                                f"{result.audio_copied} copied on the stick"
                            )
                        typer.echo(
                            f"SUMMARY format={name} files={len(result.files)} bytes={result.bytes} "
                            f"applied={str(result.applied).lower()}"
                        )
                        stage.count(files=len(result.files), bytes=result.bytes)
                        counters["files"] += len(result.files)
                        counters["bytes"] += result.bytes
                        if result.plan is not None:
                            plan = result.plan
                            artifacts[name] = run.artifact(f"plan-{name}.json", plan.to_json())
                            if not apply:
                                state.save_preview(
                                    {
                                        "version": 1,
                                        "run": run.id,
                                        "databases": dict(plan.databases),
                                        "plan_sha256": plan.digest(),
                                    }
                                )
                            elif preview is not None:
                                previews[name] = preview
        run.finish("succeeded", counters=counters, artifacts=artifacts, previews=previews)
        if apply:
            typer.echo("Delivery complete. Stop the SFTP server, then eject the drive.")

    _usb_step(
        lambda: _recorded(
            config,
            "usb push",
            {
                "root": root,
                "formats": formats,
                "local": local,
                "apply": apply,
                "files": files,
                "rescan": rescan,
                "reviewed": reviewed,
            },
            deliver,
            refused=(DeliveryError,),
            next_action="Review the stick database and preview again.",
        )
    )


@usb_app.command(name="manage")
def usb_manage(
    root: str = typer.Option(..., "--root", help="Stick root path"),
    config: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config"),
    formats: list[str] | None = USB_FORMAT_OPTION,
    local: bool = USB_LOCAL_OPTION,
) -> None:
    """Review player edits and deliver selected prepared playlists interactively."""

    def run() -> None:
        settings = load_usb_config(config, formats)
        connect = _usb_target(settings, config, root, local)
        terminal.run(Manager(settings, settings.state_dir, root, connect))

    _usb_step(run)


@usb_app.command(name="review")
def usb_review(
    root: str = typer.Option(..., "--root", help="Stick root path on the SFTP server"),
    approve: str | None = typer.Option(
        None, "--approve", help="Approval code from a previous review; writes it into Engine"
    ),
    config: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config"),
    diff: bool = typer.Option(False, "--diff", help="Show all eligible changes"),
) -> None:
    """Review stick edits or apply them, excluding the main cue."""

    def review(run: runs.Run) -> usb.Review:
        engine = load_usb_config(config, ["engine"])
        device = load_usb_device_config(config)
        with run.stage("approve" if approve is not None else "review") as stage:
            with sftp.session(device, engine.state_dir) as client:
                executor = SshExecutor(client, root)
                stick = executor.enter_stick(mark=False)
                state = StickState(engine.state_dir, stick)
                pulled = pull(executor, state, usb.DATABASE)
                if approve is None:
                    result = usb.review(engine.library, pulled.snapshot)
                    stage.count(changes=len(result.changes), selected=len(result.selected))
                    return result
                result = usb.apply_review(engine.library, pulled.snapshot, approve)
                if stick is not None:
                    state.accept(pulled.sha256)
                else:
                    typer.echo(
                        "For the first push, confirm the existing Engine database with "
                        f"--reviewed {pulled.sha256}."
                    )
                stage.count(applied=len(result.selected))
                return result

    def record(run: runs.Run) -> usb.Review:
        result = review(run)
        run.finish("succeeded", payload=review_report.document(result, applied=approve is not None))
        return result

    result = _usb_step(
        lambda: _recorded(
            config,
            "usb review",
            {"root": root, "approve": approve, "diff": diff},
            record,
            next_action="Reopen Sync Manager and run usb review again.",
        )
    )
    review_report.show(result, full=diff, applied=approve is not None)


def _usb_step[T](step: Callable[[], T]) -> T:
    try:
        return step()
    except ConfigError as exc:
        typer.echo(f"ERROR code=config_error detail={exc}", err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        typer.echo(f"ERROR code=usb_failed detail={exc}", err=True)
        raise typer.Exit(code=1) from exc


def _requester() -> str | None:
    """Who started the run, when the environment knows (systemd sets neither)."""
    return os.environ.get("SUDO_USER") or os.environ.get("USER") or None


def _recorded[T](
    config: Path,
    command: str,
    arguments: dict[str, object],
    work: Callable[[runs.Run], T],
    *,
    refused: tuple[type[BaseException], ...] = (),
    next_action: str | None = None,
) -> T:
    """Record one operator action as a run; its failures still reach the caller."""
    with runs.begin(
        load_runs_dir(config),
        command,
        arguments,
        requester=_requester(),
        refused=refused,
        next_action=next_action,
    ) as run:
        return work(run)


def _run(
    error_code: str,
    command: Callable[[AppConfig], SyncResult],
    resolve: Callable[[AppConfig], AppConfig],
    config_path: Path,
    *,
    command_name: str,
    format: str,  # noqa: A002
    fail_on_warning: bool = False,
    report_file: Path | None = None,
    dry_run: bool = False,
) -> None:
    started = utc_now()
    try:
        result = command(resolve(load_config(config_path)))
    except ConfigError as exc:
        _write_failure_report(
            report_file, "config_error", exc, command_name, format, started, dry_run
        )
        typer.echo(f"ERROR code=config_error detail={exc}", err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        _write_failure_report(report_file, error_code, exc, command_name, format, started, dry_run)
        typer.echo(f"ERROR code={error_code} detail={exc}", err=True)
        raise typer.Exit(code=1) from exc

    _emit(result)
    exit_status = 2 if fail_on_warning and result.warnings else 0
    if report_file is not None:
        warning = write_run_report(
            report_file,
            command=command_name,
            format=format,
            started=started,
            finished=utc_now(),
            result=result,
            exit_status=exit_status,
            dry_run=dry_run,
        )
        if warning is not None:
            detail = f' detail="{warning.detail}"' if warning.detail else ""
            typer.echo(f"WARNING code={warning.code}{detail}", err=True)
    if exit_status == 2:
        raise typer.Exit(code=2)


def _write_failure_report(
    report_file: Path | None,
    error_code: str,
    exc: Exception,
    command_name: str,
    format: str,  # noqa: A002
    started: str,
    dry_run: bool,
) -> None:
    """Record a hard failure in the run report before the CLI exits 1."""
    if report_file is None:
        return
    warning = write_run_report(
        report_file,
        command=command_name,
        format=format,
        started=started,
        finished=utc_now(),
        result=None,
        exit_status=1,
        error=AdapterWarning(code=error_code, message=str(exc)),
        dry_run=dry_run,
    )
    if warning is not None:
        detail = f' detail="{warning.detail}"' if warning.detail else ""
        typer.echo(f"WARNING code={warning.code}{detail}", err=True)


def _emit(result: SyncResult) -> None:
    for warning in result.warnings:
        detail = f' detail="{warning.detail}"' if warning.detail else ""
        playlist = f' playlist="{warning.playlist}"' if warning.playlist else ""
        typer.echo(f"WARNING code={warning.code}{playlist}{detail}", err=True)

    counts = " ".join(f"{key}={value}" for key, value in result.counts.items())
    if result.provenance is not None:
        counts += (
            f" source_format={result.provenance.source_format}"
            f" imported_at={result.provenance.imported_at}"
        )
    typer.echo(f"SUMMARY {counts}")


def main() -> None:
    app()


__all__ = ["AdapterWarning", "app", "main"]
