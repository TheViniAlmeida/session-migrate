"""Conversion orchestration, manifests, target paths, and atomic installation."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import uuid
from collections.abc import Callable, Mapping
from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

if TYPE_CHECKING:
    from session_migrate.native_snapshots import NativeSnapshot


from session_migrate import __version__, openchamber
from session_migrate.errors import (
    FormatDetectionError,
    JsonlError,
    NativeImportPartialError,
    SessionMigrateError,
    SourceReadLimitError,
)
from session_migrate.formats import (
    antigravity,
    claude,
    codex,
    copilot,
    cursor,
    devin,
    grok,
    hermes,
    kilo,
    kimi,
    mastracode,
    muse,
    omp,
    opencode,
    opencode_v2,
    openhands,
    pi,
    qwen,
    vibe,
)
from session_migrate.formats.common import valid_rfc3339
from session_migrate.inspection import detect_path_format
from session_migrate.jsonl import (
    ensure_file_unchanged,
    file_snapshot,
    write_private_atomic,
)
from session_migrate.model import (
    AgentFormat,
    Event,
    EventKind,
    Provenance,
    Role,
    Session,
    TargetFormat,
)
from session_migrate.titles import TitlePlan, TitlePolicy, plan_target_title, validate_title

OPENCODE_HOME_UNSUPPORTED = (
    "--home is not supported for OpenCode imports; control OpenCode's normal HOME/XDG "
    "environment instead"
)
KILO_HOME_UNSUPPORTED = (
    "--home is not supported for Kilo imports; control Kilo's normal HOME/XDG environment instead"
)
OPENCODE_COMMAND_TIMEOUT_SECONDS = 30
OPENCODE_EXPORT_TIMEOUT_SECONDS = 120
# The accepted document limit excludes the fixed user-handoff label.
MAX_PORTABLE_USER_BYTES = 1024 * 1024 + len(
    b"User-provided handoff; historical transcript omitted\n\n"
)
MAX_PORTABLE_USER_EVENTS = 1024
MAX_PORTABLE_NATIVE_BYTES = 16 * 1024 * 1024


def _portable_context_text(value: object, maximum: int) -> bool:
    if (
        type(value) is not str
        or not value.strip()
        or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value)
    ):
        return False
    try:
        return len(value.encode("utf-8")) <= maximum
    except UnicodeError:
        return False


@dataclass(frozen=True, slots=True, repr=False)
class EmitContext:
    """Explicit destination metadata; no source identity, history or native proof."""

    target_format: TargetFormat
    session_id: str
    cwd: Path
    target_cli_version: str
    timestamp: str
    model_provider: str
    model: str
    target_title: str | None = None

    def __post_init__(self) -> None:
        versions = {
            TargetFormat.CLAUDE: claude.VALIDATED_CLAUDE_VERSIONS,
            TargetFormat.CODEX: codex.VALIDATED_TARGET_VERSIONS,
            TargetFormat.OPENCODE: opencode_v2.VALIDATED_VERSIONS,
        }
        if (
            type(self.target_format) is not TargetFormat
            or self.target_format not in versions
            or type(self.target_cli_version) is not str
            or self.target_cli_version not in versions[self.target_format]
            or type(self.cwd) is not type(Path())
            or not self.cwd.is_absolute()
            or ".." in self.cwd.parts
            or not _portable_context_text(str(self.cwd), 4096)
            or not _portable_context_text(self.timestamp, 64)
            or valid_rfc3339(self.timestamp) is None
            or not _portable_context_text(self.model_provider, 256)
            or not _portable_context_text(self.model, 256)
            or type(self.session_id) is not str
        ):
            raise SessionMigrateError("Portable target context is invalid or unsupported.")
        try:
            if self.target_format is TargetFormat.OPENCODE:
                valid_id = self.session_id.startswith("ses_") and (
                    uuid.UUID(hex=self.session_id[4:]).hex == self.session_id[4:]
                )
            else:
                valid_id = str(uuid.UUID(self.session_id)) == self.session_id
        except (ValueError, TypeError, AttributeError):
            valid_id = False
        if not valid_id:
            raise SessionMigrateError("Portable target identity is invalid.")
        if self.target_title is not None:
            if type(self.target_title) is not str:
                raise SessionMigrateError("Portable target title must be a plain string.")
            validate_title(self.target_title)


@dataclass(frozen=True, slots=True, repr=False)
class PortableEmission:
    """Immutable native bytes/loss metadata; never a source or projection certificate."""

    context: EmitContext
    native_bytes: bytes = field(repr=False)
    native_record_count: int
    losses: tuple[tuple[str, int], ...]

    @property
    def target_sha256(self) -> str:
        return hashlib.sha256(self.native_bytes).hexdigest()

    @property
    def dropped(self) -> Mapping[str, int]:
        return MappingProxyType(dict(self.losses))


def _portable_user_timeline(events: tuple[Event, ...]) -> tuple[Event, ...]:
    if type(events) is not tuple or not 0 < len(events) <= MAX_PORTABLE_USER_EVENTS:
        raise SessionMigrateError("Portable handoff requires a bounded immutable USER timeline.")
    total = 0
    captured = []
    for index, event in enumerate(events):
        if (
            type(event) is not Event
            or event.kind is not EventKind.MESSAGE
            or event.role is not Role.USER
            or type(event.text) is not str
            or not event.text.strip()
            or event.timestamp is not None
            or event.tool_name is not None
            or event.tool_call_id is not None
            or type(event.provenance) is not Provenance
            or type(event.provenance.record_index) is not int
            or event.provenance.record_index != index
            or type(event.provenance.record_type) is not str
            or event.provenance.record_type != "user_handoff"
            or event.provenance.source_id is not None
            or event.provenance.block_index is not None
            or type(event.payload) is not dict
        ):
            raise SessionMigrateError("Portable handoff contains unsupported event metadata.")
        if event.payload and event.payload != {
            "content_blocks": [{"type": "text", "text": event.text}]
        }:
            raise SessionMigrateError("Portable handoff contains unsupported content blocks.")
        try:
            total += len(event.text.encode("utf-8"))
        except UnicodeError:
            raise SessionMigrateError("Portable handoff text is not valid UTF-8.") from None
        if total > MAX_PORTABLE_USER_BYTES:
            raise SessionMigrateError("Portable handoff exceeds its explicit byte limit.")
        # Isolate the emitter from the caller's mutable Event.payload dictionary.
        captured.append(
            Event(
                EventKind.MESSAGE,
                Provenance(index, "user_handoff"),
                role=Role.USER,
                text=event.text,
            )
        )
    return tuple(captured)


def emit_portable(events: tuple[Event, ...], context: EmitContext) -> PortableEmission:
    """Emit reviewed USER data through existing native schemas, without a fake Session."""
    if type(context) is not EmitContext:
        raise SessionMigrateError("An explicit portable target context is required.")
    context.__post_init__()
    timeline = _portable_user_timeline(events)
    kwargs = {
        "session_id": context.session_id,
        "cwd": context.cwd,
        "cli_version": context.target_cli_version,
        "timestamp": context.timestamp,
    }
    if context.target_format is TargetFormat.CLAUDE:
        native_bytes, dropped = claude.serialize_events(
            timeline, **kwargs, model=context.model, title=context.target_title
        )
        # A USER-only Claude history has no assistant model/provider fields.
        dropped["target:model_unpersisted"] = 1
        dropped["target:provider_unpersisted"] = 1
    elif context.target_format is TargetFormat.CODEX:
        native_bytes, dropped = codex.serialize_events(
            timeline, **kwargs, model_provider=context.model_provider
        )
        dropped["target:model_unpersisted"] = 1
        if context.target_title is not None:
            dropped["target:title_unpersisted"] = 1
    else:
        native_bytes, dropped = opencode.serialize_events(
            timeline,
            **kwargs,
            provider_id=context.model_provider,
            model_id=context.model,
            title=context.target_title,
        )
        # Public v2 exports have a schema/model reference, not a client-version field.
        dropped["target:cli_version_unpersisted"] = 1
        if context.target_title is None:
            dropped["target:title_synthesized"] = 1
    if not native_bytes or len(native_bytes) > MAX_PORTABLE_NATIVE_BYTES:
        raise SessionMigrateError("Portable native output exceeds its byte limit or is empty.")
    _validate_native_bytes(native_bytes, context.target_format, context.session_id)
    return PortableEmission(
        context,
        native_bytes,
        _native_record_count(native_bytes, context.target_format),
        tuple(sorted(dropped.items())),
    )


class _NativeExportProof:
    __slots__ = ("binding", "__weakref__")

    def __new__(cls):
        raise SessionMigrateError("Native observation proof is private.")


_NATIVE_EXPORTS = WeakKeyDictionary()


def _export_binding(session, path, client, environ):
    return (
        session.source_format.value,
        session.session_id,
        session.source_sha256,
        str(path),
        str(Path(client).resolve()) if client else None,
        tuple((key, environ.get(key)) for key in ("HOME", "XDG_DATA_HOME")),
    )


def _publish_export_proof(session, path, client, environ, callback):
    if callback is not None:
        proof = object.__new__(_NativeExportProof)
        proof.binding = _export_binding(session, path, client, environ)
        _NATIVE_EXPORTS[proof] = proof.binding
        callback(proof)


def _validate_export_proof(proof, session, environ, client, *, native_path=None):
    if (
        type(proof) is not _NativeExportProof
        or proof not in _NATIVE_EXPORTS
        or proof.binding != _NATIVE_EXPORTS[proof]
    ):
        raise SessionMigrateError("Native observation has no issued loader authority.")
    path = native_path if native_path is not None else session.source_path
    observed = _export_binding(session, path, client, environ)
    if session.source_format in {AgentFormat.HERMES, AgentFormat.MASTRACODE, AgentFormat.DEVIN}:
        if proof.binding[:4] != observed[:4]:
            raise SessionMigrateError("Native database observation authority changed.")
    elif proof.binding != observed:
        raise SessionMigrateError("Native export observation authority changed.")


@dataclass(frozen=True, slots=True)
class ConversionOptions:
    target_format: TargetFormat | AgentFormat
    session_id: str | None = None
    cwd: Path | None = None
    target_cli_version: str | None = None
    model_provider: str | None = None
    model: str | None = None
    target_title: str | None = None
    title_policy: TitlePolicy | None = None
    target_parent_id: str | None = None
    reviewed_portability: bool = False

    def __post_init__(self) -> None:
        value = (
            self.target_format.value
            if isinstance(self.target_format, (TargetFormat, AgentFormat))
            else self.target_format
        )
        object.__setattr__(self, "target_format", TargetFormat(value))
        if type(self.reviewed_portability) is not bool:
            raise SessionMigrateError("Reviewed portability must be boolean")
        if self.reviewed_portability and (
            self.target_format is not TargetFormat.OPENCODE or self.target_cli_version != "2.2.5"
        ):
            raise SessionMigrateError(
                "Reviewed portability requires the exact OpenCode 2.2.5 target"
            )
        if self.target_parent_id is not None and (
            self.target_format is not TargetFormat.OPENCODE or self.target_cli_version != "2.2.5"
        ):
            raise SessionMigrateError("Session parents require the exact OpenCode 2.2.5 target")
        if self.target_title is not None:
            validate_title(self.target_title)
        if self.title_policy is not None:
            try:
                object.__setattr__(self, "title_policy", TitlePolicy(self.title_policy))
            except (TypeError, ValueError) as exc:
                raise SessionMigrateError("title policy is unsupported") from exc
            if self.target_title is None:
                raise SessionMigrateError("title policy requires an explicit target title")


@dataclass(frozen=True, slots=True)
class ConversionArtifact:
    source: Session
    target_format: TargetFormat
    session_id: str
    cwd: Path
    target_cli_version: str
    timestamp: str
    native_bytes: bytes
    native_record_count: int
    dropped: dict[str, int]
    warnings: tuple[dict[str, Any], ...]
    title_plan: TitlePlan | None = None
    transformation: Any = None
    authority_identity: Any = None
    return_link: Any = None
    reviewed_archive: dict[str, Any] | None = field(default=None, repr=False)

    @property
    def effective_target_title(self) -> str | None:
        if self.title_plan is not None and self.title_plan.policy == TitlePolicy.NATIVE:
            return self.title_plan.native_effective
        return None if self.transformation is not None else self.source.title

    @property
    def target_sha256(self) -> str:
        return hashlib.sha256(self.native_bytes).hexdigest()

    def manifest(self, *, output_path: Path | str) -> dict[str, Any]:
        target_location = (
            str(output_path.resolve()) if isinstance(output_path, Path) else output_path
        )
        document = {
            "schema_version": 2,
            "created_at": _utc_now(),
            "migration_version": __version__,
            "source": {
                "format": self.source.source_format.value,
                "path": str(self.source.source_path),
                "sha256": self.source.source_sha256,
                "session_id": self.source.session_id,
                "cli_version": self.source.cli_version,
                "records": self.source.raw_record_count,
                "events": self.source.event_counts(),
            },
            "target": {
                "format": self.target_format.value,
                "path": target_location,
                "sha256": self.target_sha256,
                "session_id": self.session_id,
                "cli_version": self.target_cli_version,
                "cwd": str(self.cwd),
                "timestamp": self.timestamp,
                "records": self.native_record_count,
            },
            "dropped_events": self.dropped,
            "warnings": list(self.warnings),
        }
        if self.source.reviewed_report is not None:
            document["mode"] = "reviewed_portability"
            document["source"]["reviewed_report"] = deepcopy(self.source.reviewed_report)
            document["reviewed_archive"] = deepcopy(self.reviewed_archive)
        if self.transformation is not None:
            from session_migrate.lineage import QualifiedIdentity, TransformationV1, _encode

            if (
                type(self.transformation) is not TransformationV1
                or type(self.authority_identity) is not QualifiedIdentity
            ):
                raise SessionMigrateError("Derived artifact authority metadata is unavailable.")
            document = {
                "schema_version": 3,
                "created_at": document["created_at"],
                "migration_version": document["migration_version"],
                "authority_source": {
                    **document["source"],
                    "identity": json.loads(_encode(self.authority_identity)),
                },
                "conversion_input": json.loads(_encode(self.transformation.input)),
                "transformation": json.loads(_encode(self.transformation)),
                "return_link": json.loads(_encode(self.return_link)) if self.return_link else None,
                "target": document["target"],
                "dropped_events": document["dropped_events"],
                "warnings": document["warnings"],
            }
            decode_derived_manifest(
                json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
            )
        return document


def decode_derived_manifest(payload: bytes) -> dict[str, Any]:
    """Closed summary manifest v3; content documents never belong in this wire."""
    from session_migrate.lineage import (
        MAX_METADATA_BYTES,
        DerivedInputIdentityV1,
        QualifiedIdentity,
        ReturnLinkV1,
        TransformationV1,
        _decode,
    )

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    def typed(kind, value):
        return _decode(
            kind,
            json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode(),
        )

    def text_field(value, maximum, *, nullable=False):
        return (nullable and value is None) or (
            type(value) is str
            and 0 < len(value.encode("utf-8")) <= maximum
            and not any(ord(c) < 32 or ord(c) == 127 for c in value)
        )

    def counts(value):
        return (
            type(value) is dict
            and len(value) <= 128
            and all(
                text_field(key, 256) and type(count) is int and 0 <= count <= 2**31 - 1
                for key, count in value.items()
            )
        )

    try:
        if type(payload) is not bytes or not 0 < len(payload) <= MAX_METADATA_BYTES:
            raise ValueError
        document = json.loads(
            payload,
            object_pairs_hook=pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
        )
        if (
            type(document) is not dict
            or set(document)
            != {
                "schema_version",
                "created_at",
                "migration_version",
                "authority_source",
                "conversion_input",
                "transformation",
                "return_link",
                "target",
                "dropped_events",
                "warnings",
            }
            or type(document["schema_version"]) is not int
            or document["schema_version"] != 3
        ):
            raise ValueError
        source, target = document["authority_source"], document["target"]
        if (
            type(source) is not dict
            or set(source)
            != {
                "format",
                "path",
                "sha256",
                "session_id",
                "cli_version",
                "records",
                "events",
                "identity",
            }
            or type(target) is not dict
            or set(target)
            != {
                "format",
                "path",
                "sha256",
                "session_id",
                "cli_version",
                "cwd",
                "timestamp",
                "records",
            }
        ):
            raise ValueError
        identity = typed(QualifiedIdentity, source["identity"])
        transformed = typed(TransformationV1, document["transformation"])
        input_identity = typed(DerivedInputIdentityV1, document["conversion_input"])
        link = (
            typed(ReturnLinkV1, document["return_link"])
            if document["return_link"] is not None
            else None
        )
        if (
            input_identity != transformed.input
            or source["format"] != identity.namespace.format
            or source["session_id"] != identity.namespace.native_id
            or (link is not None and link.parent_target_identity != identity)
        ):
            raise ValueError
        for values in (source, target):
            if (
                type(values["records"]) is not int
                or not 0 <= values["records"] <= 2**31 - 1
                or type(values["sha256"]) is not str
                or len(values["sha256"]) != 64
                or any(c not in "0123456789abcdef" for c in values["sha256"])
            ):
                raise ValueError
            for key in ("format", "path", "session_id"):
                if not text_field(values[key], 4096 if key == "path" else 128):
                    raise ValueError
        if (
            not counts(source["events"])
            or not counts(document["dropped_events"])
            or type(document["warnings"]) is not list
            or len(document["warnings"]) > 128
            or not all(
                type(warning) is dict
                and set(warning) == {"code", "message"}
                and text_field(warning["code"], 128)
                and text_field(warning["message"], 4096)
                for warning in document["warnings"]
            )
            or not text_field(document["migration_version"], 64)
            or not text_field(source["cli_version"], 64, nullable=True)
            or not text_field(target["cli_version"], 64)
            or not text_field(target["cwd"], 4096)
            or not (
                Path(source["path"]).is_absolute()
                or (
                    source["format"] == "opencode"
                    and source["path"] == f"opencode:{source['session_id']}"
                )
            )
            or not Path(target["cwd"]).is_absolute()
            or target["format"] not in {"claude", "codex", "opencode"}
            or valid_rfc3339(document["created_at"]) is None
            or valid_rfc3339(target["timestamp"]) is None
        ):
            raise ValueError
        return document
    except (SessionMigrateError, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise SessionMigrateError("Derived manifest is invalid or unsupported.") from None


def load_session(
    path: Path, source_format: AgentFormat | None = None, *, reviewed_portability: bool = False
) -> Session:
    if type(reviewed_portability) is not bool:
        raise SessionMigrateError("Reviewed portability must be boolean")
    if reviewed_portability:
        from session_migrate.jsonl import DEFAULT_MAX_TOTAL_BYTES
        from session_migrate.native_snapshots import SourceCaptureContext, capture_source

        selected = source_format or detect_path_format(path)
        if selected is not AgentFormat.CLAUDE:
            raise SessionMigrateError("Reviewed portability requires Claude 2.1.309 source")
        return capture_source(
            SourceCaptureContext(selected, path), byte_limit=DEFAULT_MAX_TOTAL_BYTES
        ).parse(reviewed_portability=True)
    source_format = source_format or detect_path_format(path)
    if source_format == AgentFormat.ANTIGRAVITY:
        # The adapter makes a transactionally consistent SQLite backup that
        # includes live WAL state; a plain file stat/hash check would not.
        return antigravity.parse_session(path)
    if source_format == AgentFormat.CURSOR:
        # Cursor is also a live SQLite store. Its adapter takes a consistent
        # backup including committed WAL state before projecting the graph.
        return cursor.project_session(cursor.parse(path), source_format=AgentFormat.CURSOR)
    if source_format == AgentFormat.VIBE:
        # Vibe sessions span meta.json and messages.jsonl; the adapter snapshots
        # and hashes both files as one source transaction.
        return vibe.parse_session(path)
    if source_format == AgentFormat.KIMI:
        # Kimi sessions span state.json and the main-agent wire journal.
        return kimi.parse_session(path)
    if source_format == AgentFormat.GROK:
        return grok.parse_session(path)
    if source_format == AgentFormat.OPENHANDS:
        return openhands.parse_session(path)
    if source_format == AgentFormat.HERMES:
        return hermes.parse_session(path)
    if source_format == AgentFormat.MASTRACODE:
        return mastracode.parse_session(path)
    if source_format == AgentFormat.DEVIN:
        return devin.parse_session(path)
    before = file_snapshot(path)
    if source_format == AgentFormat.CLAUDE:
        session = claude.parse(path)
    elif source_format == AgentFormat.CODEX:
        session = codex.parse(path)
    elif source_format == AgentFormat.PI:
        session = pi.parse_session(path)
    elif source_format == AgentFormat.OMP:
        session = omp.parse_session(path)
    elif source_format == AgentFormat.OPENCODE:
        session = opencode.parse_session(path)
    elif source_format == AgentFormat.KILO:
        session = kilo.parse_session(path)
    elif source_format == AgentFormat.COPILOT:
        session = copilot.parse_session(path)
    elif source_format == AgentFormat.MUSE:
        session = muse.parse_session(path)
    elif source_format == AgentFormat.QWEN:
        session = qwen.parse_session(path)
    else:
        raise FormatDetectionError(f"unsupported source format: {source_format}")
    ensure_file_unchanged(path, before)
    return session


def load_opencode_session(
    session_id: str,
    *,
    source_cli: Path | None = None,
    environ: Mapping[str, str] | None = None,
    max_source_bytes: int | None = None,
    on_capture: Callable[[NativeSnapshot], None] | None = None,
    on_native_observation: Callable[[Any], None] | None = None,
) -> Session:
    """Export and parse one native OpenCode session through its official CLI."""

    if not session_id.startswith("ses_"):
        raise SessionMigrateError("source OpenCode session ID is invalid")
    values = dict(os.environ if environ is None else environ)
    values.setdefault("OPENCODE_DISABLE_AUTOUPDATE", "true")
    values.setdefault("OPENCODE_DISABLE_PRUNE", "true")
    cli = _resolve_opencode_cli(source_cli, values)
    observed_version = _opencode_version(cli, values)
    if not opencode.supported_version(observed_version):
        raise SessionMigrateError(
            "OpenCode source CLI version mismatch: expected "
            f"{opencode.PINNED_OPENCODE_VERSION} or supported 2.0.x/2.1.x/2.2.x/2.5.x, "
            f"observed {observed_version}"
        )
    temporary_root = values.get("TMPDIR")
    with tempfile.TemporaryDirectory(
        prefix="session-migrate-opencode-source-", dir=temporary_root
    ) as directory_name:
        directory = Path(directory_name)
        os.chmod(directory, 0o700)
        export_path = directory / "export.json"
        _invoke_opencode_export(cli, session_id, export_path, values)
        if max_source_bytes is not None:
            if (
                isinstance(max_source_bytes, bool)
                or not isinstance(max_source_bytes, int)
                or max_source_bytes < 1
            ):
                raise SessionMigrateError("Source byte budget must be a positive integer.")
            if export_path.stat().st_size > max_source_bytes:
                raise SourceReadLimitError("Export exceeds the interactive source read budget.")
        if on_capture is None:
            session = load_session(export_path, AgentFormat.OPENCODE)
        else:
            from session_migrate.jsonl import DEFAULT_MAX_TOTAL_BYTES
            from session_migrate.native_snapshots import (
                NativeSnapshot,
                SourceCaptureContext,
                capture_source,
            )

            limit = max_source_bytes or DEFAULT_MAX_TOTAL_BYTES
            data = capture_source(
                SourceCaptureContext(AgentFormat.OPENCODE, export_path), byte_limit=limit
            ).raw_bytes
            snapshot = NativeSnapshot.from_bytes(
                data,
                context=SourceCaptureContext(AgentFormat.OPENCODE, Path(f"opencode:{session_id}")),
                byte_limit=limit,
            )
            session = snapshot.parse()
            on_capture(snapshot)
    if session.session_id != session_id:
        raise SessionMigrateError("OpenCode export metadata does not match the requested session")
    session = replace(
        session, source_path=Path(f"opencode:{session_id}"), cli_version=observed_version
    )
    _publish_export_proof(session, session.source_path, cli, values, on_native_observation)
    return session


def load_kilo_session(
    session_id: str,
    *,
    source_cli: Path | None = None,
    environ: Mapping[str, str] | None = None,
    max_source_bytes: int | None = None,
    on_native_observation: Callable[[Any], None] | None = None,
) -> Session:
    """Export and parse one native Kilo session through its official CLI."""

    if not session_id.startswith("ses_"):
        raise SessionMigrateError("source Kilo session ID is invalid")
    values = dict(os.environ if environ is None else environ)
    values.setdefault("OPENCODE_DISABLE_AUTOUPDATE", "true")
    values.setdefault("OPENCODE_DISABLE_PRUNE", "true")
    cli = _resolve_kilo_cli(source_cli, values)
    observed_version = _kilo_version(cli, values)
    if observed_version != kilo.PINNED_KILO_VERSION:
        raise SessionMigrateError(
            "Kilo source CLI version mismatch: expected "
            f"{kilo.PINNED_KILO_VERSION}, observed {observed_version}"
        )
    temporary_root = values.get("TMPDIR")
    with tempfile.TemporaryDirectory(
        prefix="session-migrate-kilo-source-", dir=temporary_root
    ) as directory_name:
        directory = Path(directory_name)
        os.chmod(directory, 0o700)
        export_path = directory / "export.json"
        _invoke_kilo_export(cli, session_id, export_path, values)
        if max_source_bytes is not None:
            if (
                isinstance(max_source_bytes, bool)
                or not isinstance(max_source_bytes, int)
                or max_source_bytes < 1
            ):
                raise SessionMigrateError("Source byte budget must be a positive integer.")
            if export_path.stat().st_size > max_source_bytes:
                raise SourceReadLimitError("Export exceeds the interactive source read budget.")
        session = load_session(export_path, AgentFormat.KILO)
    if session.session_id != session_id:
        raise SessionMigrateError("Kilo export metadata does not match the requested session")
    session = replace(session, source_path=Path(f"kilo:{session_id}"), cli_version=observed_version)
    _publish_export_proof(session, session.source_path, cli, values, on_native_observation)
    return session


def load_hermes_session(
    session_id: str,
    *,
    source_home: Path,
    on_native_observation: Callable[[Any], None] | None = None,
) -> Session:
    """Load one ID-addressed session from Hermes's shared state database."""

    native_id = hermes.normalized_session_id(session_id)
    database = hermes.state_database_path(source_home, environ={})
    session = hermes.parse_session(database, native_id)
    session = replace(session, source_path=Path(f"hermes:{native_id}"))
    _publish_export_proof(session, database, None, {}, on_native_observation)
    return session


