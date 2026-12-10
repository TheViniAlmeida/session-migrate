"""Exact stock 2.5.1 gates inside private filesystem and network namespaces."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from native_sandbox import private_root_masks
from test_opencode_v21 import bundle

from session_migrate.formats import opencode

STOCK_SHA256 = "68a16c6e3c1ee6d1872bfdc8d5f42aeedfed863cfff3fc4a69e895678d9e025b"


@pytest.fixture
def native(tmp_path):
    selected = os.environ.get("SESSION_MIGRATE_TEST_OPENCODE_V25")
    if not selected:
        pytest.skip("set SESSION_MIGRATE_TEST_OPENCODE_V25 to the exact stock 2.5.1 ELF")
    bwrap = shutil.which("bwrap")
    if not bwrap:
        pytest.skip("bubblewrap is required for the private 2.5.1 native gate")
    binary = Path(selected).resolve()
    assert hashlib.sha256(binary.read_bytes()).hexdigest() == STOCK_SHA256
    env = {
        "PATH": os.defpath,
        "LANG": "C.UTF-8",
        "PYTHONPATH": "/tmp/session-migrate-src:/tmp/session-migrate-tests",
        "OPENCODE_DISABLE_AUTOUPDATE": "true",
        "OPENCODE_DISABLE_PRUNE": "true",
        "OPENCODE_SERVER_PASSWORD": "SYNTHETIC_LOCAL_TEST_PASSWORD",
        "OPENCODE_CONFIG_CONTENT": '{"warming":false,"disabled_providers":["opencode"]}',
    }
    for name in (
        "HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_CACHE_HOME",
        "XDG_STATE_HOME",
        "TMPDIR",
    ):
        folder = tmp_path / name.lower()
        folder.mkdir(mode=0o700)
        env[name] = str(folder)
    project = tmp_path / "project"
    project.mkdir(mode=0o700)
    repo = Path(__file__).resolve().parents[1]
    prefix = [
        bwrap,
        "--die-with-parent",
        "--unshare-net",
        "--unshare-pid",
        "--ro-bind",
        "/",
        "/",
        *private_root_masks(),
        "--dev",
        "/dev",
        "--bind",
        str(tmp_path),
        str(tmp_path),
        "--ro-bind",
        str(binary),
        "/tmp/opencode-v25",
        "--ro-bind",
        str(repo / "src"),
        "/tmp/session-migrate-src",
        "--ro-bind",
        str(repo / "tests"),
        "/tmp/session-migrate-tests",
        "--proc",
        "/proc",
        "--chdir",
        str(project),
        "--",
    ]

    def run(args, *, worker=False):
        result = subprocess.run(
            prefix
            + (
                [
                    "/usr/bin/python3",
                    "-I",
                    "-B",
                    "-c",
                    "import sys;sys.path[:0]="
                    "['/tmp/session-migrate-src','/tmp/session-migrate-tests'];" + args,
                    str(tmp_path),
                ]
                if worker
                else ["/tmp/opencode-v25", *args]
            ),
            cwd=project,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr
        assert max(len(result.stdout), len(result.stderr)) < 4 * 1024 * 1024
        return result.stdout

    assert run(["--version"]).strip() == "opencode v2.5.1"
    return project, run


@pytest.mark.parametrize("private_window", [False, True])
def test_stock_251_cold_transfer_retains_portable_history(native, tmp_path, private_window):
    project, run = native
    value = bundle(project, "2.5.1")
    checkpoint = next(message for message in value["messages"] if message["type"] == "compaction")
    user = next(message for message in value["messages"] if message["type"] == "user")
    if private_window:
        checkpoint["native"] = {"messages": [], "opaque": "PRIVATE_REPLAY_251"}
    else:
        checkpoint["metadata"] = {"keepID": user["id"]}
    source = tmp_path / "import.json"
    source.write_text(json.dumps(value))
    run(["session", "import", str(source), "--directory", str(project), "--standalone"])
    exported = json.loads(run(["session", "export", value["info"]["id"], "--standalone"]))
    assert exported["info"]["title"] == value["info"]["title"]
    actual = next(message for message in exported["messages"] if message["type"] == "compaction")
    assert "recent" not in actual
    assert any(message.get("files") for message in exported["messages"])
    source.write_text(json.dumps(exported))
    session = opencode.parse_session(source)
    written, _ = opencode.serialize(
        session, session_id="ses_reimport251", cwd=project, cli_version="2.5.1"
    )
    assert b"PRIVATE_REPLAY_251" not in written
    if private_window:
        assert any(event.text == user["text"] for event in session.events)
    else:
        assert any(user["text"] in (event.text or "") for event in session.events)
    source.write_bytes(written)
    run(["session", "import", str(source), "--directory", str(project), "--standalone"])
    reopened = json.loads(run(["session", "export", "ses_reimport251", "--standalone"]))
    assert reopened["info"]["id"] == "ses_reimport251"
    assert reopened["messages"]


_SERVER_PROBE = r"""
import base64, json, os, pathlib, socket, subprocess, sys, time, urllib.error, urllib.request
from session_migrate import openchamber
from offline_provider import offline_provider
root = pathlib.Path(sys.argv[1]); project = root / "project"; binary = "/tmp/opencode-v25"
provider_context = offline_provider("CHILD251_RESUMED_MARKER")
provider = provider_context.__enter__()
(project / "opencode.json").write_text(json.dumps({
    "warming":False,"disabled_providers":["opencode"],"providers":{"fixture":{
        "package":"@opencode/ai/providers/openai-compatible",
        "settings":{"apiKey":"fake-only","baseURL":f"http://127.0.0.1:{provider.server_port}/v1"},
        "models":{"test":{"limit":{"context":64000,"output":4096}}}
    }}}))
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]
origin = f"http://127.0.0.1:{port}"
auth = base64.b64encode(("opencode:" + os.environ["OPENCODE_SERVER_PASSWORD"]).encode()).decode()
def request(route, payload=None):
    req = urllib.request.Request(origin + route,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={"content-type":"application/json", "Authorization":"Basic " + auth})
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.load(response)
def cli(*args):
    result = subprocess.run([binary, *args, "--server", origin], cwd=project,
        env=os.environ, capture_output=True, text=True, timeout=50)
    assert result.returncode == 0, result.stderr
    return result.stdout
