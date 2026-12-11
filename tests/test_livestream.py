import json
import os
import sys
from types import ModuleType

import pytest

from urdf2vla import cli
from urdf2vla.sim import entry


@pytest.mark.parametrize(
    ("skill", "options", "mode", "address"),
    [
        ("launch_sim", [], None, None),
        ("launch_sim", ["--livestream"], 2, None),
        ("launch_sim", ["--livestream", "1", "--public-ip", "203.0.113.5"], 1, "203.0.113.5"),
        ("collect_dataset", ["--livestream"], 2, None),
        ("collect_dataset", ["--livestream", "1", "--public-ip", "203.0.113.5"], 1, "203.0.113.5"),
        ("mimic_source", ["--source-device", "keyboard", "--livestream", "1", "--public-ip", "203.0.113.5"], 1, "203.0.113.5"),
        ("mimic_generate", [], None, None),
    ],
)
def test_sim_entry_passes_livestream_configuration_to_kit(monkeypatch, skill, options, mode, address):
    class ReachedKit(Exception):
        pass

    def launch_simulation(cfg, launcher):
        assert launcher.get("livestream") == mode
        assert os.environ.get("PUBLIC_IP") == address
        raise ReachedKit

    isaaclab_app = ModuleType("isaaclab.app")
    isaaclab_app.launch_simulation = launch_simulation
    monkeypatch.setitem(sys.modules, "isaaclab.app", isaaclab_app)
    monkeypatch.setattr(os, "environ", {key: value for key, value in os.environ.items() if key != "PUBLIC_IP"})
    monkeypatch.setattr(sys, "argv", ["sim.entry", skill, "--project", "demo", *options])
    with pytest.raises(ReachedKit):
        entry.main()