def load_mastracode_session(
    session_id: str,
    *,
    source_home: Path,
    on_native_observation: Callable[[Any], None] | None = None,
) -> Session:
    """Load one UUID-addressed thread from MastraCode's shared LibSQL store."""

    native_id = mastracode.normalized_session_id(session_id)
    database = _mastracode_database_for_home(source_home)
    session = mastracode.parse_session(database, native_id)
    session = replace(session, source_path=Path(f"mastracode:{native_id}"))
    _publish_export_proof(session, database, None, {}, on_native_observation)
    return session


def load_devin_session(
    session_id: str,
    *,
    source_home: Path,
    on_native_observation: Callable[[Any], None] | None = None,
) -> Session:
    """Load one slug/UUID-addressed session from Devin's shared database."""

    native_id = devin.normalized_session_id(session_id)
    session = devin.parse_session(devin.database_path(source_home), native_id)
    session = replace(session, source_path=Path(f"devin:{native_id}"))
    _publish_export_proof(
        session, devin.database_path(source_home), None, {}, on_native_observation
    )
    return session


def _reviewed_emission_source(session: Session) -> Session:
    """Quote closed historical tool references for the writer without changing source authority."""
    from session_migrate.projection_policies import reviewed_tool_reference_text

    events = []
    for event in session.events:
        blocks = event.payload.get("content_blocks")
        if event.kind is not EventKind.TOOL_RESULT or type(blocks) is not list:
            events.append(event)
            continue
        normalized = []
        changed = False
        for block in blocks:
            if type(block) is dict and block.get("type") == "tool_reference":
                if set(block) != {"type", "tool_name"}:
                    raise SessionMigrateError("Reviewed tool reference shape is unsupported")
                normalized.append(
                    {"type": "text", "text": reviewed_tool_reference_text(block["tool_name"])}
                )
                changed = True
            else:
                normalized.append(block)
        events.append(
            replace(
                event,
                text="\n".join(
                    block["text"]
                    for block in normalized
                    if type(block) is dict
                    and block.get("type") == "text"
                    and type(block.get("text")) is str
                ),
                payload={**event.payload, "content_blocks": normalized},
            )
            if changed
            else event
        )
    return replace(session, events=tuple(events))


