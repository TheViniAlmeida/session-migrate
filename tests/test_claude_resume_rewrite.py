"""Claude 2.1.293 resume rewrite: an earlier block re-appended with wrapper drift.

All rows are invented. The shape mirrors an observed resume: a contiguous run that
repeats earlier records in their original order, differing only in `slug`,
`promptId`, `cwd` and `toolUseResult`, written just before a compact boundary.
"""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import pytest
from test_claude_latest import _observe, _parse, _record

from session_migrate.conversion import ConversionOptions, convert_session
from session_migrate.errors import SessionMigrateError
from session_migrate.formats import claude
from session_migrate.jsonl import encode_jsonl
from session_migrate.lineage import Coverage
from session_migrate.model import EventKind, TargetFormat

VERSION = "2.1.293"
REASON = "duplicate_resume_rewrite_envelope"


def row(role, uid, parent, content="text", **fields):
    return _record(
        role,
        uid,
        parent,
        content,
        version=VERSION,
        timestamp=f"2026-10-01T10:00:{len(uid):02d}-03:00",
        **fields,
    )


def attachment(uid, parent):
    value = row("user", uid, parent)
    value.pop("message")
    value.update(type="attachment", attachment={"type": "file", "content": "OPAQUE_FIXTURE"})
    return value


def hook(uid, parent):
    value = row("user", uid, parent)
    value.pop("message")
    value.update(type="system", subtype="stop_hook_summary", hookInfos=[{"command": "fixture"}])
    return value


def original_block():
    call = [{"type": "tool_use", "id": "call-1", "name": "Read", "input": {"path": "a"}}]
    result = [{"type": "tool_result", "tool_use_id": "call-1", "content": "contents"}]
    return [
        row("user", "u1", None, "first request", promptId="p1"),
        attachment("at1", "u1"),
        row("assistant", "a1", "at1", call),
        row("user", "r1", "a1", result, promptId="p1", toolUseResult={"stdout": "old"}),
        row("assistant", "a2", "r1", "first answer"),
        hook("h1", "a2"),
    ]


def rewritten(records):
    copies = []
    for value in copy.deepcopy(records):
        value["slug"] = "resumed-slug"
        if "promptId" in value:
            value["promptId"] = "p-resumed"
        if "toolUseResult" in value:
            value["toolUseResult"] = {"stdout": "WRAPPER_ONLY_SENTINEL"}
        copies.append(value)
    return copies


def boundary_and_tail():
    boundary = row("user", "cb", None)
    boundary.pop("message")
    boundary.update(
        type="system",
        subtype="compact_boundary",
        logicalParentUuid="h1",
        compactMetadata={"trigger": "auto", "preTokens": 1},
    )
    summary = row("user", "s1", "cb", "Synthetic summary", isCompactSummary=True)
    return [
        boundary,
        summary,
        row("user", "u2", "s1", "after compaction"),
        row("assistant", "a3", "u2", "final answer"),
    ]


def transcript(*, drift_cwd=False):
    block = original_block()
    copies = rewritten(block)
    if drift_cwd:
        copies[0]["cwd"] = "/fixture/elsewhere"
    return [*block, *copies, *boundary_and_tail()]


def texts(session):
    return [event.text for event in session.events if event.kind is EventKind.MESSAGE]


def reasons(session):
    return [
        event.payload["reason"]
        for event in session.events
        if event.kind is EventKind.OPAQUE and event.payload["reason"].startswith("duplicate")
    ]


