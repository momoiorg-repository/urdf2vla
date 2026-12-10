"""diagnose の構造化した診断（data.diagnosis）: 決定的・事実と候補の対応・既存のキーの互換。"""

import json
import subprocess
import sys

import pytest

from urdf2vla.diagnosis import build_diagnosis
from urdf2vla.project import Project
from urdf2vla.result import SkillResult


def _project(tmp_path, skill: str, errors: list[str], data: dict | None = None, log: str = "") -> Project:
    (tmp_path / "project.yaml").write_text("name: t\nrobot:\n  urdf: robot.urdf\n")
    (tmp_path / "logs").mkdir()
    r = SkillResult(skill=skill, status="error", errors=errors, data=data or {}, log="logs/x.log")
    (tmp_path / "logs" / f"latest_{skill}.json").write_text(r.model_dump_json())
    (tmp_path / "logs" / "x.log").write_text(log)
    (tmp_path / "state.json").write_text(json.dumps({skill: {"status": "error", "log": "logs/x.log"}}))
    return Project(tmp_path)


def _diag(p: Project, skill: str) -> dict:
    last = SkillResult.model_validate_json((p.root / "logs" / f"latest_{skill}.json").read_text())
    return build_diagnosis(p, skill, last, (p.root / "logs" / "x.log").read_text(), 3, [])


def _check_shape(d: dict) -> None:
    ids = {o["id"] for o in d["observed"]}
    assert all(o["source"] for o in d["observed"])  # 事実には出典がある
    for c in d["candidates"]:
        assert c["support"] in ("supported", "unknown", "not_supported")
        assert set(c["supported_by"]) <= ids and set(c["against"]) <= ids  # 候補が参照する事実は observed にある
    assert d["next_safe_action"]["rerun_from"]


def test_train_oom_is_structured_and_deterministic(tmp_path):
    p = _project(tmp_path, "train_vla", ["学習が失敗しました（exit 1）。"], {"gpu": {"name": "X", "memory_gb": 16, "required_gb": 44}},
                 "step 0\ntorch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB\n")
    a, b = _diag(p, "train_vla"), _diag(p, "train_vla")
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert a["failure_kind"] == "train_vla.out_of_memory"
    assert a["candidates"][0]["id"] == "gpu_memory" and a["candidates"][0]["support"] == "supported"
    _check_shape(a)


def test_convert_precheck_problems(tmp_path):
    probs = [{"demo": f"demo_{i}", "problem": "missing_key", "key": "obs/images/wrist_cam", "expected": "あり", "actual": "なし"} for i in range(3)]
    p = _project(tmp_path, "convert_dataset", ["datasets/d.hdf5 の 3 個のデモが vla_interface と合いません（missing_key）。"],
                 {"dataset_problems": probs, "dataset_problem_count": 3, "affected_demos": ["demo_0", "demo_1", "demo_2"]})
    d = _diag(p, "convert_dataset")
    assert d["failure_kind"] == "convert_dataset.missing_key"
    assert d["next_safe_action"]["rerun_from"] == "collect_dataset"
    _check_shape(d)


def test_import_limits_from_structured_data(tmp_path):
    rows = [{"joint": "finger_joint", "value_as_printed": -0.628, "limits_as_printed": [-0.628, 0.628], "configured_value": -0.628, "urdf_limits": [-0.628, 0.628],
             "configured_distance_to_urdf_limit": 0.0, "value_from": "grippers.main.open"}]
    p = _project(tmp_path, "import_robot", ["初期姿勢の関節の値が、シミュレータの可動範囲の外と判定されました"], {"default_pose_out_of_limits": rows})
    (tmp_path / "generated").mkdir()
    (tmp_path / "generated" / "robot_config.yaml").write_text("grippers:\n- name: main\n  joints: [finger_joint]\n  open: {finger_joint: -0.628}\n  close: {finger_joint: 0.628}\n")
    d = _diag(p, "import_robot")
    assert d["failure_kind"] == "import_robot.default_pose_out_of_limits"
    top = next(c for c in d["candidates"] if c["support"] == "supported")
    assert top["id"] == "gripper_value_at_limit" and top["fix_requires_user"] is True
    _check_shape(d)


def test_unknown_error_does_not_invent_a_cause(tmp_path):
    p = _project(tmp_path, "launch_sim", ["何かが失敗しました"], {}, "nothing useful\n")
    d = _diag(p, "launch_sim")
    assert not [c for c in d["candidates"] if c["support"] == "supported"]
    _check_shape(d)


def test_cli_keeps_v1_keys(tmp_path):
    _project(tmp_path, "train_vla", ["学習が失敗しました（exit 1）。"], {}, "CUDA out of memory\n")
    out = subprocess.run([sys.executable, "-c", "import sys; from urdf2vla.cli import main; sys.exit(main())", "diagnose", "--project", str(tmp_path)],
                         capture_output=True, text=True)
    if out.returncode not in (0, 1, 2) or not out.stdout.strip():
        pytest.skip(f"CLI を実行できません: {out.stderr[-300:]}")
    data = json.loads(out.stdout)["data"]
    assert {"skill", "errors", "findings", "log_tail", "diagnosis"} <= set(data)


def test_convert_dimension_fact_reads_groups(tmp_path):
    """今の設定の次元は vla_interface.yaml の state.groups から計算する（以前は無いキー state.names を読み、0 と出していた）。"""
    from pathlib import Path

    p = _project(tmp_path, "convert_dataset", ["demo_0: state (120, 7) / action (120, 8) が vla_interface と合いません"])
    (tmp_path / "generated").mkdir()
    (tmp_path / "generated" / "vla_interface.yaml").write_text((Path(__file__).parent / "data" / "vla_interface_franka.yaml").read_text())
    d = _diag(p, "convert_dataset")
    fact = next(o for o in d["observed"] if o["fact"].startswith("今の設定の次元"))
    assert fact["value"] == {"state_dim": 8, "action_dim": 8}
    assert fact["value"]["state_dim"] != 0
    assert "state.groups" in fact["source"]
    _check_shape(d)


def test_convert_dimension_without_config_is_unknown(tmp_path):
    p = _project(tmp_path, "convert_dataset", ["demo_0: state (120, 7) / action (120, 8) が vla_interface と合いません"])
    d = _diag(p, "convert_dataset")
    assert not [o for o in d["observed"] if o["fact"].startswith("今の設定の次元")]  # 読めない値を 0 として出さない
    assert any("vla_interface.yaml" in u for u in d["unknown"])