def convert_session(
    session: Session, options: ConversionOptions, *, environ: Mapping[str, str] | None = None
) -> ConversionArtifact:
    target_format = TargetFormat(options.target_format.value)
    reviewed = session.reviewed_report is not None
    if not reviewed and any(
        event.payload.get("reviewed_context_policy") for event in session.events
    ):
        raise SessionMigrateError("Reviewed context requires its parsed source report")
    if options.reviewed_portability != reviewed:
        raise SessionMigrateError("Reviewed portability source and options must agree")
    if reviewed and (
        session.source_format is not AgentFormat.CLAUDE
        or session.cli_version != "2.1.309"
        or target_format is not TargetFormat.OPENCODE
        or options.target_cli_version != "2.2.5"
    ):
        raise SessionMigrateError("Reviewed portability requires Claude 2.1.309 to OpenCode 2.2.5")
    from session_migrate.formats.claude_compaction import is_native_context_policy

    if (
        target_format is not TargetFormat.OPENCODE or options.target_cli_version != "2.2.5"
    ) and any(
        is_native_context_policy(event.payload.get("native_context_policy"))
        for event in session.events
    ):
        raise SessionMigrateError(
            "Native Claude compaction context requires the exact OpenCode 2.2.5 target"
        )
    if options.cwd is None and any(
        event.kind is EventKind.OPAQUE
        and event.payload.get("reason") == "duplicate_envelope_cwd_conflict"
        for event in session.events
    ):
        raise SessionMigrateError(
            "Claude duplicate envelopes disagree on cwd; specify an explicit destination --cwd"
        )
    title_plan = None
    if options.target_title is not None:
        title_plan = plan_target_title(
            target_format,
            requested=options.target_title,
            cli_version=options.target_cli_version or _pinned_target_version(target_format),
            policy=options.title_policy,
            source_title=session.title,
        )
    same_format_rewrite = session.source_format.value == target_format.value
    portable_id = _validated_uuid(options.session_id) if options.session_id else str(uuid.uuid4())
    target_cwd = (options.cwd or session.cwd or Path.cwd()).resolve()
    timestamp = valid_rfc3339(session.started_at) or _utc_now()
    if target_format in {TargetFormat.OPENCODE, TargetFormat.KILO}:
        target_id = opencode.session_id_from_uuid(portable_id)
    elif target_format == TargetFormat.KIMI:
        target_id = kimi.native_session_id(portable_id)
    elif target_format == TargetFormat.HERMES:
        target_id = hermes.native_session_id(portable_id, timestamp)
    else:
        target_id = portable_id
    warnings: list[dict[str, Any]] = []
    if reviewed:
        warnings.append(
            {
                "code": "reviewed_runtime_not_preserved",
                "message": (
                    "Conversation portability reviewed; source runtime and native wire order "
                    "are not restored."
                ),
            }
        )
    if same_format_rewrite:
        warnings.append(
            {
                "code": "same_format_portable_rewrite",
                "message": (
                    "same-format migration creates a new portable native session; "
                    "source-only runtime metadata may be omitted and is counted below"
                ),
            }
        )
    if session.started_at and not valid_rfc3339(session.started_at):
        warnings.append(
            {
                "code": "invalid_session_timestamp",
                "message": "source session timestamp was invalid; used the current time",
            }
        )
    if session.cwd is None and options.cwd is None:
        warnings.append(
            {
                "code": "synthesized_cwd",
                "message": "source had no working directory; used the current directory",
            }
        )
    if not target_cwd.is_dir():
        warnings.append(
            {
                "code": "cwd_not_directory",
                "message": "target working directory does not exist on this machine",
            }
        )

    provider = options.model_provider or (
        "openai"
        if target_format == TargetFormat.CODEX
        else "meta"
        if target_format == TargetFormat.MUSE
        else session.model_provider
        or ("anthropic" if session.source_format == AgentFormat.CLAUDE else "openai")
    )
    if target_format == TargetFormat.CLAUDE:
        target_version = options.target_cli_version or claude.PINNED_CLAUDE_VERSION
        native_bytes, dropped = claude.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            model=options.model,
            timestamp=timestamp,
        )
    elif target_format == TargetFormat.CODEX:
        target_version = options.target_cli_version or codex.PINNED_CODEX_VERSION
        native_bytes, dropped = codex.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            model_provider=provider,
            timestamp=timestamp,
        )
    elif target_format == TargetFormat.PI:
        target_version = options.target_cli_version or pi.PINNED_PI_VERSION
        native_bytes, dropped = pi.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            provider=provider,
            model=options.model,
            timestamp=timestamp,
        )
    elif target_format == TargetFormat.OMP:
        target_version = options.target_cli_version or omp.PINNED_OMP_VERSION
        native_bytes, dropped = omp.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            provider=provider,
            model=options.model,
            timestamp=timestamp,
            name=session.title,
        )
    elif target_format == TargetFormat.COPILOT:
        target_version = options.target_cli_version or copilot.PINNED_COPILOT_VERSION
        native_bytes, dropped = copilot.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            model=options.model,
            timestamp=timestamp,
        )
    elif target_format == TargetFormat.ANTIGRAVITY:
        target_version = options.target_cli_version or antigravity.PINNED_ANTIGRAVITY_VERSION
        native_bytes, dropped = antigravity.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            model=options.model,
            timestamp=timestamp,
        )
    elif target_format == TargetFormat.CURSOR:
        target_version = options.target_cli_version or cursor.PINNED_CURSOR_VERSION
        native_bytes, dropped = cursor.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            timestamp=timestamp,
            title=session.title,
        )
    elif target_format == TargetFormat.VIBE:
        target_version = options.target_cli_version or vibe.PINNED_VIBE_VERSION
        native_bytes, dropped = vibe.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            model=options.model,
            timestamp=timestamp,
            title=session.title,
        )
    elif target_format == TargetFormat.MUSE:
        target_version = options.target_cli_version or muse.PINNED_MUSE_VERSION
        native_bytes, dropped = muse.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            model=options.model,
            provider=provider,
            timestamp=timestamp,
        )
    elif target_format == TargetFormat.QWEN:
        target_version = options.target_cli_version or qwen.PINNED_QWEN_VERSION
        native_bytes, dropped = qwen.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            model=options.model,
            timestamp=timestamp,
            title=session.title,
        )
    elif target_format == TargetFormat.KIMI:
        target_version = options.target_cli_version or kimi.PINNED_KIMI_VERSION
        native_bytes, dropped = kimi.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            model=options.model,
            timestamp=timestamp,
            title=session.title,
        )
    elif target_format == TargetFormat.GROK:
        target_version = options.target_cli_version or grok.PINNED_GROK_VERSION
        native_bytes, dropped = grok.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            model=options.model,
            timestamp=timestamp,
            title=session.title,
        )
    elif target_format == TargetFormat.OPENHANDS:
        target_version = options.target_cli_version or openhands.PINNED_OPENHANDS_VERSION
        native_bytes, dropped = openhands.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            model=options.model,
            timestamp=timestamp,
            title=session.title,
        )
    elif target_format == TargetFormat.HERMES:
        target_version = options.target_cli_version or hermes.PINNED_HERMES_VERSION
        native_bytes, dropped = hermes.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            model=options.model,
            timestamp=timestamp,
            title=session.title,
        )
    elif target_format == TargetFormat.MASTRACODE:
        target_version = options.target_cli_version or mastracode.PINNED_MASTRACODE_VERSION
        native_bytes, dropped = mastracode.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            model=options.model,
            timestamp=timestamp,
            title=session.title,
            environ=environ,
        )
    elif target_format == TargetFormat.DEVIN:
        target_version = options.target_cli_version or devin.PINNED_DEVIN_VERSION
        native_bytes, dropped = devin.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            model=options.model,
            timestamp=timestamp,
            title=session.title,
        )
    elif target_format == TargetFormat.KILO:
        target_version = options.target_cli_version or kilo.PINNED_KILO_VERSION
        native_bytes, dropped = kilo.serialize(
            session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            provider_id=provider,
            model_id=options.model,
            timestamp=timestamp,
            title=session.title,
        )
    else:
        target_version = options.target_cli_version or opencode.PINNED_OPENCODE_VERSION
        native_bytes, dropped = opencode.serialize(
            _reviewed_emission_source(session) if reviewed else session,
            session_id=target_id,
            cwd=target_cwd,
            cli_version=target_version,
            provider_id=provider,
            model_id=options.model,
            timestamp=timestamp,
            parent_session_id=options.target_parent_id,
            **(
                {"title": title_plan.native_effective}
                if title_plan is not None and title_plan.policy == TitlePolicy.NATIVE
                else {}
            ),
        )
    pinned_target = _pinned_target_version(target_format)
    observed_target = target_version
    version_message = "target metadata version differs but the writer schema remains pinned"
    if target_format == TargetFormat.OPENCODE and opencode.is_v2(target_version):
        pinned_target = opencode_v2.validated_version(target_version)
        observed_target = opencode_v2.version(target_version)
        series = ".".join(observed_target.split(".")[:2])
        version_message = (
            f"selected OpenCode {series} transfer schema; exact target release differs "
            "from the validated native integration release"
        )
    target_validated = (
        (
            target_format == TargetFormat.CLAUDE
            and target_version in claude.VALIDATED_CLAUDE_VERSIONS
        )
        or (
            target_format == TargetFormat.CODEX
            and target_version in codex.VALIDATED_TARGET_VERSIONS
        )
        or observed_target == pinned_target
        or (
            target_format == TargetFormat.OPENCODE
            and observed_target in opencode_v2.VALIDATED_VERSIONS
        )
    )
    if not target_validated:
        warnings.append(
            {
                "code": "unvalidated_target_version",
                "observed": target_version,
                "validated": pinned_target,
                "message": version_message,
            }
        )
    if not native_bytes:
        raise SessionMigrateError("conversion produced no resumable conversation history")
    _validate_native_bytes(native_bytes, target_format, target_id)
    for kind, count in dropped.items():
        message = "target conversion omitted or transformed this source detail"
        if kind == "compaction:replacement_history_expanded":
            message = (
                "Codex encrypted compaction state cannot be decoded by Claude; "
                "the visible pre-compaction transcript was retained instead"
            )
        elif kind == "message:ui_only_projection":
            message = (
                "a Codex UI-only message had no exact canonical response-item match; "
                "it was retained as visible conversation history"
            )
        elif kind in {
            "tool_call:duplicate_id",
            "tool_result:duplicate_id",
            "tool_result:orphan_id",
        }:
            message = (
                "source tool linkage is inconsistent; the record was retained, "
                "but the target CLI may diagnose or normalize it"
            )
        elif kind == "tool_result:image_provider_dependent":
            message = (
                "the exact image remains in Copilot's native content-addressed asset "
                "store, but replay into model context depends on the selected provider "
                "and wire protocol"
            )
        warnings.append(
            {
                "code": "dropped_event_kind",
                "event_kind": kind,
                "count": count,
                "message": message,
            }
        )
    if session.cli_version:
        pinned_source = {
            AgentFormat.CLAUDE: claude.PINNED_CLAUDE_VERSION,
            AgentFormat.CODEX: codex.PINNED_CODEX_VERSION,
            AgentFormat.PI: pi.PINNED_PI_VERSION,
            AgentFormat.OMP: omp.PINNED_OMP_VERSION,
            AgentFormat.OPENCODE: opencode.PINNED_OPENCODE_VERSION,
            AgentFormat.COPILOT: copilot.PINNED_COPILOT_VERSION,
            AgentFormat.ANTIGRAVITY: antigravity.PINNED_ANTIGRAVITY_VERSION,
            AgentFormat.CURSOR: cursor.PINNED_CURSOR_VERSION,
            AgentFormat.VIBE: vibe.PINNED_VIBE_VERSION,
            AgentFormat.MUSE: muse.PINNED_MUSE_VERSION,
            AgentFormat.QWEN: qwen.PINNED_QWEN_VERSION,
            AgentFormat.KIMI: kimi.PINNED_KIMI_VERSION,
            AgentFormat.GROK: grok.PINNED_GROK_VERSION,
            AgentFormat.KILO: kilo.PINNED_KILO_VERSION,
            AgentFormat.OPENHANDS: openhands.PINNED_OPENHANDS_VERSION,
            AgentFormat.HERMES: hermes.PINNED_HERMES_VERSION,
            AgentFormat.MASTRACODE: mastracode.PINNED_MASTRACODE_VERSION,
            AgentFormat.DEVIN: devin.PINNED_DEVIN_VERSION,
        }[session.source_format]
        if session.source_format == AgentFormat.OPENCODE and opencode.is_v2(session.cli_version):
            pinned_source = opencode_v2.validated_version(session.cli_version)
        source_validated = (
            (
                session.source_format == AgentFormat.CLAUDE
                and session.cli_version in claude.VALIDATED_CLAUDE_VERSIONS
            )
            or (
                session.source_format == AgentFormat.CODEX
                and session.cli_version
                in codex.VALIDATED_LEGACY_VERSIONS | codex.VALIDATED_PAGINATED_VERSIONS
            )
            or session.cli_version == pinned_source
            or (
                session.source_format == AgentFormat.OPENCODE
                and opencode_v2.version(session.cli_version) in opencode_v2.VALIDATED_VERSIONS
            )
        )
        if not source_validated:
            warnings.append(
                {
                    "code": "unvalidated_source_version",
                    "observed": session.cli_version,
                    "validated": pinned_source,
                    "message": "source version differs from the pinned integration target",
                }
            )
    if title_plan is not None and title_plan.policy == TitlePolicy.LOCAL_ALIAS:
        title_plan = replace(
            title_plan,
            source_title_disposition=(
                "omitted"
                if dropped.get("session:title")
                else "preserved"
                if target_format == TargetFormat.CLAUDE
                else "unknown"
            ),
            native_effective=session.title if target_format == TargetFormat.CLAUDE else None,
        )
    return ConversionArtifact(
        source=session,
        target_format=target_format,
        session_id=target_id,
        cwd=target_cwd,
        target_cli_version=target_version,
        timestamp=timestamp,
        native_bytes=native_bytes,
        native_record_count=_native_record_count(native_bytes, target_format),
        dropped=dropped,
        warnings=tuple(warnings),
        title_plan=title_plan,
    )


