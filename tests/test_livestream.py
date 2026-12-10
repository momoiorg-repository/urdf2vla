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


@pytest.mark.parametrize("skill", ["launch_sim", "collect_dataset", "generate_mimic"])
@pytest.mark.parametrize("options", [["--livestream", "1"], ["--public-ip", "203.0.113.5"]])
def test_public_mode_and_ipv4_are_required_together(capsys, skill, options):
    assert cli.main([skill, *options]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "error"
    assert "--public-ip" in result["errors"][0]


@pytest.mark.parametrize("address", ["brev-host.example", "203.0.113.256", "2001:db8::1"])
def test_public_ip_must_be_ipv4_and_fails_as_json(capsys, address):
    assert cli.main(["launch_sim", "--livestream", "1", "--public-ip", address]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "error"
    assert "IPv4" in result["errors"][0] and address in result["errors"][0]


def test_generate_mimic_streams_only_the_source_demos(tmp_path, capsys, monkeypatch):
    """配信は人が操作する元のデモの工程だけ。生成と画像付きの記録は画面なしで、工程の時間の上限も残す。"""
    import logging

    from test_task import _configure

    from urdf2vla.project import Project
    from urdf2vla.registry import SKILLS
    from urdf2vla.result import SkillResult
    from urdf2vla.skills import mimic

    _configure(tmp_path, capsys, {"objects": ["color_cube"], "container": "klt_bin"})
    calls = []

    def run_sim_skill(sim, name, project, extra, log_path, timeout):
        calls.append((name, extra, timeout))
        r = SkillResult(skill=name)
        r.data = {"saved": 1, "generated_successes": 1, "trials": 1}
        return r

    monkeypatch.setattr(mimic, "load_runtime", lambda kind: object())
    monkeypatch.setattr(mimic, "run_sim_skill", run_sim_skill)
    opts = {"source_demos": 1, "source_device": "keyboard", "trials": 1, "dataset": "demos", "seed": 0,
            "timeout": 60.0, "livestream": 1, "public_ip": "203.0.113.5"}  # fmt: skip
    result = SkillResult(skill="generate_mimic")
    SKILLS["generate_mimic"].func(Project(tmp_path / "proj"), opts, result, logging.getLogger("test"))
    assert result.status == "ok", result.errors
    progress = capsys.readouterr().err
    assert "1/3" in progress and "3/3" in progress and "配信クライアント" in progress
    (src_name, src_extra, src_timeout), *rest = calls
    assert src_name == "mimic_source" and src_timeout is None
    assert src_extra[-4:] == ["--livestream", "1", "--public-ip", "203.0.113.5"]
    assert [n for n, _, _ in rest] == ["mimic_generate", "collect_dataset"]
    assert all("--livestream" not in extra and timeout == 60.0 for _, extra, timeout in rest)
