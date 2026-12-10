"""OpenCode 2.5.1 reads and audits the 2.2.5 transfer; its writer stays pinned."""

import pytest
from test_opencode_v21 import bundle, compaction, parse
from test_opencode_v21_audit import observe

from session_migrate import capabilities, usage
from session_migrate.audit_adapters import LOSS
from session_migrate.conversion import ConversionOptions
from session_migrate.errors import SessionMigrateError
from session_migrate.formats import opencode, opencode_v2
from session_migrate.formats.context_text import synthetic_text_metadata
from session_migrate.lineage import Coverage
from session_migrate.model import AgentFormat, TargetFormat
from session_migrate.witnesses import BoundaryKind


@pytest.mark.parametrize("release", ["2.5.1", "opencode v2.5.1", "2.5.0", "2.5.2-custom"])
def test_v25_selects_the_21_flat_transfer(release, tmp_path):
    value = bundle(tmp_path, release)
    assert opencode.is_v2(release)
    assert opencode.supported_version(release)
    assert opencode_v2.validated_version(release) == "2.5.1"
    assert "recent" not in compaction(value)
    parse(tmp_path, value)


@pytest.mark.parametrize("release", ["2.3.0", "2.3.2", "2.4.6", "2.6.0", "2.50.1", "2.5"])
def test_unexamined_series_stay_unsupported(release):
    assert not opencode.is_v2(release)
    assert not opencode.supported_version(release)


def test_exact_251_is_validated_for_audit_usage_and_titles():
    assert "2.5.1" in opencode_v2.VALIDATED_VERSIONS
    assert "2.5.1" in opencode_v2.PARENT_AWARE_VERSIONS
    assert usage._SCHEMAS[("opencode", "2.5.1")] == "opencode-session-transfer-v2"
    title = capabilities.title_capability_for(AgentFormat.OPENCODE, cli_version="2.5.1")
    assert title.proof_id == "opencode-2.5.1-public-list-cold-export"
    unproven = capabilities.title_capability_for(AgentFormat.OPENCODE, cli_version="2.5.0")
    assert unproven.proof_id is None


def test_251_audit_accepts_parent_busy_and_synthetic_like_225(tmp_path):
    value = bundle(tmp_path, "2.2.5")
    value["info"]["parentID"] = "ses_parent"
    value["info"]["time"]["busy"] = value["info"]["time"]["created"]
    user = next(m for m in value["messages"] if m["type"] == "user")
    value["messages"].insert(
        1,
        {
            "id": user["id"][:-3] + "syn",
            "time": user["time"],
            "type": "synthetic",
            "text": "context",
            "metadata": synthetic_text_metadata(),
        },
    )
    for client in ("2.2.5", "2.5.1"):
        _, audit, observed = observe(value, client)
        assert audit.client_id == client
        issues = dict(audit.issue_counts)
        assert "unsupported_client_version" not in issues
        assert "unknown_field" not in issues
        busy = next(atom for atom in observed.atoms if atom.path == ("info", "time", "busy"))
        assert busy.category == LOSS
        assert observed.boundary.kind is BoundaryKind.UNPROVEN
    _, audit, _ = observe(value, "2.1.1")
    assert audit.coverage is Coverage.UNKNOWN


@pytest.mark.parametrize("client", ["2.5.0", "2.5.2", "2.4.6", "opencode v2.5.1"])
def test_audit_requires_the_exact_251_client(client):
    from test_native_audit import opencode_bundle

    _, audit, _ = observe(opencode_bundle(), client)
    assert audit.client_id is None
    assert dict(audit.issue_counts)["unsupported_client_version"] == 1


def test_context_parent_and_reviewed_writers_stay_pinned_to_225(tmp_path):
    session = parse(tmp_path, bundle(tmp_path, "2.5.1"))
    with pytest.raises(SessionMigrateError, match="2.2.5"):
        opencode.serialize(
            session,
            session_id="ses_child",
            cwd=tmp_path,
            cli_version="2.5.1",
            parent_session_id="ses_" + "a" * 32,
        )
    with pytest.raises(SessionMigrateError, match="2.2.5"):
        ConversionOptions(
            TargetFormat.OPENCODE, target_cli_version="2.5.1", reviewed_portability=True
        )
    with pytest.raises(SessionMigrateError, match="2.2.5"):
        ConversionOptions(
            TargetFormat.OPENCODE,
            target_cli_version="2.5.1",
            target_parent_id="ses_" + "a" * 32,
        )