def test_contiguous_rewrite_is_deduplicated_and_counted_without_content():
    rows = transcript()
    before = copy.deepcopy(rows)
    session = _parse(rows)
    assert rows == before
    assert session.cli_version == VERSION
    assert session.raw_record_count == len(rows)
    assert session.source_sha256 == hashlib.sha256(encode_jsonl(rows)).hexdigest()
    assert session.cwd == Path("/fixture/work")
    assert "after compaction" in texts(session)
    assert "final answer" in texts(session)
    assert reasons(session) == [REASON] * 6
    rewrite_indices = [
        event.provenance.record_index
        for event in session.events
        if event.kind is EventKind.OPAQUE and event.payload["reason"] == REASON
    ]
    assert rewrite_indices == list(range(6, 12))
    assert "WRAPPER_ONLY_SENTINEL" not in repr(session.events)
    assert "resumed-slug" not in repr(session.events)
    artifact = convert_session(
        session,
        ConversionOptions(
            TargetFormat.OPENCODE,
            session_id="0f4f6c4e-29d2-4a51-8a3b-3dd2b8c5c111",
            target_cli_version="2.2.5",
            cwd=Path("/fixture/work"),
        ),
    )
    assert artifact.dropped[f"opaque:{REASON}"] == 6
    manifest = repr(artifact.manifest(output_path="opencode:fixture"))
    assert "WRAPPER_ONLY_SENTINEL" not in manifest
    assert "resumed-slug" not in manifest
    assert b"WRAPPER_ONLY_SENTINEL" not in artifact.native_bytes


def test_rewrite_audit_stays_unproven_and_accounts_each_copy():
    rows = transcript()
    audit, observation = _observe(rows)
    issues = dict(audit.issue_counts)
    assert issues["duplicate_envelope_unproven"] == issues["duplicate_envelope_loss"] == 6
    assert "invalid_graph" not in issues
    assert "parser_rejected_source" not in issues
    assert audit.client_id is None
    assert audit.coverage is observation.coverage is Coverage.UNKNOWN


def test_cwd_drift_in_rewrite_requires_explicit_destination():
    session = _parse(transcript(drift_cwd=True))
    assert session.cwd is None
    assert "duplicate_envelope_cwd_conflict" in reasons(session)
    with pytest.raises(SessionMigrateError, match="explicit destination --cwd"):
        convert_session(
            session, ConversionOptions(TargetFormat.OPENCODE, target_cli_version="2.2.5")
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("parentUuid", "u1"),
        ("timestamp", "2026-10-01T11:00:00-03:00"),
        ("message", {"role": "assistant", "content": "changed"}),
        ("sessionId", "another-session"),
        ("isSidechain", True),
        ("isMeta", True),
        ("requestId", "unreviewed"),
        ("gitBranch", "another-branch"),
        ("version", "2.1.295"),
    ],
)
def test_any_non_wrapper_difference_stays_rejected(field, value):
    rows = transcript()
    rows[8][field] = value
    with pytest.raises(SessionMigrateError, match="duplicate record UUID"):
        _parse(rows)


def test_type_change_and_missing_identity_stay_rejected():
    rows = transcript()
    rows[10]["type"] = "user"
    with pytest.raises(SessionMigrateError, match="duplicate record UUID"):
        _parse(rows)
    rows = transcript()
    rows[8].pop("timestamp")
    with pytest.raises(SessionMigrateError, match="duplicate record UUID"):
        _parse(rows)


def test_reordered_run_stays_rejected():
    rows = transcript()
    rows[8], rows[9] = rows[9], rows[8]
    with pytest.raises(SessionMigrateError, match="duplicate record UUID"):
        _parse(rows)


def test_second_rewrite_of_the_same_record_stays_rejected():
    rows = transcript()
    rows.append(copy.deepcopy(rows[6]))
    with pytest.raises(SessionMigrateError, match="duplicate record UUID"):
        _parse(rows)


def test_compact_boundary_copy_stays_rejected():
    rows = transcript()
    rows.append(copy.deepcopy(rows[12]))
    with pytest.raises(SessionMigrateError, match="duplicate record UUID"):
        _parse(rows)


@pytest.mark.parametrize("version", ["2.1.284", "2.1.295", "2.1.299", "2.1.306", "2.1.318"])
def test_uninspected_versions_do_not_inherit_rewrite_acceptance(version):
    rows = transcript()
    for value in rows:
        value["version"] = version
    with pytest.raises(SessionMigrateError, match="duplicate record UUID"):
        _parse(rows)


def test_rewrite_contract_grants_no_writer_or_audit_authority():
    assert VERSION in claude.RESUME_REWRITE_VERSIONS
    assert VERSION not in claude.VALIDATED_CLAUDE_VERSIONS
    assert VERSION not in claude.READABLE_CLAUDE_VERSIONS