def target_import_paths(
    artifact: ConversionArtifact,
    target_home: Path,
    *,
    user_home: Path | None = None,
    temp_root: Path | None = None,
) -> tuple[Path, Path]:
    target_home = target_home.expanduser().resolve()
    if artifact.target_format == TargetFormat.CLAUDE:
        native_path = (
            target_home
            / "projects"
            / claude.project_directory_name(artifact.cwd)
            / f"{artifact.session_id}.jsonl"
        )
    elif artifact.target_format == TargetFormat.CODEX:
        native_path = target_home / codex.rollout_relative_path(
            artifact.session_id, artifact.timestamp
        )
    elif artifact.target_format == TargetFormat.PI:
        native_path = target_home / pi.session_relative_path(
            artifact.cwd, artifact.session_id, artifact.timestamp
        )
    elif artifact.target_format == TargetFormat.OMP:
        native_path = target_home / omp.session_relative_path(
            artifact.cwd,
            artifact.session_id,
            artifact.timestamp,
            home=user_home,
            temp_root=temp_root,
        )
    elif artifact.target_format == TargetFormat.COPILOT:
        native_path = target_home / copilot.session_relative_path(artifact.session_id)
    elif artifact.target_format == TargetFormat.ANTIGRAVITY:
        native_path = target_home / antigravity.session_relative_path(artifact.session_id)
    elif artifact.target_format == TargetFormat.CURSOR:
        native_path = target_home / cursor.session_relative_path(artifact.session_id, artifact.cwd)
    elif artifact.target_format == TargetFormat.VIBE:
        native_path = target_home / vibe.session_relative_path(
            artifact.session_id, artifact.timestamp
        )
    elif artifact.target_format == TargetFormat.MUSE:
        native_path = target_home / muse.session_relative_path(
            artifact.session_id, artifact.timestamp
        )
    elif artifact.target_format == TargetFormat.QWEN:
        native_path = target_home / qwen.session_relative_path(artifact.cwd, artifact.session_id)
    elif artifact.target_format == TargetFormat.KIMI:
        native_path = target_home / kimi.session_relative_path(artifact.cwd, artifact.session_id)
    elif artifact.target_format == TargetFormat.GROK:
        native_path = target_home / grok.session_relative_path(artifact.cwd, artifact.session_id)
    elif artifact.target_format == TargetFormat.OPENHANDS:
        native_path = target_home / openhands.session_relative_path(artifact.session_id)
    else:
        raise SessionMigrateError(
            f"{artifact.target_format.value} does not use filesystem target import paths"
        )
    manifest_path = target_home / "session-migrate" / "manifests" / (f"{artifact.session_id}.json")
    return native_path, manifest_path


def environment_home(environ: Mapping[str, str]) -> Path:
    """Resolve HOME from a selected environment, never from process globals."""

    configured = environ.get("HOME")
    if not configured or str(configured).startswith("~"):
        raise SessionMigrateError("selected environment requires an explicit HOME")
    return Path(configured).absolute()


def expand_environment_path(path: Path, environ: Mapping[str, str]) -> Path:
    """Expand ~/ against the selected HOME without consulting passwd/os.environ."""

    value = str(path)
    if value == "~":
        return environment_home(environ)
    if value.startswith("~/"):
        return environment_home(environ) / value[2:]
    if value.startswith("~"):
        raise SessionMigrateError("selected environment supports only ~/ home expansion")
    return path


def default_target_home(
    target_format: TargetFormat | AgentFormat, *, environ: Mapping[str, str] | None = None
) -> Path:
    values = dict(os.environ if environ is None else environ)
    if environ is None and not values.get("HOME"):
        values["HOME"] = str(Path.home())
    name = target_format.value
    configured_defaults = {
        "claude": ("CLAUDE_CONFIG_DIR", ".claude"),
        "codex": ("CODEX_HOME", ".codex"),
        "pi": ("PI_CODING_AGENT_DIR", ".pi/agent"),
        "omp": ("PI_CODING_AGENT_DIR", ".omp/agent"),
        "copilot": ("COPILOT_HOME", ".copilot"),
        "vibe": ("VIBE_HOME", ".vibe"),
        "qwen": ("QWEN_HOME", ".qwen"),
        "kimi": ("KIMI_CODE_HOME", ".kimi-code"),
        "grok": ("GROK_HOME", ".grok"),
        "openhands": ("OPENHANDS_CONVERSATIONS_DIR", ".openhands/conversations"),
        "hermes": ("HERMES_HOME", ".hermes"),
    }
    if name in configured_defaults:
        key, relative = configured_defaults[name]
        configured = values.get(key)
        return (
            expand_environment_path(Path(configured), values)
            if configured
            else environment_home(values) / relative
        )
    if name == "antigravity":
        return antigravity.app_data_home(environment_home(values))
    if name == "cursor":
        if explicit := values.get("CURSOR_CONFIG_DIR", "").strip():
            return expand_environment_path(Path(explicit), values)
        if xdg := values.get("XDG_CONFIG_HOME", "").strip():
            return expand_environment_path(Path(xdg), values) / "cursor"
        return environment_home(values) / ".cursor"
    if name == "muse":
        xdg = values.get("XDG_DATA_HOME")
        root = (
            expand_environment_path(Path(xdg), values)
            if xdg
            else environment_home(values) / ".local/share"
        )
        return root / "muse"
    if name == "mastracode":
        if configured := values.get("MASTRA_DB_PATH"):
            database = expand_environment_path(Path(configured), values)
            if database.name != "mastra.db":
                raise SessionMigrateError(
                    "MASTRA_DB_PATH requires the canonical mastra.db filename for migration"
                )
            return database.parent
        if configured := values.get("MASTRA_APP_DATA_DIR"):
            return expand_environment_path(Path(configured), values)
        system = os.sys.platform
        if system == "darwin":
            root = environment_home(values) / "Library/Application Support"
        elif system.startswith("win"):
            appdata = values.get("APPDATA")
            root = (
                expand_environment_path(Path(appdata), values)
                if appdata
                else environment_home(values) / "AppData/Roaming"
            )
        else:
            xdg = values.get("XDG_DATA_HOME")
            root = (
                expand_environment_path(Path(xdg), values)
                if xdg
                else environment_home(values) / ".local/share"
            )
        return root / "mastracode"
    if name == "devin":
        normalized = {
            key: str(expand_environment_path(Path(value), values))
            if key in {"APPDATA", "XDG_DATA_HOME"}
            else value
            for key, value in values.items()
        }
        home = environment_home(values) if values.get("HOME") else None
        if home is None and not (
            values.get("APPDATA") if os.sys.platform == "win32" else values.get("XDG_DATA_HOME")
        ):
            home = environment_home(values)
        return devin.data_root(home, environ=normalized)
    raise SessionMigrateError(f"{name} does not expose a filesystem target home")


def _mastracode_database_for_home(home: Path) -> Path:
    """Resolve CLI ``--home`` as a MastraCode data directory or explicit DB."""

    expanded = _absolute_no_follow(home)
    return expanded if expanded.name == "mastra.db" else expanded / "mastra.db"


def default_migration_state_home(
    *, environ: Mapping[str, str] | None = None, home: Path | None = None
) -> Path:
    """Return the private migrator state directory without creating it."""

    values = os.environ if environ is None else environ
    configured = values.get("XDG_STATE_HOME")
    user_home = home or (Path.home() if environ is None else None)
    base = (
        expand_environment_path(Path(configured), values)
        if configured
        else (user_home or environment_home(values)) / ".local/state"
    )
    return _absolute_no_follow(base / "session-migrate")


def opencode_manifest_path(artifact: ConversionArtifact, *, state_home: Path | None = None) -> Path:
    if artifact.target_format != TargetFormat.OPENCODE:
        raise SessionMigrateError("OpenCode manifest paths require an OpenCode artifact")
    base = _absolute_no_follow(state_home) if state_home else default_migration_state_home()
    return base / "manifests" / "opencode" / f"{artifact.session_id}.json"


def kilo_manifest_path(artifact: ConversionArtifact, *, state_home: Path | None = None) -> Path:
    if artifact.target_format != TargetFormat.KILO:
        raise SessionMigrateError("Kilo manifest paths require a Kilo artifact")
    base = _absolute_no_follow(state_home) if state_home else default_migration_state_home()
    return base / "manifests" / "kilo" / f"{artifact.session_id}.json"


def shared_database_manifest_path(
    artifact: ConversionArtifact,
    *,
    target_home: Path,
) -> Path:
    """Return a private manifest path for an ID inside a shared native DB."""

    if artifact.target_format not in {
        TargetFormat.HERMES,
        TargetFormat.MASTRACODE,
        TargetFormat.DEVIN,
    }:
        raise SessionMigrateError("shared database manifest requires a database-backed target")
    root = _absolute_no_follow(target_home)
    if artifact.target_format == TargetFormat.MASTRACODE and root.name == "mastra.db":
        root = root.parent
    return (
        root
        / "session-migrate"
        / "manifests"
        / (f"{artifact.target_format.value}-{artifact.session_id}.json")
    )


