import json
import zipfile

import numpy as np
import pytest
from PIL import Image

from src.application.core_api import CoreAPI
from src.application.audit import AuditLog
from src.application.agent_service import AgentService
from src.application.image_plugins import fingerprint
from src.application.plugin_store import PluginStore
from src.application.tool_runtime import ToolRuntime
from src.core.contracts import WorkflowGraph, WorkflowNode
from src.core.contracts.result import CoreOperationError
from src.core.photo_engine import RenderSource
from tests.support import wait_until


def test_agent_confirmation_stale_and_audit(tmp_path):
    source = tmp_path / "source.png"
    Image.new("RGB", (12, 8), "gray").save(source)
    core = CoreAPI()
    session = core.create_session(core.open_source(str(source)).data).data
    audit = AuditLog(str(tmp_path / "audit.jsonl"))
    agent = AgentService(core, audit)
    graph = WorkflowGraph.single_node("color_adjust", {"exposure": 0.3})
    assert agent.propose(session.session_id, graph).error.code == "MODEL_NOT_INSTALLED"
    baseline = session.current_revision
    candidate = agent.propose(session.session_id, graph, model_version="manual-fixture-1").data["candidate_id"]
    assert agent.commit(candidate).error.code == "PERMISSION_DENIED"
    assert core.get_session(session.session_id).data.current_revision == baseline
    original_draft = session.draft_workflow
    assert agent.preview(candidate).success
    assert core.get_session(session.session_id).data.draft_workflow == original_draft
    assert core.get_session(session.session_id).data.current_revision == baseline
    assert agent.commit(candidate, confirmed=True).success
    stale = agent.propose(session.session_id, graph, model_version="manual-fixture-1").data["candidate_id"]
    core.preview(session.session_id, WorkflowGraph())
    assert agent.preview(stale).error.code == "STALE_CANDIDATE"
    events = [json.loads(line)["event"] for line in audit.path.read_text(encoding="utf-8").splitlines()]
    assert "agent.commit.result" in events