def start():
    server = subprocess.Popen([binary,"serve","--hostname","127.0.0.1","--port",str(port)],
        cwd=project, env=os.environ, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(300):
        if server.poll() is not None: raise AssertionError("synthetic server exited")
        try:
            assert request("/api/info")["version"] == "2.5.1"
            return server
        except (OSError, urllib.error.URLError): time.sleep(.05)
    server.terminate(); server.wait(timeout=10)
    raise AssertionError("synthetic server timed out")
server = start()
try:
    missing = json.loads((root / "child.json").read_text())
    missing["info"]["id"] = "ses_missingparent251"
    missing["info"]["parentID"] = "ses_absent251"
    try: request("/api/experimental/session/import",
        {**missing,"location":{"directory":str(project)}})
    except urllib.error.HTTPError as error: assert error.code == 404
    else: raise AssertionError("missing parent import unexpectedly succeeded")
    for name in ["parent", "child"]:
        assert "Imported session:" in cli("session","import",str(root / (name + ".json")),
            "--directory",str(project))
    binding = openchamber.probe_backend(origin, os.environ)
    assert binding["version"] == "2.5.1"
    assert openchamber.session_exists(origin,"ses_child251",os.environ)
    assert openchamber.list_session_ids(origin,os.environ) == {"ses_parent251","ses_child251"}
    assert openchamber.verify_session_discovery(origin,"ses_parent251",project,os.environ) == {
        "id":"ses_parent251","directory":str(project),"title":"parent persistent fixture 251"}
    assert not openchamber.session_exists(origin,"ses_absent251",os.environ)
    all_ids = {item["id"] for item in request("/api/session?limit=10&order=desc")["data"]}
    roots = {item["id"] for item in request("/api/session?parentID=null&limit=10")["data"]}
    children = {item["id"] for item in
        request("/api/session?parentID=ses_parent251&limit=10")["data"]}
    assert all_ids == {"ses_parent251","ses_child251"}
    assert roots == {"ses_parent251"} and children == {"ses_child251"}
    messages = request("/api/session/ses_child251/message?limit=100")
    assert messages["data"]
    exported = json.loads(cli("session","export","ses_child251"))
    assert exported["info"]["parentID"] == "ses_parent251"
    assert exported["messages"]
finally:
    server.terminate(); server.wait(timeout=10)
server = start()
try:
    assert request("/api/session/ses_child251")["data"]["parentID"] == "ses_parent251"
    before = json.loads(cli("session","export","ses_child251"))
    assert before["info"]["title"] == "child persistent fixture 251"
    cli("run","--session","ses_child251","--model","fixture/test","--format","json",
        "Continue this persistent child independently")
    after = json.loads(cli("session","export","ses_child251"))
    assert after["info"]["parentID"] == "ses_parent251"
    assert after["info"]["title"] == before["info"]["title"]
    assert len(after["messages"]) > len(before["messages"])
    assert any(content.get("text") == provider.reply for message in after["messages"]
        if message["type"] == "assistant" for content in message["content"])
    assert provider.requests
    replay = json.dumps(provider.requests)
    assert "CHILD251_HISTORY_MARKER" in replay
    assert "PARENT251_HISTORY_MARKER" not in replay
    print(json.dumps({"version":"2.5.1","cold_parent_id":True,"api_list":True,
        "api_message":True,"backend_identity":True,"cli_server_import_export":True,
        "child_resumable":True,"child_history_independent":True}))
finally:
    server.terminate(); server.wait(timeout=10)
    provider_context.__exit__(None,None,None)
"""


def test_stock_251_server_import_api_and_persistent_parent(native, tmp_path):
    project, run = native
    for name in ("parent", "child"):
        value = bundle(project, "2.5.1")
        value["info"]["id"] = f"ses_{name}251"
        value["info"]["title"] = f"{name} persistent fixture 251"
        value["messages"] = [
            message for message in value["messages"] if message["type"] != "compaction"
        ]
        next(message for message in value["messages"] if message["type"] == "user")["text"] = (
            f"{name.upper()}251_HISTORY_MARKER"
        )
        if name == "child":
            value["info"]["parentID"] = "ses_parent251"
        (tmp_path / f"{name}.json").write_text(json.dumps(value))
    result = json.loads(run(_SERVER_PROBE, worker=True))
    assert result["version"] == "2.5.1"
    assert all(value for key, value in result.items() if key != "version")


_CHILD_PROBE = r"""
import json, os, pathlib, sys
from session_migrate import conversion
root = pathlib.Path(sys.argv[1]); project = root / "project"
cli = pathlib.Path("/tmp/opencode-v25")
env = dict(os.environ)
for name in ["parent", "child"]:
    conversion._invoke_opencode_import(cli, root / (name + ".json"), env, cwd=project)
# The 2.5.1 CLI list returns roots only; the exact export still proves the child.
assert conversion._opencode_session_ids(cli, env) == {"ses_parent251"}
assert conversion._opencode_session_exists(cli, "ses_child251", env)
assert not conversion._opencode_session_exists(cli, "ses_absent251", env)
print(json.dumps({"child_visible_by_exact_export": True, "absence_proven": True}))
"""


def test_stock_251_exact_export_proves_children_absent_from_root_list(native, tmp_path):
    project, run = native
    for name in ("parent", "child"):
        value = bundle(project, "2.5.1")
        value["info"]["id"] = f"ses_{name}251"
        value["messages"] = [m for m in value["messages"] if m["type"] != "compaction"]
        if name == "child":
            value["info"]["parentID"] = "ses_parent251"
        (tmp_path / f"{name}.json").write_text(json.dumps(value))
    result = json.loads(run(_CHILD_PROBE, worker=True))
    assert result == {"child_visible_by_exact_export": True, "absence_proven": True}


def test_stock_251_accepts_the_225_context_transfer_unchanged(native, tmp_path):
    """The writer stays pinned to 2.2.5; 2.5.1 must round-trip that transfer exactly."""
    from session_migrate.formats.context_text import synthetic_text_metadata

    project, run = native
    parent = bundle(project, "2.2.5")
    parent["info"]["id"] = "ses_contextparent251"
    parent["messages"] = [m for m in parent["messages"] if m["type"] != "compaction"]
    (tmp_path / "parent.json").write_text(json.dumps(parent))
    run(["session", "import", str(tmp_path / "parent.json"), "--directory", str(project)])
    value = bundle(project, "2.2.5")
    value["info"]["id"] = "ses_context251"
    value["info"]["parentID"] = "ses_contextparent251"
    value["info"]["time"]["busy"] = value["info"]["time"]["created"]
    user = next(message for message in value["messages"] if message["type"] == "user")
    synthetic = {
        "id": user["id"][:-3] + "syn",
        "time": user["time"],
        "type": "synthetic",
        "text": "SYNTHETIC_CONTEXT_251",
        "metadata": synthetic_text_metadata(),
    }
    value["messages"].insert(value["messages"].index(user) + 1, synthetic)
    source = tmp_path / "context.json"
    source.write_text(json.dumps(value))
    run(["session", "import", str(source), "--directory", str(project), "--standalone"])
    exported = json.loads(run(["session", "export", "ses_context251", "--standalone"]))
    # Every message body is unchanged: IDs, order, types, text, tools and metadata.
    # Stock 2.2.5 and 2.5.1 both drop `time.completed` on a compaction checkpoint.
    expected = json.loads(json.dumps(value["messages"]))
    for message in expected:
        if message["type"] == "compaction":
            message["time"].pop("completed", None)
    assert exported["messages"] == expected
    assert _info_without_runtime_drift(exported["info"]) == _info_without_runtime_drift(
        value["info"]
    )
    assert exported["info"]["parentID"] == "ses_contextparent251"
    # `time.busy` is a runtime marker: stock 2.2.5 and 2.5.1 both drop it on import.
    assert "busy" not in exported["info"]["time"]
    assert exported["info"]["time"]["created"] == value["info"]["time"]["created"]
    path = tmp_path / "exported.json"
    path.write_text(json.dumps(exported))
    parsed = opencode.parse_import(path)
    assert parsed.session_id == "ses_context251"
    assert any(event.text == "SYNTHETIC_CONTEXT_251" for event in parsed.events)


def _info_without_runtime_drift(info):
    """Drop only the drift observed for the same transfer in stock 2.2.5 and 2.5.1.

    `projectID` is generated by the destination store, `time.updated` is the
    import clock, `time.busy` is a runtime marker dropped on import, and
    `model.variant` is the default variant stock may add.
    """

    value = json.loads(json.dumps(info))
    value.pop("projectID", None)
    value.get("time", {}).pop("updated", None)
    value.get("time", {}).pop("busy", None)
    if isinstance(value.get("model"), dict):
        value["model"].pop("variant", None)
    return value