def write_artifact(artifact: ConversionArtifact, *, output_path: Path, manifest_path: Path) -> None:
    output_path = _absolute_no_follow(output_path)
    manifest_path = _absolute_no_follow(manifest_path)
    ensure_target_paths_available(output_path, manifest_path)
    manifest_bytes = (
        json.dumps(artifact.manifest(output_path=output_path), indent=2, sort_keys=True) + "\n"
    ).encode()
    output_identity: tuple[int, int] | None = None
    manifest_identity: tuple[int, int] | None = None
    output_guard: int | None = None
    manifest_guard: int | None = None
    try:
        output_identity = write_private_atomic(output_path, artifact.native_bytes)
        output_guard = _open_identity_guard(output_path, output_identity)
        manifest_identity = write_private_atomic(manifest_path, manifest_bytes)
        manifest_guard = _open_identity_guard(manifest_path, manifest_identity)
        if not _path_matches_identity(output_path, output_identity) or not _path_matches_identity(
            manifest_path, manifest_identity
        ):
            raise JsonlError("conversion artifact changed during installation")
    except BaseException:
        if output_identity is not None:
            _unlink_if_identity_matches(output_path, output_identity)
        if manifest_identity is not None:
            _unlink_if_identity_matches(manifest_path, manifest_identity)
        raise
    finally:
        if output_guard is not None:
            os.close(output_guard)
        if manifest_guard is not None:
            os.close(manifest_guard)


def install_copilot_artifact(
    artifact: ConversionArtifact,
    *,
    target_home: Path,
    dry_run: bool = False,
) -> tuple[Path, Path]:
    """Install Copilot's canonical event log and workspace sidecar privately."""

    if artifact.target_format != TargetFormat.COPILOT:
        raise SessionMigrateError("Copilot installation requires a Copilot artifact")
    copilot.validate_native_bytes(artifact.native_bytes, artifact.session_id)
    events_path, manifest_path = target_import_paths(artifact, target_home)
    session_directory = events_path.parent
    workspace_path = session_directory / "workspace.yaml"
    ensure_target_paths_available(session_directory, manifest_path)
    if dry_run:
        return events_path, manifest_path

    manifest_bytes = (
        json.dumps(artifact.manifest(output_path=events_path), indent=2, sort_keys=True) + "\n"
    ).encode()
    workspace_data = copilot.workspace_bytes(
        session_id=artifact.session_id,
        cwd=artifact.cwd,
        timestamp=artifact.timestamp,
        title=artifact.effective_target_title,
    )
    created_directory = False
    identities: list[tuple[Path, tuple[int, int]]] = []
    guards: list[int] = []
    try:
        _mkdir_private_tree(session_directory.parent)
        try:
            session_directory.mkdir(mode=0o700)
            created_directory = True
        except FileExistsError as exc:
            raise JsonlError(
                f"refusing to overwrite existing Copilot session: {session_directory}"
            ) from exc
        for path, data in (
            (events_path, artifact.native_bytes),
            (workspace_path, workspace_data),
            (manifest_path, manifest_bytes),
        ):
            identity = write_private_atomic(path, data)
            identities.append((path, identity))
            guards.append(_open_identity_guard(path, identity))
        if not all(_path_matches_identity(path, identity) for path, identity in identities):
            raise JsonlError("Copilot artifact changed during installation")
    except BaseException:
        for path, identity in reversed(identities):
            _unlink_if_identity_matches(path, identity)
        if created_directory:
            with suppress(OSError):
                session_directory.rmdir()
        raise
    finally:
        for descriptor in guards:
            os.close(descriptor)
    return events_path, manifest_path


def install_antigravity_artifact(
    artifact: ConversionArtifact,
    *,
    target_home: Path,
    target_cli: Path | None = None,
    dry_run: bool = False,
    environ: Mapping[str, str] | None = None,
) -> tuple[Path, Path]:
    """Install a pinned Antigravity DB and finalize a content-free manifest."""

    if artifact.target_format != TargetFormat.ANTIGRAVITY:
        raise SessionMigrateError("Antigravity installation requires an Antigravity artifact")
    if artifact.target_cli_version != antigravity.PINNED_ANTIGRAVITY_VERSION:
        raise SessionMigrateError(
            "automatic Antigravity import requires target metadata version "
            f"{antigravity.PINNED_ANTIGRAVITY_VERSION}; convert-only artifacts may opt "
            "into unvalidated metadata versions"
        )
    native_path, manifest_path = target_import_paths(artifact, target_home)
    ensure_target_paths_available(manifest_path)
    if dry_run:
        installed = antigravity.install_database(
            artifact.native_bytes,
            session_id=artifact.session_id,
            cwd=artifact.cwd,
            timestamp=artifact.timestamp,
            title=artifact.effective_target_title,
            target_home=target_home,
            target_cli=target_cli,
            dry_run=True,
            environ=environ,
        )
        if installed.conversation_path != native_path:
            raise SessionMigrateError("Antigravity installer resolved an unexpected target path")
        return native_path, manifest_path

    manifest_bytes = (
        json.dumps(artifact.manifest(output_path=native_path), indent=2, sort_keys=True) + "\n"
    ).encode()
    reservation_identity: tuple[int, int] | None = None
    reservation_guard: int | None = None
    install_succeeded = False
    try:
        reservation_identity = write_private_atomic(manifest_path, b"")
        reservation_guard = _open_identity_guard(manifest_path, reservation_identity, writable=True)
        installed = antigravity.install_database(
            artifact.native_bytes,
            session_id=artifact.session_id,
            cwd=artifact.cwd,
            timestamp=artifact.timestamp,
            title=artifact.effective_target_title,
            target_home=target_home,
            target_cli=target_cli,
            environ=environ,
        )
        install_succeeded = True
        if installed.conversation_path != native_path:
            raise SessionMigrateError("Antigravity installer resolved an unexpected target path")
        _write_reserved_file(
            reservation_guard,
            manifest_path,
            reservation_identity,
            manifest_bytes,
        )
    except BaseException as exc:
        if reservation_identity is not None:
            _unlink_if_identity_matches(manifest_path, reservation_identity)
        if install_succeeded:
            raise NativeImportPartialError(
                "Antigravity import succeeded but migrator manifest finalization failed; "
                f"the native session may already exist as {artifact.session_id}",
                target_format=artifact.target_format,
                session_id=artifact.session_id,
            ) from exc
        raise
    finally:
        if reservation_guard is not None:
            os.close(reservation_guard)
    return native_path, manifest_path


def install_cursor_artifact(
    artifact: ConversionArtifact,
    *,
    target_home: Path,
    target_cli: Path | None = None,
    dry_run: bool = False,
    environ: Mapping[str, str] | None = None,
) -> tuple[Path, Path]:
    """Install a pinned experimental Cursor DB and finalize its manifest."""

    if artifact.target_format != TargetFormat.CURSOR:
        raise SessionMigrateError("Cursor installation requires a Cursor artifact")
    if artifact.target_cli_version != cursor.PINNED_CURSOR_VERSION:
        raise SessionMigrateError(
            "automatic Cursor import requires target metadata version "
            f"{cursor.PINNED_CURSOR_VERSION}; convert-only artifacts may opt into "
            "unvalidated metadata versions"
        )
    native_path, manifest_path = target_import_paths(artifact, target_home)
    ensure_target_paths_available(manifest_path)
    if dry_run:
        installed = cursor.install_database(
            artifact.native_bytes,
            session_id=artifact.session_id,
            cwd=artifact.cwd,
            target_home=target_home,
            target_cli=target_cli,
            dry_run=True,
            environ=environ,
        )
        if installed.conversation_path != native_path:
            raise SessionMigrateError("Cursor installer resolved an unexpected target path")
        return native_path, manifest_path

    manifest_bytes = (
        json.dumps(artifact.manifest(output_path=native_path), indent=2, sort_keys=True) + "\n"
    ).encode()
    reservation_identity: tuple[int, int] | None = None
    reservation_guard: int | None = None
    install_succeeded = False
    try:
        reservation_identity = write_private_atomic(manifest_path, b"")
        reservation_guard = _open_identity_guard(manifest_path, reservation_identity, writable=True)
        installed = cursor.install_database(
            artifact.native_bytes,
            session_id=artifact.session_id,
            cwd=artifact.cwd,
            target_home=target_home,
            target_cli=target_cli,
            environ=environ,
        )
        install_succeeded = True
        if installed.conversation_path != native_path:
            raise SessionMigrateError("Cursor installer resolved an unexpected target path")
        _write_reserved_file(
            reservation_guard,
            manifest_path,
            reservation_identity,
            manifest_bytes,
        )
    except BaseException as exc:
        if reservation_identity is not None:
            _unlink_if_identity_matches(manifest_path, reservation_identity)
        if install_succeeded:
            raise NativeImportPartialError(
                "Cursor import succeeded but migrator manifest finalization failed; "
                f"the native session may already exist as {artifact.session_id}",
                target_format=artifact.target_format,
                session_id=artifact.session_id,
            ) from exc
        raise
    finally:
        if reservation_guard is not None:
            os.close(reservation_guard)
    return native_path, manifest_path


def install_vibe_artifact(
    artifact: ConversionArtifact,
    *,
    target_home: Path,
    dry_run: bool = False,
) -> tuple[Path, Path]:
    """Install Vibe's native meta.json + messages.jsonl session directory."""

    if artifact.target_format != TargetFormat.VIBE:
        raise SessionMigrateError("Vibe installation requires a Vibe artifact")
    meta_bytes, messages_bytes = vibe.native_files(artifact.native_bytes, artifact.session_id)
    messages_path, manifest_path = target_import_paths(artifact, target_home)
    session_directory = messages_path.parent
    meta_path = session_directory / vibe.META_FILENAME
    short_id_collisions = tuple(
        (target_home.expanduser().resolve() / "logs/session").glob(
            f"session_*_{artifact.session_id[:8]}"
        )
    )
    ensure_target_paths_available(session_directory, manifest_path, *short_id_collisions)
    if dry_run:
        return messages_path, manifest_path

    manifest_bytes = (
        json.dumps(artifact.manifest(output_path=messages_path), indent=2, sort_keys=True) + "\n"
    ).encode()
    created_directory = False
    identities: list[tuple[Path, tuple[int, int]]] = []
    guards: list[int] = []
    try:
        _mkdir_private_tree(session_directory.parent)
        try:
            session_directory.mkdir(mode=0o700)
            created_directory = True
        except FileExistsError as exc:
            raise JsonlError(
                f"refusing to overwrite existing Vibe session: {session_directory}"
            ) from exc
        for path, data in (
            (meta_path, meta_bytes),
            (messages_path, messages_bytes),
            (manifest_path, manifest_bytes),
        ):
            identity = write_private_atomic(path, data)
            identities.append((path, identity))
            guards.append(_open_identity_guard(path, identity))
        if not all(_path_matches_identity(path, identity) for path, identity in identities):
            raise JsonlError("Vibe artifact changed during installation")
    except BaseException:
        for path, identity in reversed(identities):
            _unlink_if_identity_matches(path, identity)
        if created_directory:
            with suppress(OSError):
                session_directory.rmdir()
        raise
    finally:
        for descriptor in guards:
            os.close(descriptor)
    return messages_path, manifest_path


def install_kimi_artifact(
    artifact: ConversionArtifact,
    *,
    target_home: Path,
    dry_run: bool = False,
) -> tuple[Path, Path]:
    """Install Kimi's state document and main-agent wire journal."""

    if artifact.target_format != TargetFormat.KIMI:
        raise SessionMigrateError("Kimi installation requires a Kimi artifact")
    wire_path, manifest_path = target_import_paths(artifact, target_home)
    session_directory = wire_path.parent.parent.parent
    state_path = session_directory / kimi.STATE_FILENAME
    ensure_target_paths_available(session_directory, manifest_path)
    if dry_run:
        return wire_path, manifest_path

    state_bytes, wire_bytes = kimi.native_files(
        artifact.native_bytes, artifact.session_id, session_directory
    )
    manifest_bytes = (
        json.dumps(artifact.manifest(output_path=wire_path), indent=2, sort_keys=True) + "\n"
    ).encode()
    created_directory = False
    identities: list[tuple[Path, tuple[int, int]]] = []
    guards: list[int] = []
    try:
        _mkdir_private_tree(session_directory.parent)
        try:
            session_directory.mkdir(mode=0o700)
            created_directory = True
        except FileExistsError as exc:
            raise JsonlError(
                f"refusing to overwrite existing Kimi session: {session_directory}"
            ) from exc
        _mkdir_private_tree(wire_path.parent)
        for path, data in (
            (state_path, state_bytes),
            (wire_path, wire_bytes),
            (manifest_path, manifest_bytes),
        ):
            identity = write_private_atomic(path, data)
            identities.append((path, identity))
            guards.append(_open_identity_guard(path, identity))
        if not all(_path_matches_identity(path, identity) for path, identity in identities):
            raise JsonlError("Kimi artifact changed during installation")
    except BaseException:
        for path, identity in reversed(identities):
            _unlink_if_identity_matches(path, identity)
        if created_directory:
            with suppress(OSError):
                wire_path.parent.rmdir()
            with suppress(OSError):
                wire_path.parent.parent.rmdir()
            with suppress(OSError):
                session_directory.rmdir()
        raise
    finally:
        for descriptor in guards:
            os.close(descriptor)
    return wire_path, manifest_path