def make_plugin(root, script, contract="image/2", **node):
    root.mkdir()
    (root / "main.py").write_text(script, encoding="utf-8")
    manifest = {"plugin_id": "test." + root.name, "version": "1.0", "manifest_version": "2.0",
                "runtime": "subprocess_python", "entrypoint": "main.py",
                "declared_nodes": [{"node_id": "copy", "contract_version": contract, **node}]}
    (root / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


@pytest.fixture
def plugins():
    runtime = ToolRuntime()
    pixels = np.random.default_rng(0).random((8, 12, 3), dtype=np.float32)
    source = RenderSource(pixels, None, "linear32", "source.png", False, (12, 8), "linear_srgb")

    def register(root):
        return runtime.register_image_plugin(root, trusted_hash=fingerprint(root).digest)[0]

    def run(reference, is_cancelled=lambda: False):
        graph = WorkflowGraph(nodes=(WorkflowNode("plugin", "tool", reference.to_params({})),))
        return runtime.snapshot().executor.execute(source, graph, is_cancelled=is_cancelled)

    yield runtime, register, run, source
    runtime.close()


def test_plugin_trust_success_crash_timeout_and_recovery(tmp_path, plugins):
    runtime, register, run, source = plugins
    good = make_plugin(tmp_path / "good", "import helper\ndef process(pixels, params, info):\n    return pixels * helper.GAIN\n")
    (good / "helper.py").write_text("GAIN = 2", encoding="utf-8")
    with pytest.raises(CoreOperationError) as refused:
        runtime.register_image_plugin(good, trusted_hash="0" * 64)
    assert refused.value.error.message_key == "error.plugin.changed"
    good = register(good)
    crash = register(make_plugin(tmp_path / "crash", "def process(pixels, params, info):\n    raise RuntimeError('fixture')\n"))
    slow = register(make_plugin(tmp_path / "slow", "import time\ndef process(pixels, params, info):\n    time.sleep(5)\n",
                                timeout_sec=1))
    np.testing.assert_array_equal(run(good).unwrap().pixels, source.pixels * 2)
    failed = run(crash).error
    assert (failed.code, failed.details["message"]) == ("PLUGIN_CRASH", "RuntimeError: fixture")
    assert run(slow).error.code == "TIMEOUT"
    assert run(good, lambda: True).error.code == "CANCELLED"
    assert run(good).success


def test_plugin_tampered_code_revokes_trust(tmp_path, plugins):
    _, register, run, _ = plugins
    root = make_plugin(tmp_path / "plugin", "def process(pixels, params, info):\n    return pixels\n")
    reference = register(root)
    (root / "main.py").write_text("def process(pixels, params, info):\n    return pixels * 0\n", encoding="utf-8")
    assert run(reference).error.message_key == "error.plugin.changed"


def test_plugin_store_refuses_bad_packages_and_keeps_every_window_working(tmp_path, plugins):
    runtime, _, run, source = plugins

    def pack(name, **node):
        root = make_plugin(tmp_path / name, "def process(pixels, params, info):\n    return pixels * 2\n", **node)
        path = tmp_path / (name + ".opsplugin")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
            for file in ("main.py", "plugin.json"):
                package.write(root / file, file)
        return path

    other_runtime = ToolRuntime()
    try:
        store, other = (PluginStore(tools, tmp_path / "plugins") for tools in (runtime, other_runtime))

        # 坏包和写错的声明都要说明原因
        damaged = tmp_path / "damaged.opsplugin"
        data = bytearray(pack("whole").read_bytes())
        data[30 + len("main.py")] = 0xFF  # 压缩数据的第一个字节
        damaged.write_bytes(data)
        for path, key in ((damaged, "error.plugin.package"), (pack("wrong", node_id=[]), "error.plugin.manifest")):
            with pytest.raises(CoreOperationError) as refused:
                store.inspect(path)
            assert refused.value.error.message_key == key

        # 两个 OPS 窗口各装一个，下次启动两个都在
        first = pack("first")
        installed = store.install(store.inspect(first))
        other.install(other.inspect(pack("second")))
        reopened = PluginStore(other_runtime, tmp_path / "plugins")
        other_runtime.unregister_image_plugin(other.installed()[0].digest)
        reopened.load()
        assert {name: plugin.issue for name, plugin in reopened.current().items()} == {"test.first": "", "test.second": ""}

        # 运行中文件被改过，重新安装后马上能用
        reference = runtime.effect_reference("test.first.copy", {}).unwrap()
        (installed.root / "main.py").write_text("def process(pixels, params, info):\n    return pixels * 0\n", encoding="utf-8")
        assert run(reference).error.message_key == "error.plugin.changed"
        store.install(store.inspect(first))
        np.testing.assert_array_equal(run(reference).unwrap().pixels, source.pixels * 2)
    finally:
        other_runtime.close()


def test_script_plugin_reads_and_writes_npy(tmp_path, plugins):
    _, register, run, source = plugins
    reference = register(make_plugin(tmp_path / "script", """
import json, sys
import numpy as np
request = json.load(sys.stdin)
assert request["protocol"] == "image/1" and request["node_id"] == "copy"
np.save(request["output"]["pixels"], np.load(request["input"]["pixels"]) * 2)
print(json.dumps({"protocol": "image/1", "status": "ok"}))
""", "image/1"))
    np.testing.assert_array_equal(run(reference).unwrap().pixels, source.pixels * 2)


def test_plugin_log_overflow_terminates_before_cleanup(tmp_path, plugins, monkeypatch):
    from src.application import plugin_process
    _, register, run, _ = plugins
    processes, folders = [], []
    spawn = plugin_process._spawn

    def remember(command, folder, log, **streams):
        folders.append(folder)
        processes.append(spawn(command, folder, log, **streams))
        return processes[-1]

    monkeypatch.setattr(plugin_process, "_spawn", remember)
    reference = register(make_plugin(tmp_path / "loud",
        "import sys, time\nsys.stderr.write('x' * 1100000)\nsys.stderr.flush()\ntime.sleep(10)\n", "image/1"))
    failed = run(reference).error
    assert failed.code == "PLUGIN_CRASH" and "1 MB" in failed.details["message"]
    assert processes and all(process.poll() is not None for process in processes)
    wait_until(lambda: all(not folder.exists() for folder in folders), "插件工作目录已删掉")