@pytest.mark.parametrize("skill", ["launch_sim", "collect_dataset", "record_source_demos", "generate_mimic"])
@pytest.mark.parametrize("options", [["--public-ip", "203.0.113.5"], ["--livestream", "--public-ip", "203.0.113.5"]])
def test_public_ip_needs_livestream_1(capsys, skill, options):
    assert cli.main([skill, *options]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "error"
    assert "--public-ip" in result["errors"][0]


@pytest.mark.parametrize("skill", ["launch_sim", "collect_dataset", "record_source_demos", "generate_mimic"])
@pytest.mark.parametrize("options", [["--livestream", "1"], ["--livestream", "1", "--public-ip"]])  # 後者は空の $IP
def test_public_ip_is_detected_when_omitted(capsys, monkeypatch, skill, options):
    monkeypatch.setattr(cli, "_detect_public_ip", lambda: "203.0.113.9")
    seen = {}

    def stop(args):  # 検証の後、プロジェクトを開くところで止める
        seen["public_ip"] = args.public_ip
        raise SystemExit(0)

    monkeypatch.setattr(cli, "_project", stop)
    with pytest.raises(SystemExit):
        cli.main([skill, *options])
    assert seen["public_ip"] == "203.0.113.9"
    assert "配信の接続先: 203.0.113.9" in capsys.readouterr().err


def test_public_ip_detection_failure_fails_as_json(capsys, monkeypatch):
    monkeypatch.setattr(cli, "_detect_public_ip", lambda: None)
    assert cli.main(["launch_sim", "--livestream", "1"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "error" and "--public-ip <IPv4>" in result["errors"][0]


def test_detect_public_ip_uses_the_environment_then_the_services(monkeypatch):
    import urllib.request

    monkeypatch.setenv("URDF2VLA_PUBLIC_IP", "198.51.100.4")
    assert cli._detect_public_ip() == "198.51.100.4"
    monkeypatch.delenv("URDF2VLA_PUBLIC_IP")
    answers = iter([OSError("offline"), b"2001:db8::1\n", b"203.0.113.20\n"])

    class Response:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            return self.body[:n]

    def urlopen(url, timeout):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return Response(answer)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(cli, "_PUBLIC_IP_SERVICES", ("a", "b", "c"))
    assert cli._detect_public_ip() == "203.0.113.20"  # 失敗と IPv6 は飛ばす


@pytest.mark.parametrize("address", ["brev-host.example", "203.0.113.256", "2001:db8::1"])
def test_public_ip_must_be_ipv4_and_fails_as_json(capsys, address):
    assert cli.main(["launch_sim", "--livestream", "1", "--public-ip", address]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "error"
    assert "IPv4" in result["errors"][0] and address in result["errors"][0]


def test_generate_mimic_streams_every_step(tmp_path, capsys, monkeypatch):
    """--livestream では、元のデモ・生成・画像付きの記録のすべてを配信する。人を待つのは元のデモの工程だけで、
    生成と記録は工程の時間の上限を残す。"""
    proj, calls = _mimic_calls(tmp_path, capsys, monkeypatch)
    opts = {"source_demos": 1, "source_device": "keyboard", "trials": 1, "dataset": "demos", "seed": 0,
            "timeout": 60.0, "livestream": 1, "public_ip": "203.0.113.5"}  # fmt: skip
    result = _call("generate_mimic", proj, opts)
    assert result.status == "ok", result.errors
    progress = capsys.readouterr().err
    assert "1/3" in progress and "3/3" in progress and "配信クライアントで接続" in progress
    assert progress.count("もう一度接続") == 2
    assert [n for n, _, _ in calls] == ["mimic_source", "mimic_generate", "collect_dataset"]
    stream = ["--livestream", "1", "--public-ip", "203.0.113.5"]
    assert all(extra[-4:] == stream or extra[-8:-4] == stream for _, extra, _ in calls)
    assert [t for _, _, t in calls] == [None, 60.0, 60.0]


def test_generate_mimic_streams_the_reused_source_too(tmp_path, capsys, monkeypatch):
    """record_source_demos の後の generate_mimic --livestream 1 は、生成と記録を配信する。"""
    proj, calls = _mimic_calls(tmp_path, capsys, monkeypatch)
    (proj / "datasets").mkdir(exist_ok=True)
    (proj / "datasets" / "demos_mimic_src.hdf5").write_bytes(b"")
    opts = {"source_demos": 10, "trials": 5, "dataset": "demos", "seed": 0, "timeout": 60.0, "livestream": 1, "public_ip": "203.0.113.5"}
    assert _call("generate_mimic", proj, opts).status == "ok"
    assert [n for n, _, _ in calls] == ["mimic_generate", "collect_dataset"]
    assert all("--livestream" in extra and timeout == 60.0 for _, extra, timeout in calls)
    err = capsys.readouterr().err
    assert "配信クライアントで接続" in err and "もう一度接続" in err


def _mimic_calls(tmp_path, capsys, monkeypatch):
    """Mimic の工程の Isaac Sim の実行を記録するだけにした、物体 1 つ + 容器のプロジェクト。"""
    from test_task import _configure

    from urdf2vla.result import SkillResult
    from urdf2vla.skills import mimic

    _configure(tmp_path, capsys, {"objects": ["color_cube"], "container": "klt_bin"})
    calls = []

    def run_sim_skill(sim, name, project, extra, log_path, timeout):
        calls.append((name, extra, timeout))
        r = SkillResult(skill=name)
        r.data = {"saved": 2, "generated_successes": 1, "trials": 1}
        return r

    monkeypatch.setattr(mimic, "load_runtime", lambda kind: object())
    monkeypatch.setattr(mimic, "run_sim_skill", run_sim_skill)
    return tmp_path / "proj", calls


def _call(skill_name, proj, opts):
    import logging

    from urdf2vla.project import Project
    from urdf2vla.registry import SKILLS
    from urdf2vla.result import SkillResult

    result = SkillResult(skill=skill_name)
    SKILLS[skill_name].func(Project(proj), opts, result, logging.getLogger("test"))
    return result


def test_record_source_demos_runs_only_the_source_step_and_streams_it(tmp_path, capsys, monkeypatch):
    """テレオペ（元のデモの記録）だけの工程。配信して、終わるまで待つ。"""
    proj, calls = _mimic_calls(tmp_path, capsys, monkeypatch)
    opts = {"device": "keyboard", "num_demos": 2, "dataset": "demos", "seed": 0, "timeout": 60.0, "livestream": 1, "public_ip": "203.0.113.5"}
    result = _call("record_source_demos", proj, opts)
    assert result.status == "ok", result.errors
    assert result.next == ["generate_mimic"] and result.data["saved"] == 2
    [(name, extra, timeout)] = calls
    assert name == "mimic_source" and timeout is None
    assert extra == ["--dataset", "demos", "--seed", "0", "--source-demos", "2", "--source-device", "keyboard",
                     "--livestream", "1", "--public-ip", "203.0.113.5"]  # fmt: skip
    err = capsys.readouterr().err
    assert "1/1 元のデモを記録しています" in err and "配信クライアント" in err


def test_generate_mimic_reuses_the_recorded_source_demos(tmp_path, capsys, monkeypatch):
    """--source-device を省くと、record_source_demos の元のデモを使い、生成と記録だけを行う（テレオペをやり直さない）。"""
    proj, calls = _mimic_calls(tmp_path, capsys, monkeypatch)
    assert _call("record_source_demos", proj, {"device": "scripted", "num_demos": 2, "dataset": "demos", "seed": 0, "timeout": 60.0}).status == "ok"
    (proj / "datasets").mkdir(exist_ok=True)
    (proj / "datasets" / "demos_mimic_src.hdf5").write_bytes(b"")
    (proj / "logs" / "latest_record_source_demos.json").write_text(json.dumps({"data": {"saved": 2}}))
    calls.clear()
    capsys.readouterr()
    opts = {"source_demos": 10, "trials": 5, "dataset": "demos", "seed": 0, "timeout": 60.0}
    result = _call("generate_mimic", proj, opts)
    assert result.status == "ok", result.errors
    assert [n for n, _, _ in calls] == ["mimic_generate", "collect_dataset"]
    assert result.data["summary"]["source_demos"] == 2 and result.data["summary"]["source_reused"] is True
    err = capsys.readouterr().err
    assert "datasets/demos_mimic_src.hdf5" in err and "1/2" in err and "2/2" in err

    calls.clear()  # --source-device を付ければ、今までどおり集め直す
    result = _call("generate_mimic", proj, {**opts, "source_device": "scripted"})
    assert [n for n, _, _ in calls] == ["mimic_source", "mimic_generate", "collect_dataset"]


def test_generate_mimic_refuses_source_demos_older_than_the_teleop_setup(tmp_path, capsys, monkeypatch):
    import os

    proj, calls = _mimic_calls(tmp_path, capsys, monkeypatch)
    src = proj / "datasets" / "demos_mimic_src.hdf5"
    src.parent.mkdir(exist_ok=True)
    src.write_bytes(b"")
    teleop = proj / "generated" / "teleop.yaml"
    teleop.write_text("{}\n")
    os.utime(src, (teleop.stat().st_mtime - 60, teleop.stat().st_mtime - 60))
    result = _call("generate_mimic", proj, {"source_demos": 10, "trials": 5, "dataset": "demos", "seed": 0, "timeout": 60.0})
    assert result.status == "error" and "record_source_demos" in result.errors[0]
    assert calls == []