def install_grok_artifact(
    artifact: ConversionArtifact,
    *,
    target_home: Path,
    dry_run: bool = False,
) -> tuple[Path, Path]:
    """Install Grok's summary and ACP update log as one private session directory."""

    if artifact.target_format != TargetFormat.GROK:
        raise SessionMigrateError("Grok installation requires a Grok artifact")
    summary_bytes, updates_bytes = grok.native_files(artifact.native_bytes, artifact.session_id)
    session_directory, manifest_path = target_import_paths(artifact, target_home)
    summary_path = session_directory / "summary.json"
    updates_path = session_directory / "updates.jsonl"
    ensure_target_paths_available(session_directory, manifest_path)
    if dry_run:
        return session_directory, manifest_path

    manifest_bytes = (
        json.dumps(artifact.manifest(output_path=session_directory), indent=2, sort_keys=True)
        + "\n"
    ).encode()
    created_directory = False
    identities: list[tuple[Path, tuple[int, int]]] = []
    guards: list[int] = []
    try:
        _mkdir_private_tree(session_directory.parent)
        try:
            session_directory.mkdir(mode=0o700)
            created_directory = True
        except FileExistsError as exc:
            raise JsonlError(
                f"refusing to overwrite existing Grok session: {session_directory}"
            ) from exc
        for path, data in (
            (summary_path, summary_bytes),
            (updates_path, updates_bytes),
            (manifest_path, manifest_bytes),
        ):
            identity = write_private_atomic(path, data)
            identities.append((path, identity))
            guards.append(_open_identity_guard(path, identity))
        if not all(_path_matches_identity(path, identity) for path, identity in identities):
            raise JsonlError("Grok artifact changed during installation")
    except BaseException:
        for path, identity in reversed(identities):
            _unlink_if_identity_matches(path, identity)
        if created_directory:
            with suppress(OSError):
                session_directory.rmdir()
        raise
    finally:
        for descriptor in guards:
            os.close(descriptor)
    return session_directory, manifest_path


def install_openhands_artifact(
    artifact: ConversionArtifact,
    *,
    target_home: Path,
    dry_run: bool = False,
) -> tuple[Path, Path]:
    """Install events only; pinned SDK 1.21.0 rebuilds complete runtime state on resume."""

    if artifact.target_format != TargetFormat.OPENHANDS:
        raise SessionMigrateError("OpenHands installation requires an OpenHands artifact")
    event_files = openhands.native_files(artifact.native_bytes, artifact.session_id)
    events_path, manifest_path = target_import_paths(artifact, target_home)
    conversation_directory = events_path.parent
    ensure_target_paths_available(conversation_directory, manifest_path)
    if dry_run:
        return events_path, manifest_path

    manifest_bytes = (
        json.dumps(artifact.manifest(output_path=events_path), indent=2, sort_keys=True) + "\n"
    ).encode()
    created_conversation = False
    identities: list[tuple[Path, tuple[int, int]]] = []
    guards: list[int] = []
    try:
        _mkdir_private_tree(conversation_directory.parent)
        try:
            conversation_directory.mkdir(mode=0o700)
            created_conversation = True
        except FileExistsError as exc:
            raise JsonlError(
                f"refusing to overwrite existing OpenHands session: {conversation_directory}"
            ) from exc
        events_path.mkdir(mode=0o700)
        for name, data in event_files:
            path = events_path / name
            identity = write_private_atomic(path, data)
            identities.append((path, identity))
            guards.append(_open_identity_guard(path, identity))
        manifest_identity = write_private_atomic(manifest_path, manifest_bytes)
        identities.append((manifest_path, manifest_identity))
        guards.append(_open_identity_guard(manifest_path, manifest_identity))
        if not all(_path_matches_identity(path, identity) for path, identity in identities):
            raise JsonlError("OpenHands artifact changed during installation")
    except BaseException:
        for path, identity in reversed(identities):
            _unlink_if_identity_matches(path, identity)
        if created_conversation:
            with suppress(OSError):
                events_path.rmdir()
            with suppress(OSError):
                conversation_directory.rmdir()
        raise
    finally:
        for descriptor in guards:
            os.close(descriptor)
    return events_path, manifest_path


def install_hermes_artifact(
    artifact: ConversionArtifact,
    *,
    target_home: Path,
    target_cli: Path | None = None,
    dry_run: bool = False,
    environ: Mapping[str, str] | None = None,
) -> tuple[Path, Path]:
    """Install one Hermes bundle into the shared native state database."""

    if artifact.target_format != TargetFormat.HERMES:
        raise SessionMigrateError("Hermes installation requires a Hermes artifact")

    def install(simulate: bool) -> Path:
        result = hermes.install_bundle(
            artifact.native_bytes,
            session_id=artifact.session_id,
            target_home=target_home,
            target_cli=target_cli,
            dry_run=simulate,
            environ=environ,
        )
        return result.path

    return _install_shared_database_artifact(
        artifact,
        target_home=target_home,
        installer=install,
        dry_run=dry_run,
    )


def install_mastracode_artifact(
    artifact: ConversionArtifact,
    *,
    target_home: Path,
    dry_run: bool = False,
) -> tuple[Path, Path]:
    """Install one MastraCode thread into the shared native LibSQL store."""

    if artifact.target_format != TargetFormat.MASTRACODE:
        raise SessionMigrateError("MastraCode installation requires a MastraCode artifact")
    database = _mastracode_database_for_home(target_home)

    def install(simulate: bool) -> Path:
        return mastracode.install_native_bytes(
            artifact.native_bytes,
            database,
            session_id=artifact.session_id,
            dry_run=simulate,
        )

    return _install_shared_database_artifact(
        artifact,
        target_home=target_home,
        installer=install,
        dry_run=dry_run,
    )


def install_devin_artifact(
    artifact: ConversionArtifact,
    *,
    target_home: Path,
    dry_run: bool = False,
) -> tuple[Path, Path]:
    """Install one Devin main-chain bundle into the shared native store."""

    if artifact.target_format != TargetFormat.DEVIN:
        raise SessionMigrateError("Devin installation requires a Devin artifact")

    def install(simulate: bool) -> Path:
        return devin.install_database(
            artifact.native_bytes,
            target_home,
            artifact.session_id,
            dry_run=simulate,
        )

    return _install_shared_database_artifact(
        artifact,
        target_home=target_home,
        installer=install,
        dry_run=dry_run,
    )


def _install_shared_database_artifact(
    artifact: ConversionArtifact,
    *,
    target_home: Path,
    installer: Callable[[bool], Path],
    dry_run: bool,
) -> tuple[Path, Path]:
    """Reserve the manifest around one transactional shared-DB import."""

    _validate_native_bytes(artifact.native_bytes, artifact.target_format, artifact.session_id)
    manifest_path = shared_database_manifest_path(artifact, target_home=target_home)
    ensure_target_paths_available(manifest_path)
    if dry_run:
        return installer(True), manifest_path

    target_location = f"{artifact.target_format.value}:{artifact.session_id}"
    manifest_bytes = (
        json.dumps(artifact.manifest(output_path=target_location), indent=2, sort_keys=True) + "\n"
    ).encode()
    reservation_identity: tuple[int, int] | None = None
    reservation_guard: int | None = None
    import_succeeded = False
    database = Path()
    try:
        reservation_identity = write_private_atomic(manifest_path, b"")
        reservation_guard = _open_identity_guard(manifest_path, reservation_identity, writable=True)
        database = installer(False)
        import_succeeded = True
        _write_reserved_file(
            reservation_guard,
            manifest_path,
            reservation_identity,
            manifest_bytes,
        )
    except BaseException as exc:
        if reservation_identity is not None:
            _unlink_if_identity_matches(manifest_path, reservation_identity)
        if import_succeeded:
            raise NativeImportPartialError(
                "native database import succeeded but manifest finalization failed; "
                f"the session may already exist as {artifact.session_id}",
                target_format=artifact.target_format,
                session_id=artifact.session_id,
            ) from exc
        raise
    finally:
        if reservation_guard is not None:
            os.close(reservation_guard)
    return database, manifest_path


