"""Versioned USB delivery plan: what to put on a stick, in what order, and what happened.

The host plans; an executor next to the stick carries the plan out. Operations run in
order, so the operation order is the install order and database installs come last.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any, Literal, Mapping, cast

PLAN_VERSION = 1
STAGING = ".music-manager-staging"

type OperationKind = Literal["copy", "send", "install"]
type OperationStatus = Literal["done", "failed"]


def staged(name: str) -> str:
    """Stick path where a received file waits for install."""
    return f"{STAGING}/{name}"


@dataclass(frozen=True)
class Operation:
    """One executor step.

    ``send`` reads the host file ``source`` and receives it at ``target`` staging.
    ``copy`` copies ``source`` (a stick path) to ``target``; ``fallback`` is the host file
    to send instead when the stick copy fails. ``install`` verifies the staged file's
    ``sha256`` and renames it to ``target``; ``database`` marks a library database.
    """

    kind: OperationKind
    target: str
    sha256: str
    source: str | None = None
    size: int = 0
    previous: str | None = None
    fallback: str | None = None
    database: bool = False

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"kind": self.kind, "target": self.target, "sha256": self.sha256}
        if self.source is not None:
            data["source"] = self.source
        if self.size:
            data["size"] = self.size
        if self.previous is not None:
            data["previous"] = self.previous
        if self.fallback is not None:
            data["fallback"] = self.fallback
        if self.database:
            data["database"] = True
        return data

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Operation:
        kind = data["kind"]
        if kind not in ("copy", "send", "install"):
            raise ValueError(f"Unknown operation kind: {kind}")
        return cls(
            kind=kind,
            target=str(data["target"]),
            sha256=str(data["sha256"]),
            source=None if data.get("source") is None else str(data["source"]),
            size=int(data.get("size", 0)),
            previous=None if data.get("previous") is None else str(data["previous"]),
            fallback=None if data.get("fallback") is None else str(data["fallback"]),
            database=bool(data.get("database", False)),
        )


@dataclass(frozen=True)
class OperationResult:
    kind: OperationKind
    target: str
    status: OperationStatus
    sha256: str
    detail: str | None = None

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "kind": self.kind,
            "target": self.target,
            "status": self.status,
            "sha256": self.sha256,
        }
        if self.detail is not None:
            data["detail"] = self.detail
        return data

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> OperationResult:
        return cls(
            kind=cast(OperationKind, data["kind"]),
            target=str(data["target"]),
            status=cast(OperationStatus, data["status"]),
            sha256=str(data["sha256"]),
            detail=None if data.get("detail") is None else str(data["detail"]),
        )


@dataclass(frozen=True)
class AudioCounts:
    """How the stick's Engine audio compared with the generation when planned."""

    reused: int = 0
    missing: int = 0
    changed: int = 0
    copied: int = 0

    def to_json(self) -> dict[str, int]:
        return {
            "reused": self.reused,
            "missing": self.missing,
            "changed": self.changed,
            "copied": self.copied,
        }


@dataclass(frozen=True)
class DeliveryPlan:
    """A JSON-serialisable request for one stick, plus per-operation results once run.

    ``databases`` maps each library database to the SHA-256 it had on the stick when
    planned (None when absent); an executor refuses the plan if that changed.
    """

    stick: uuid.UUID | None
    databases: Mapping[str, str | None]
    audio: AudioCounts
    operations: tuple[Operation, ...]
    results: tuple[OperationResult, ...] = ()
    version: int = PLAN_VERSION

    def to_json(self) -> str:
        return json.dumps(
            {
                "version": self.version,
                "stick": None if self.stick is None else str(self.stick),
                "databases": self.databases,
                "audio": self.audio.to_json(),
                "operations": [operation.to_json() for operation in self.operations],
                "results": [result.to_json() for result in self.results],
            },
            indent=2,
            sort_keys=True,
        )

    def digest(self) -> str:
        """SHA-256 of the plan's decisions, independent of any recorded results."""
        decisions = {
            "stick": None if self.stick is None else str(self.stick),
            "databases": dict(self.databases),
            "operations": [operation.to_json() for operation in self.operations],
        }
        return hashlib.sha256(json.dumps(decisions, sort_keys=True).encode()).hexdigest()

    @classmethod
    def from_json(cls, text: str) -> DeliveryPlan:
        raw = cast(dict[str, Any], json.loads(text))
        version = int(raw["version"])
        if version != PLAN_VERSION:
            raise ValueError(f"Unsupported delivery plan version: {version}")
        stick = raw.get("stick")
        audio = cast(dict[str, Any], raw.get("audio", {}))
        return cls(
            stick=None if stick is None else uuid.UUID(str(stick)),
            databases={
                str(name): None if digest is None else str(digest)
                for name, digest in cast(dict[str, Any], raw["databases"]).items()
            },
            audio=AudioCounts(
                reused=int(audio.get("reused", 0)),
                missing=int(audio.get("missing", 0)),
                changed=int(audio.get("changed", 0)),
                copied=int(audio.get("copied", 0)),
            ),
            operations=tuple(
                Operation.from_json(entry)
                for entry in cast(list[dict[str, Any]], raw["operations"])
            ),
            results=tuple(
                OperationResult.from_json(entry)
                for entry in cast(list[dict[str, Any]], raw.get("results", []))
            ),
            version=version,
        )