def install_opencode_artifact(
    artifact: ConversionArtifact,
    *,
    manifest_path: Path,
    target_cli: Path | None = None,
    dry_run: bool = False,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Preflight and import through OpenCode's public CLI without touching SQLite."""

    if artifact.target_format != TargetFormat.OPENCODE:
        raise SessionMigrateError("official OpenCode import requires an OpenCode artifact")
    opencode.validate_native_bytes(artifact.native_bytes, artifact.session_id)
    values = dict(os.environ if environ is None else environ)
    prepared_marker = values.pop("SESSION_MIGRATE_OPENCODE_BINDING", None)
    prepared_binding = (
        openchamber.parse_backend_binding(prepared_marker) if prepared_marker is not None else None
    )
    values.setdefault("OPENCODE_DISABLE_AUTOUPDATE", "true")
    values.setdefault("OPENCODE_DISABLE_PRUNE", "true")
    if not opencode.supported_version(artifact.target_cli_version):
        raise SessionMigrateError(
            "automatic OpenCode import requires target metadata version 1.17.20 "
            "or supported 2.0.x/2.1.x/2.2.x/2.5.x"
        )
    cli = _resolve_opencode_cli(target_cli, values)
    observed_version = _opencode_version(cli, values)
    server = values.get("SESSION_MIGRATE_OPENCODE_SERVER")
    backend_binding = None
    if prepared_binding is not None and not server:
        raise SessionMigrateError("OpenCode prepared backend binding requires a server")
    if server:
        server = openchamber.validated_server(server)
        backend_binding = openchamber.assert_backend_matches(server, values, observed_version)
        if prepared_binding is not None and prepared_binding != backend_binding:
            raise SessionMigrateError("OpenCode server identity changed since preparation")
    if not opencode.supported_version(observed_version):
        raise SessionMigrateError(
            f"OpenCode CLI version mismatch: unsupported observed version {observed_version}"
        )
    artifact_series = (
        ".".join(opencode_v2.version(artifact.target_cli_version).split(".")[:2])
        if opencode.is_v2(artifact.target_cli_version)
        else "legacy"
    )
    observed_series = (
        ".".join(opencode_v2.version(observed_version).split(".")[:2])
        if opencode.is_v2(observed_version)
        else "legacy"
    )
    if artifact_series != observed_series:
        raise SessionMigrateError(
            "OpenCode CLI version mismatch: artifact and CLI transfer schemas differ"
        )
    collision = (
        openchamber.session_exists(server, artifact.session_id, values)
        if server
        else _opencode_session_exists(cli, artifact.session_id, values, version=observed_version)
    )
    if collision:
        raise SessionMigrateError(
            "OpenCode session ID already exists; refusing to overwrite native session: "
            f"{artifact.session_id}"
        )

    manifest_path = _absolute_no_follow(manifest_path)
    ensure_target_paths_available(manifest_path)
    if dry_run:
        return cli

    target_location = f"opencode:{artifact.session_id}"
    manifest_bytes = (
        json.dumps(artifact.manifest(output_path=target_location), indent=2, sort_keys=True) + "\n"
    ).encode()
    reservation_identity: tuple[int, int] | None = None
    reservation_guard: int | None = None
    import_succeeded = False
    try:
        # Reserve the final manifest name before invoking an external importer.
        # A crash may leave a zero-byte reservation, which intentionally blocks
        # a blind retry instead of risking a second native import.
        reservation_identity = write_private_atomic(manifest_path, b"")
        reservation_guard = _open_identity_guard(manifest_path, reservation_identity, writable=True)
        if (
            server
            and openchamber.assert_backend_matches(server, values, observed_version)
            != backend_binding
        ):
            raise SessionMigrateError("OpenCode server identity changed before import")
        collision = (
            openchamber.session_exists(server, artifact.session_id, values)
            if server
            else _opencode_session_exists(
                cli, artifact.session_id, values, version=observed_version
            )
        )
        if collision:
            raise SessionMigrateError(
                "OpenCode session ID appeared during import preflight; refusing to continue: "
                f"{artifact.session_id}"
            )

        parent = opencode.parse_import_bytes(artifact.native_bytes).parent_session
        if parent is not None:
            with tempfile.TemporaryDirectory(
                prefix="session-migrate-parent-", dir=values.get("TMPDIR")
            ) as parent_directory:
                parent_export = Path(parent_directory) / "parent.json"
                _invoke_opencode_export(cli, parent, parent_export, values)
                parsed_parent = opencode.parse_import(parent_export)
                if parsed_parent.session_id != parent or parsed_parent.cwd != artifact.cwd:
                    raise SessionMigrateError("OpenCode tree parent belongs to another project")

        temporary_root = values.get("TMPDIR")
        with tempfile.TemporaryDirectory(
            prefix="session-migrate-opencode-", dir=temporary_root
        ) as directory_name:
            directory = Path(directory_name)
            os.chmod(directory, 0o700)
            bundle_path = directory / "import.json"
            write_private_atomic(bundle_path, artifact.native_bytes)
            if opencode.is_v2(observed_version):
                _invoke_opencode_import(cli, bundle_path, values, cwd=artifact.cwd)
            else:
                _invoke_opencode_import(cli, bundle_path, values)
            # From this point onward, any local cleanup/finalization failure
            # must warn that the native session may already exist.
            import_succeeded = True

        if opencode.is_v2(observed_version):
            with tempfile.TemporaryDirectory(
                prefix="session-migrate-verify-", dir=temporary_root
            ) as name:
                _invoke_opencode_export(
                    cli, artifact.session_id, Path(name) / "verify.json", values
                )
                exported = opencode.parse_import(Path(name) / "verify.json")
                if exported.session_id != artifact.session_id:
                    raise SessionMigrateError("OpenCode imported a different session ID")
                planned_parent = opencode.parse_import_bytes(artifact.native_bytes).parent_session
                if exported.parent_session != planned_parent or exported.cwd != artifact.cwd:
                    raise SessionMigrateError("OpenCode imported a different parent or project")
            if server:
                if (
                    openchamber.assert_backend_matches(server, values, observed_version)
                    != backend_binding
                ):
                    raise SessionMigrateError("OpenCode server identity changed after import")
                openchamber.verify_session_discovery(
                    server, artifact.session_id, artifact.cwd, values
                )
        elif artifact.session_id not in _opencode_session_ids(cli, values):
            raise SessionMigrateError(
                "OpenCode import returned success but the session was not discoverable afterward"
            )
        _write_reserved_file(
            reservation_guard,
            manifest_path,
            reservation_identity,
            manifest_bytes,
        )
    except BaseException as exc:
        if reservation_identity is not None:
            _unlink_if_identity_matches(manifest_path, reservation_identity)
        if import_succeeded:
            raise NativeImportPartialError(
                "OpenCode import succeeded but migrator manifest finalization failed; "
                f"the native session may already exist as {artifact.session_id}",
                target_format=artifact.target_format,
                session_id=artifact.session_id,
            ) from exc
        raise
    finally:
        if reservation_guard is not None:
            os.close(reservation_guard)
    return cli


def install_kilo_artifact(
    artifact: ConversionArtifact,
    *,
    manifest_path: Path,
    target_cli: Path | None = None,
    dry_run: bool = False,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Preflight and import through Kilo's public CLI without touching SQLite."""

    if artifact.target_format != TargetFormat.KILO:
        raise SessionMigrateError("official Kilo import requires a Kilo artifact")
    kilo.validate_native_bytes(artifact.native_bytes, artifact.session_id)
    values = dict(os.environ if environ is None else environ)
    values.setdefault("OPENCODE_DISABLE_AUTOUPDATE", "true")
    values.setdefault("OPENCODE_DISABLE_PRUNE", "true")
    if artifact.target_cli_version != kilo.PINNED_KILO_VERSION:
        raise SessionMigrateError(
            "automatic Kilo import requires target metadata version "
            f"{kilo.PINNED_KILO_VERSION}; convert-only artifacts may opt into "
            "unvalidated metadata versions"
        )
    cli = _resolve_kilo_cli(target_cli, values)
    observed_version = _kilo_version(cli, values)
    if observed_version != kilo.PINNED_KILO_VERSION:
        raise SessionMigrateError(
            "Kilo CLI version mismatch: expected "
            f"{kilo.PINNED_KILO_VERSION}, observed {observed_version}"
        )
    if _kilo_session_exists(cli, artifact.session_id, values):
        raise SessionMigrateError(
            "Kilo session ID already exists; refusing to overwrite native session: "
            f"{artifact.session_id}"
        )

    manifest_path = _absolute_no_follow(manifest_path)
    ensure_target_paths_available(manifest_path)
    if dry_run:
        return cli

    target_location = f"kilo:{artifact.session_id}"
    manifest_bytes = (
        json.dumps(artifact.manifest(output_path=target_location), indent=2, sort_keys=True) + "\n"
    ).encode()
    reservation_identity: tuple[int, int] | None = None
    reservation_guard: int | None = None
    import_succeeded = False
    try:
        reservation_identity = write_private_atomic(manifest_path, b"")
        reservation_guard = _open_identity_guard(manifest_path, reservation_identity, writable=True)
        if _kilo_session_exists(cli, artifact.session_id, values):
            raise SessionMigrateError(
                "Kilo session ID appeared during import preflight; refusing to continue: "
                f"{artifact.session_id}"
            )

        temporary_root = values.get("TMPDIR")
        with tempfile.TemporaryDirectory(
            prefix="session-migrate-kilo-", dir=temporary_root
        ) as directory_name:
            directory = Path(directory_name)
            os.chmod(directory, 0o700)
            bundle_path = directory / "import.json"
            write_private_atomic(bundle_path, artifact.native_bytes)
            _invoke_kilo_import(cli, bundle_path, artifact.cwd, values)
            import_succeeded = True

        if not _kilo_session_exists(cli, artifact.session_id, values):
            raise SessionMigrateError(
                "Kilo import returned success but the session was not discoverable afterward"
            )
        _write_reserved_file(
            reservation_guard,
            manifest_path,
            reservation_identity,
            manifest_bytes,
        )
    except BaseException as exc:
        if reservation_identity is not None:
            _unlink_if_identity_matches(manifest_path, reservation_identity)
        if import_succeeded:
            raise NativeImportPartialError(
                "Kilo import succeeded but migrator manifest finalization failed; "
                f"the native session may already exist as {artifact.session_id}",
                target_format=artifact.target_format,
                session_id=artifact.session_id,
            ) from exc
        raise
    finally:
        if reservation_guard is not None:
            os.close(reservation_guard)
    return cli


def ensure_target_paths_available(*paths: Path) -> None:
    """Fail if a planned conversion would collide, including during dry-run."""

    collisions = [
        _absolute_no_follow(path) for path in paths if os.path.lexists(_absolute_no_follow(path))
    ]
    if collisions:
        joined = ", ".join(str(path) for path in collisions)
        raise JsonlError(f"refusing to overwrite existing target(s): {joined}")


def content_free_result(
    artifact: ConversionArtifact,
    *,
    output_path: Path | str,
    manifest_path: Path,
    dry_run: bool,
) -> dict[str, Any]:
    result = {
        "dry_run": dry_run,
        "source_format": artifact.source.source_format.value,
        "target_format": artifact.target_format.value,
        "session_id": artifact.session_id,
        "cwd": str(artifact.cwd),
        "output": (str(output_path.resolve()) if isinstance(output_path, Path) else output_path),
        "manifest": str(manifest_path.resolve()),
        "records": artifact.native_record_count,
        "sha256": artifact.target_sha256,
        "dropped_events": artifact.dropped,
        "warnings": list(artifact.warnings),
    }
    if artifact.source.reviewed_report is not None:
        result["mode"] = "reviewed_portability"
        result["reviewed_report"] = deepcopy(artifact.source.reviewed_report)
        result["reviewed_archive"] = deepcopy(artifact.reviewed_archive)
    return result


def _validated_uuid(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError as exc:
        raise SessionMigrateError(f"session ID is not a valid UUID: {value}") from exc


def _validate_native_bytes(data: bytes, target_format: TargetFormat, session_id: str) -> None:
    if target_format == TargetFormat.HERMES:
        hermes.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.MASTRACODE:
        mastracode.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.DEVIN:
        devin.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.GROK:
        grok.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.KILO:
        kilo.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.OPENHANDS:
        openhands.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.MUSE:
        muse.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.QWEN:
        qwen.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.KIMI:
        kimi.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.ANTIGRAVITY:
        antigravity.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.CURSOR:
        cursor.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.VIBE:
        vibe.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.PI:
        pi.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.OMP:
        omp.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.OPENCODE:
        opencode.validate_native_bytes(data, session_id)
        return
    if target_format == TargetFormat.COPILOT:
        copilot.validate_native_bytes(data, session_id)
        return
    try:
        records = [json.loads(line) for line in data.splitlines() if line.strip()]
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SessionMigrateError("generated target is not valid JSONL") from exc
    if not records or not all(isinstance(record, dict) for record in records):
        raise SessionMigrateError("generated target has no valid JSON object records")
    first = records[0]
    if target_format == TargetFormat.CODEX:
        payload = first.get("payload")
        if (
            first.get("type") != "session_meta"
            or not isinstance(payload, dict)
            or payload.get("id") != session_id
        ):
            raise SessionMigrateError("generated Codex rollout has invalid canonical metadata")
        if not any(record.get("type") in {"response_item", "compacted"} for record in records[1:]):
            raise SessionMigrateError(
                "generated Codex rollout has no resumable conversation history"
            )
    else:
        conversation = [record for record in records if record.get("type") in {"user", "assistant"}]
        if not conversation or any(
            record.get("sessionId") != session_id for record in conversation
        ):
            raise SessionMigrateError("generated Claude transcript has invalid session linkage")


def _pinned_target_version(target_format: TargetFormat) -> str:
    return {
        TargetFormat.CLAUDE: claude.PINNED_CLAUDE_VERSION,
        TargetFormat.CODEX: codex.PINNED_CODEX_VERSION,
        TargetFormat.PI: pi.PINNED_PI_VERSION,
        TargetFormat.OMP: omp.PINNED_OMP_VERSION,
        TargetFormat.OPENCODE: opencode.PINNED_OPENCODE_VERSION,
        TargetFormat.COPILOT: copilot.PINNED_COPILOT_VERSION,
        TargetFormat.ANTIGRAVITY: antigravity.PINNED_ANTIGRAVITY_VERSION,
        TargetFormat.CURSOR: cursor.PINNED_CURSOR_VERSION,
        TargetFormat.VIBE: vibe.PINNED_VIBE_VERSION,
        TargetFormat.MUSE: muse.PINNED_MUSE_VERSION,
        TargetFormat.QWEN: qwen.PINNED_QWEN_VERSION,
        TargetFormat.KIMI: kimi.PINNED_KIMI_VERSION,
        TargetFormat.GROK: grok.PINNED_GROK_VERSION,
        TargetFormat.KILO: kilo.PINNED_KILO_VERSION,
        TargetFormat.OPENHANDS: openhands.PINNED_OPENHANDS_VERSION,
        TargetFormat.HERMES: hermes.PINNED_HERMES_VERSION,
        TargetFormat.MASTRACODE: mastracode.PINNED_MASTRACODE_VERSION,
        TargetFormat.DEVIN: devin.PINNED_DEVIN_VERSION,
    }[target_format]


def _native_record_count(data: bytes, target_format: TargetFormat) -> int:
    if target_format == TargetFormat.HERMES:
        return hermes.native_record_count(data)
    if target_format == TargetFormat.MASTRACODE:
        return mastracode.native_record_count(data)
    if target_format == TargetFormat.DEVIN:
        return devin.native_record_count(data)
    if target_format == TargetFormat.GROK:
        return grok.native_record_count(data)
    if target_format == TargetFormat.KILO:
        return kilo.native_record_count(data)
    if target_format == TargetFormat.OPENHANDS:
        return openhands.native_record_count(data)
    if target_format == TargetFormat.OMP:
        return omp.native_record_count(data)
    if target_format == TargetFormat.KIMI:
        return kimi.native_record_count(data)
    if target_format == TargetFormat.ANTIGRAVITY:
        return antigravity.native_record_count(data)
    if target_format == TargetFormat.CURSOR:
        return cursor.native_record_count(data)
    if target_format == TargetFormat.VIBE:
        return vibe.native_record_count(data)
    if target_format != TargetFormat.OPENCODE:
        return data.count(b"\n")
    value = json.loads(data)
    messages = value.get("messages", []) if isinstance(value, dict) else []
    if opencode_v2.is_bundle(value):
        return opencode_v2.record_count(value)
    return (
        1
        + len(messages)
        + sum(
            len(message.get("parts", []))
            for message in messages
            if isinstance(message, dict) and isinstance(message.get("parts"), list)
        )
    )


def _mkdir_private_tree(path: Path) -> None:
    """Create only missing parent directories with private permissions."""

    missing: list[Path] = []
    cursor = path
    while not os.path.lexists(cursor):
        missing.append(cursor)
        if cursor.parent == cursor:
            break
        cursor = cursor.parent
    for directory in reversed(missing):
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            if not directory.is_dir():
                raise


def _resolve_opencode_cli(target_cli: Path | None, environ: Mapping[str, str]) -> Path:
    candidates: list[Path] = []
    if target_cli is not None:
        candidates.append(_absolute_no_follow(target_cli))
    elif environ.get("OPENCODE_BIN"):
        candidates.append(_absolute_no_follow(Path(environ["OPENCODE_BIN"])))
    else:
        discovered = shutil.which("opencode", path=environ.get("PATH", os.defpath))
        if discovered:
            candidates.append(_absolute_no_follow(Path(discovered)))
        if environ.get("HOME"):
            candidates.append(
                _absolute_no_follow(environment_home(environ) / ".opencode/bin/opencode")
            )
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    raise SessionMigrateError(
        "OpenCode CLI was not found; pass --target-cli, set OPENCODE_BIN, add opencode "
        "to PATH, or install it at ~/.opencode/bin/opencode"
    )


def _opencode_version(cli: Path, environ: Mapping[str, str]) -> str:
    completed = _run_opencode([str(cli), "--version"], environ)
    version = completed.stdout.strip()
    if not version or "\n" in version:
        raise SessionMigrateError("OpenCode CLI returned an invalid version string")
    if version.startswith("opencode v"):
        version = version.removeprefix("opencode v")
    return version


def detect_opencode_version(
    target_cli: Path | None = None, *, environ: Mapping[str, str] | None = None
) -> str:
    values = dict(os.environ if environ is None else environ)
    values.setdefault("OPENCODE_DISABLE_AUTOUPDATE", "true")
    values.setdefault("OPENCODE_DISABLE_PRUNE", "true")
    observed = _opencode_version(_resolve_opencode_cli(target_cli, values), values)
    if not opencode.supported_version(observed):
        raise SessionMigrateError(f"unsupported OpenCode CLI version: {observed}")
    server = values.get("SESSION_MIGRATE_OPENCODE_SERVER")
    if server:
        openchamber.assert_backend_matches(server, values, observed)
    return observed


def _opencode_session_ids(cli: Path, environ: Mapping[str, str]) -> set[str]:
    server = environ.get("SESSION_MIGRATE_OPENCODE_SERVER")
    if server:
        return openchamber.list_session_ids(server, environ)
    flags = (
        ["--standalone", "--max-count", "1000000"]
        if opencode.is_v2(_opencode_version(cli, environ))
        else ["--pure"]
    )
    completed = _run_opencode([str(cli), "session", "list", "--format", "json", *flags], environ)
    if len(completed.stdout.encode()) > 64 * 1024 * 1024:
        raise SessionMigrateError("OpenCode session list exceeded the safety limit")
    # Pinned OpenCode 1.17.20 emits an empty stream, rather than ``[]``, when
    # its freshly initialized store has no sessions.
    if not completed.stdout.strip():
        return set()
    try:
        value = json.loads(completed.stdout, parse_constant=_reject_json_constant)
    except (json.JSONDecodeError, ValueError) as exc:
        raise SessionMigrateError("OpenCode session list did not return valid JSON") from exc
    if not isinstance(value, list):
        raise SessionMigrateError("OpenCode session list returned an unexpected JSON shape")
    result: set[str] = set()
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise SessionMigrateError("OpenCode session list contains invalid metadata")
        result.add(item["id"])
    return result


def _opencode_session_exists(
    cli: Path, session_id: str, environ: Mapping[str, str], *, version: str | None = None
) -> bool:
    """Use exact public export in 2.2.5/2.5.1: their root lists omit children.

    Only the stock, version-pinned diagnostic proves absence. Transport errors,
    invalid exports and unexpected diagnostics fail closed. No transcript reaches
    the exception or a pipe kept in memory.
    """
    server = environ.get("SESSION_MIGRATE_OPENCODE_SERVER")
    if server:
        return openchamber.session_exists(server, session_id, environ)
    if (version or _opencode_version(cli, environ)) not in opencode_v2.PARENT_AWARE_VERSIONS:
        return session_id in _opencode_session_ids(cli, environ)
    if (
        not isinstance(session_id, str)
        or not session_id.startswith("ses_")
        or not session_id[4:].isalnum()
    ):
        raise SessionMigrateError("OpenCode exact session identity is invalid")
    with tempfile.TemporaryDirectory(
        prefix="session-migrate-exists-", dir=environ.get("TMPDIR")
    ) as directory:
        path = Path(directory) / "export.json"
        try:
            with path.open("xb") as output:
                os.chmod(path, 0o600)
                result = subprocess.run(
                    [str(cli), "session", "export", session_id, "--standalone"],
                    env=_opencode_process_environment(environ),
                    stdout=output,
                    stderr=subprocess.PIPE,
                    timeout=OPENCODE_EXPORT_TIMEOUT_SECONDS,
                    check=False,
                )
        except (OSError, subprocess.TimeoutExpired):
            raise SessionMigrateError("OpenCode exact session probe failed") from None
        if (
            result.returncode == 1
            and path.stat().st_size == 0
            and result.stderr == (f"Session not found: {session_id}\n".encode())
        ):
            return False
        if result.returncode != 0 or not 0 < path.stat().st_size <= opencode.MAX_NATIVE_BYTES:
            raise SessionMigrateError("OpenCode exact session probe could not prove absence")
        if opencode.parse_import(path).session_id != session_id:
            raise SessionMigrateError("OpenCode exact session probe returned another identity")
        return True


def _invoke_opencode_import(
    cli: Path, bundle_path: Path, environ: Mapping[str, str], *, cwd: Path | None = None
) -> None:
    if opencode.is_v2(_opencode_version(cli, environ)):
        server = environ.get("SESSION_MIGRATE_OPENCODE_SERVER")
        transport = (
            ["--server", openchamber.validated_server(server)] if server else ["--standalone"]
        )
        result = _run_opencode(
            [
                str(cli),
                "session",
                "import",
                str(bundle_path),
                "--directory",
                str(cwd or Path.cwd()),
                *transport,
            ],
            environ,
        )
        if not result.stdout.startswith("Imported session: "):
            raise SessionMigrateError(
                "OpenCode native import refused the session; no overwrite attempted"
            )
    else:
        _run_opencode([str(cli), "import", str(bundle_path), "--pure"], environ)


def _invoke_opencode_export(
    cli: Path,
    session_id: str,
    bundle_path: Path,
    environ: Mapping[str, str],
) -> None:
    """Export to a regular file because the pinned CLI truncates large stdout pipes."""

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor: int | None = None
    server = environ.get("SESSION_MIGRATE_OPENCODE_SERVER")
    transport = ["--server", openchamber.validated_server(server)] if server else ["--standalone"]
    try:
        descriptor = os.open(bundle_path, flags, 0o600)
        completed = subprocess.run(
            (
                [str(cli), "session", "export", session_id, *transport]
                if opencode.is_v2(_opencode_version(cli, environ))
                else [str(cli), "export", session_id, "--pure"]
            ),
            env=_opencode_process_environment(environ),
            check=False,
            stdout=descriptor,
            stderr=subprocess.PIPE,
            timeout=OPENCODE_EXPORT_TIMEOUT_SECONDS,
        )
        os.fsync(descriptor)
    except (OSError, subprocess.TimeoutExpired) as exc:
        with suppress(OSError):
            bundle_path.unlink()
        raise SessionMigrateError("OpenCode CLI export failed") from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)
    if completed.returncode != 0:
        with suppress(OSError):
            bundle_path.unlink()
        raise SessionMigrateError(
            f"OpenCode CLI export failed with exit status {completed.returncode}"
        )
    try:
        exported_size = bundle_path.stat().st_size
    except OSError as exc:
        raise SessionMigrateError("OpenCode export artifact is unavailable") from exc
    if exported_size == 0 or exported_size > opencode.MAX_NATIVE_BYTES:
        with suppress(OSError):
            bundle_path.unlink()
        raise SessionMigrateError("OpenCode export artifact is empty or exceeds the safety limit")


def _opencode_process_environment(environ: Mapping[str, str]) -> dict[str, str]:
    values = dict(environ)
    if values.get("SESSION_MIGRATE_OPENCODE_SERVER"):
        # The HTTP probe and CLI must reach the same proven local listener.
        # Proxy variables must not redirect transcripts or authentication.
        for key in list(values):
            if key.lower() in {"http_proxy", "https_proxy", "all_proxy"}:
                values.pop(key)
        values["NO_PROXY"] = values["no_proxy"] = "127.0.0.1,localhost,::1"
        values.pop("SESSION_MIGRATE_OPENCODE_BINDING", None)
    return values


def _run_opencode(
    command: list[str],
    environ: Mapping[str, str],
    *,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        completed = subprocess.run(
            command,
            env=_opencode_process_environment(environ),
            check=False,
            capture_output=True,
            text=True,
            timeout=OPENCODE_COMMAND_TIMEOUT_SECONDS,
            **({"cwd": cwd} if cwd is not None else {}),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SessionMigrateError("OpenCode CLI invocation failed") from exc
    if completed.returncode != 0:
        raise SessionMigrateError(
            f"OpenCode CLI command failed with exit status {completed.returncode}"
        )
    return completed


def _resolve_kilo_cli(target_cli: Path | None, environ: Mapping[str, str]) -> Path:
    candidates: list[Path] = []
    if target_cli is not None:
        candidates.append(_absolute_no_follow(target_cli))
    elif environ.get("KILO_BIN"):
        candidates.append(_absolute_no_follow(Path(environ["KILO_BIN"])))
    else:
        discovered = shutil.which("kilo", path=environ.get("PATH", os.defpath))
        if discovered:
            candidates.append(_absolute_no_follow(Path(discovered)))
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    raise SessionMigrateError(
        "Kilo CLI was not found; pass --target-cli, set KILO_BIN, or add kilo to PATH"
    )


def _kilo_version(cli: Path, environ: Mapping[str, str]) -> str:
    completed = _run_kilo([str(cli), "--version"], environ)
    version = completed.stdout.strip()
    if not version or "\n" in version:
        raise SessionMigrateError("Kilo CLI returned an invalid version string")
    return version


def _kilo_session_exists(cli: Path, session_id: str, environ: Mapping[str, str]) -> bool:
    """Probe one Kilo session without trusting its broken 7.5.0 list command.

    The pinned CLI can import and export sessions correctly, but its JSON list
    command raises while formatting imported rows.  Export is the supported
    per-session API and gives an unambiguous not-found diagnostic.  Discarding
    stdout also avoids materializing transcript bodies during collision checks.
    """

    try:
        completed = subprocess.run(
            [str(cli), "export", session_id, "--pure"],
            env=dict(environ),
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=OPENCODE_COMMAND_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SessionMigrateError("Kilo CLI session probe failed") from exc
    if completed.returncode == 0:
        return True
    if completed.returncode == 1 and f"Session not found: {session_id}" in completed.stderr:
        return False
    raise SessionMigrateError(
        f"Kilo CLI session probe failed with exit status {completed.returncode}"
    )


def _invoke_kilo_import(
    cli: Path,
    bundle_path: Path,
    cwd: Path,
    environ: Mapping[str, str],
) -> None:
    # Kilo 7.5.0 intentionally replaces the bundle's directory with the
    # importer's current instance directory.  Run the official importer from
    # the requested target cwd so the resumed session is attached to the right
    # workspace rather than session-migrate's own process directory.
    _run_kilo([str(cli), "import", str(bundle_path), "--pure"], environ, cwd=cwd)


def _invoke_kilo_export(
    cli: Path,
    session_id: str,
    bundle_path: Path,
    environ: Mapping[str, str],
) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor: int | None = None
    try:
        descriptor = os.open(bundle_path, flags, 0o600)
        completed = subprocess.run(
            [str(cli), "export", session_id, "--pure"],
            env=dict(environ),
            check=False,
            stdout=descriptor,
            stderr=subprocess.PIPE,
            timeout=OPENCODE_EXPORT_TIMEOUT_SECONDS,
        )
        os.fsync(descriptor)
    except (OSError, subprocess.TimeoutExpired) as exc:
        with suppress(OSError):
            bundle_path.unlink()
        raise SessionMigrateError("Kilo CLI export failed") from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)
    if completed.returncode != 0:
        with suppress(OSError):
            bundle_path.unlink()
        raise SessionMigrateError(f"Kilo CLI export failed with exit status {completed.returncode}")
    try:
        exported_size = bundle_path.stat().st_size
    except OSError as exc:
        raise SessionMigrateError("Kilo export artifact is unavailable") from exc
    if exported_size == 0 or exported_size > kilo.MAX_NATIVE_BYTES:
        with suppress(OSError):
            bundle_path.unlink()
        raise SessionMigrateError("Kilo export artifact is empty or exceeds the safety limit")


def _run_kilo(
    command: list[str],
    environ: Mapping[str, str],
    *,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        completed = subprocess.run(
            command,
            env=dict(environ),
            check=False,
            capture_output=True,
            text=True,
            timeout=OPENCODE_COMMAND_TIMEOUT_SECONDS,
            cwd=cwd,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SessionMigrateError("Kilo CLI invocation failed") from exc
    if completed.returncode != 0:
        raise SessionMigrateError(
            f"Kilo CLI command failed with exit status {completed.returncode}"
        )
    return completed


def _write_reserved_file(
    descriptor: int,
    path: Path,
    identity: tuple[int, int],
    data: bytes,
) -> None:
    try:
        os.lseek(descriptor, 0, os.SEEK_SET)
        os.ftruncate(descriptor, 0)
        view = memoryview(data)
        written = 0
        while written < len(view):
            chunk_size = os.write(descriptor, view[written:])
            if chunk_size == 0:
                raise OSError("zero-byte write while finalizing OpenCode manifest")
            written += chunk_size
        os.fsync(descriptor)
    except OSError as exc:
        raise JsonlError(f"cannot finalize OpenCode manifest: {exc.strerror or exc}") from exc
    if not _path_matches_identity(path, identity):
        raise JsonlError("OpenCode manifest changed during import")
    _fsync_directory(path.parent)


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant: {value}")


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _unlink_if_identity_matches(path: Path, identity: tuple[int, int]) -> None:
    try:
        current = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISREG(current.st_mode) and (current.st_dev, current.st_ino) == identity:
        path.unlink()


def _open_identity_guard(path: Path, identity: tuple[int, int], *, writable: bool = False) -> int:
    try:
        descriptor = os.open(
            path,
            (os.O_RDWR if writable else os.O_RDONLY)
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
        )
    except OSError as exc:
        raise JsonlError(
            f"cannot guard target session during install: {exc.strerror or exc}"
        ) from exc
    guarded = os.fstat(descriptor)
    if not stat.S_ISREG(guarded.st_mode) or (guarded.st_dev, guarded.st_ino) != identity:
        os.close(descriptor)
        raise JsonlError("target session changed during installation")
    return descriptor


def _path_matches_identity(path: Path, identity: tuple[int, int]) -> bool:
    try:
        current = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(current.st_mode) and (current.st_dev, current.st_ino) == identity


def _absolute_no_follow(path: Path) -> Path:
    return Path(os.path.abspath(path.expanduser()))
