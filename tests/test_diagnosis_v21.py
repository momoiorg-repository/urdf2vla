"""診断: 工程を横断した根拠、区別する根拠による支持、確かめ方を先に出す規則、9 つの項目。"""

import json

import yaml

from urdf2vla.diagnosis import assemble, build_diagnosis, classify_motion
from urdf2vla.diagnosis_evidence import (
    collect_summary,
    edit_distance,
    nearest_names,
    override_drift,
)
from urdf2vla.project import Project
from urdf2vla.result import SkillResult

URDF = """<robot name="t">
  <link name="base"><inertial><mass value="1"/><origin xyz="0 0 0"/><inertia ixx="1" iyy="1" izz="1" ixy="0" ixz="0" iyz="0"/></inertial></link>
  <link name="hand"><inertial><mass value="1"/><origin xyz="0 0 0"/><inertia ixx="1" iyy="1" izz="1" ixy="0" ixz="0" iyz="0"/></inertial></link>
  <link name="left_finger"><inertial><mass value="0.1"/><origin xyz="0 0.01 0.02"/><inertia ixx="1" iyy="1" izz="1" ixy="0" ixz="0" iyz="0"/></inertial>{col}</link>
  <link name="right_finger"><inertial><mass value="0.1"/><origin xyz="0 -0.01 0.02"/><inertia ixx="1" iyy="1" izz="1" ixy="0" ixz="0" iyz="0"/></inertial>{col}</link>
  <joint name="hand_joint" type="fixed"><parent link="base"/><child link="hand"/></joint>
  <joint name="finger_l" type="prismatic"><parent link="hand"/><child link="left_finger"/><axis xyz="0 1 0"/><limit lower="0" upper="0.04" effort="20" velocity="1"/></joint>
  <joint name="finger_r" type="prismatic"><parent link="hand"/><child link="right_finger"/><axis xyz="0 -1 0"/><limit lower="0" upper="0.04" effort="20" velocity="1"/></joint>
</robot>
"""
COL = '<collision><geometry><box size="0.01 0.01 0.04"/></geometry></collision>'

ROBOT_CONFIG = {
    "grippers": [{"name": "main_gripper", "joints": ["finger_l", "finger_r"], "open": {"finger_l": 0.04, "finger_r": 0.04},
                  "close": {"finger_l": 0.0, "finger_r": 0.0}}],
    "actuators": [{"joints": ["finger_l", "finger_r"], "effort_limit": {"finger_l": 20.0, "finger_r": 20.0}}],
    "asset": {"solver_position_iterations": 32},
}


def _write(root, rel, data):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(data if isinstance(data, str) else yaml.safe_dump(data, allow_unicode=True))


def _grasp_project(tmp_path, mass=0.1, collision=True, overrides=None, prior_warnings=()):
    pj = {"name": "t", "robot": {"urdf": "robot.urdf"}}
    if overrides:
        pj["overrides"] = overrides
    _write(tmp_path, "project.yaml", pj)
    _write(tmp_path, "build/robot.urdf", URDF.format(col=COL if collision else ""))
    _write(tmp_path, "generated/robot_config.yaml", ROBOT_CONFIG)
    _write(tmp_path, "generated/task.yaml", {"objects": [{"key": "cube", "name": "red cube", "size": [0.045] * 3, "mass": mass}]})
    _write(tmp_path, "build/launch_report.yaml", {"checks": [
        {"name": "grasp_hold:main_gripper", "ok": False, "detail": {"object_offset_from_tcp_m": 0.46, "tolerance_m": 0.02}}]})
    if prior_warnings:
        _write(tmp_path, "logs/latest_configure_robot.json",
               SkillResult(skill="configure_robot", status="ok", warnings=list(prior_warnings)).model_dump_json())
    err = "検査 grasp_hold:main_gripper に失敗しました: {'object_offset_from_tcp_m': 0.46}"
    _write(tmp_path, "logs/latest_launch_sim.json", SkillResult(skill="launch_sim", status="error", errors=[err]).model_dump_json())
    return Project(tmp_path)


def _diag(p: Project, skill: str) -> dict:
    last = SkillResult.model_validate_json((p.root / "logs" / f"latest_{skill}.json").read_text())
    return build_diagnosis(p, skill, last, "", None, [])


def _check_shape(d: dict) -> None:
    ids = {o["id"] for o in d["observed"]}
    assert all(o["source"] for o in d["observed"])
    for c in d["candidates"]:
        assert set(c["supported_by"]) <= ids and set(c["against"]) <= ids
    # 9 つの項目
    for k in ("stage", "observed", "candidates", "unknown", "checks", "recommended_fix", "artifacts", "next_safe_action", "status"):
        assert k in d
    assert d["status"] in ("identified", "needs_check", "unknown")
    if d["recommended_fix"] is None:
        assert d["status"] != "identified"
    # 直し方は事実が支持する候補だけ（未確認の候補の直し方を、確かめる前に読ませない）
    assert all(c["fix"] == "" for c in d["candidates"] if c["support"] != "supported")
    # 推奨する修正は、支持された候補の修正だけ
    if d["recommended_fix"]:
        top = next(c for c in d["candidates"] if c["id"] == d["recommended_fix"]["candidate"])
        assert top["support"] == "supported" and top["fix"]


def _by_id(d, cid):
    return next(c for c in d["candidates"] if c["id"] == cid)


def test_heavy_object_is_found_from_physics(tmp_path):
    p = _grasp_project(tmp_path, mass=70.0, overrides={"task": {"objects": [{"key": "cube", "mass": 70.0}]}})
    _write(tmp_path, "generated/task.yaml", {"objects": [{"key": "cube", "name": "red cube", "size": [0.045] * 3, "mass": 70.0}]})
    d = _diag(p, "launch_sim")
    c = _by_id(d, "object_too_heavy_for_grip")
    assert c["support"] == "supported"
    budget = next(o for o in d["observed"] if o["id"] == c["supported_by"][0])
    assert budget["value"]["cube"]["mu_required"] > 1.0 and budget["kind"] == "computed"
    assert d["status"] == "identified" and d["recommended_fix"]["candidate"] == "object_too_heavy_for_grip"
    assert d["recommended_fix"]["rerun_from"] == "configure_task"  # 質量はユーザーが設定した値
    _check_shape(d)


def test_normal_grasp_record_recommends_nothing(tmp_path):
    """区別する根拠が無いとき（質量は普通、衝突形状あり、既定の設定）は、修正を勧めず確かめ方を出す。solver は修正にしない。"""
    d = _diag(_grasp_project(tmp_path), "launch_sim")
    assert not [c for c in d["candidates"] if c["support"] == "supported"]
    assert d["recommended_fix"] is None and d["status"] == "needs_check"
    assert d["checks"]
    solver = _by_id(d, "solver_iterations_low")
    assert solver["support"] == "unknown" and solver["fix"] == ""
    assert "solver" not in d["next_safe_action"]["action"].replace("（solver の反復回数など）", "")
    _check_shape(d)


def test_missing_finger_collision_links_the_earlier_warning(tmp_path):
    w = "arm 'main' の指の衝突形状が読めなかったため、把持点（TCP）は目安の値です（0.0984 m）。"
    d = _diag(_grasp_project(tmp_path, collision=False, prior_warnings=[w, "関係のない警告"]), "launch_sim")
    c = _by_id(d, "finger_collision_missing")
    assert c["support"] == "supported"
    linked = [o for o in d["observed"] if o["id"] in c["supported_by"] and o["source"].startswith("logs/latest_configure_robot.json")]
    assert linked and linked[0]["value"] == w
    assert not [o for o in d["observed"] if o["value"] == "関係のない警告"]
    assert d["recommended_fix"]["rerun_from"] == "inspect_robot" and d["recommended_fix"]["requires_user_confirmation"]
    _check_shape(d)


def test_collision_present_is_against(tmp_path):
    d = _diag(_grasp_project(tmp_path, collision=True), "launch_sim")
    assert _by_id(d, "finger_collision_missing")["support"] == "not_supported"


def test_classify_motion_separates_sign_from_reach():
    assert classify_motion({"commanded_m": 0.064, "moved_along_m": -0.06, "off_axis_m": 0.002}) == "reversed"
    assert classify_motion({"commanded_m": 0.064, "moved_along_m": 0.002, "off_axis_m": 0.06}) == "wrong_axis"
    assert classify_motion({"commanded_m": 0.064, "moved_along_m": 0.023, "off_axis_m": 0.031}) == "short"
    assert classify_motion({"commanded_m": 0.064, "moved_along_m": 0.06, "off_axis_m": 0.002}) == "ok"


def _ik_project(tmp_path, motions):
    _write(tmp_path, "project.yaml", {"name": "t", "robot": {"urdf": "robot.urdf"}})
    checks = [{"name": f"ik_direction:{k}", "ok": False, "detail": v} for k, v in motions.items()]
    _write(tmp_path, "build/teleop_report.yaml", {"checks": checks, "motions": motions})
    errs = [f"検査 {c['name']} に失敗しました: {c['detail']}" for c in checks]
    _write(tmp_path, "logs/latest_setup_teleoperation.json", SkillResult(skill="setup_teleoperation", status="error", errors=errs).model_dump_json())
    return Project(tmp_path)


def test_short_motion_on_every_axis_is_not_a_sign_error(tmp_path):
    p = _ik_project(tmp_path, {"main:+x": {"commanded_m": 0.064, "moved_along_m": 0.02, "off_axis_m": 0.01},
                               "main:+z": {"commanded_m": 0.064, "moved_along_m": 0.0, "off_axis_m": 0.001}})
    d = _diag(p, "setup_teleoperation")
    assert _by_id(d, "ik_sign_or_axis")["support"] == "not_supported"
    assert d["recommended_fix"] is None or d["recommended_fix"]["candidate"] != "ik_sign_or_axis"
    _check_shape(d)


def test_reversed_motion_supports_a_sign_error(tmp_path):
    p = _ik_project(tmp_path, {"main:-y": {"commanded_m": 0.064, "moved_along_m": -0.061, "off_axis_m": 0.002}})
    d = _diag(p, "setup_teleoperation")
    assert _by_id(d, "ik_sign_or_axis")["support"] == "supported"
    assert _by_id(d, "near_reach_limit")["support"] == "not_supported"
    _check_shape(d)


def test_override_not_regenerated_is_checked_first(tmp_path):
    """project.yaml に書いた値が generated に無い（configure_task を再実行していない）とき、他の候補より先に作り直しを示す。"""
    p = _grasp_project(tmp_path, mass=70.0, overrides={"task": {"render_fix": True, "objects": [{"key": "cube", "mass": 70.0}]}})
    _write(tmp_path, "generated/task.yaml", {"render_fix": False, "objects": [{"key": "cube", "name": "red cube", "size": [0.045] * 3, "mass": 70.0}]})
    drift = override_drift(__import__("urdf2vla.diagnosis", fromlist=["Ctx"]).Ctx(p, "launch_sim", None, ""))
    assert drift == [{"key": "task.render_fix", "override": True, "generated": False, "file": "generated/task.yaml"}]
    d = _diag(p, "launch_sim")
    assert d["candidates"][0]["id"] == "generated_config_stale"
    assert d["status"] == "needs_check" and d["recommended_fix"]["candidate"] == "generated_config_stale"
    assert d["next_safe_action"]["rerun_from"] == "configure_task"
    _check_shape(d)


def test_regenerated_override_is_not_flagged(tmp_path):
    p = _grasp_project(tmp_path, overrides={"task": {"objects": [{"key": "cube", "mass": 0.1}]}})
    d = _diag(p, "launch_sim")
    assert not [c for c in d["candidates"] if c["id"] == "generated_config_stale"]


def test_two_supported_causes_give_no_fix(tmp_path):
    """支持された候補が 2 つ以上なら、どれかを推奨しない（確かめ方を先に）。"""
    from urdf2vla.diagnosis import Ctx, Facts, _cand

    p = _grasp_project(tmp_path)
    facts = Facts()
    f = facts.add("x", 1, "build/launch_report.yaml: checks")
    cands = [_cand("a", "A", "supported", [f], fix="直す A", rerun_from="configure_robot"),
             _cand("b", "B", "supported", [f], fix="直す B", rerun_from="configure_task")]
    d = assemble(Ctx(p, "launch_sim", None, ""), "launch_sim", None, [], ["k"], facts, cands)
    assert d["recommended_fix"] is None and d["status"] == "needs_check"
    assert {c["candidate"] for c in d["checks"]} == {"a", "b"}


def test_undefined_link_name_points_to_the_nearest_name(tmp_path):
    _write(tmp_path, "project.yaml", {"name": "t", "robot": {"urdf": "robot.urdf"}})
    _write(tmp_path, "robot.urdf", URDF.format(col=COL))
    err = "関節 finger_l が存在しない link 'left_fingr' を参照しています"
    _write(tmp_path, "logs/latest_inspect_robot.json", SkillResult(skill="inspect_robot", status="error", errors=[err]).model_dump_json())
    d = _diag(Project(tmp_path), "inspect_robot")
    assert d["failure_kind"] == "inspect_robot.undefined_reference"
    c = _by_id(d, "urdf_reference_typo")
    fact = next(o for o in d["observed"] if o["id"] in c["supported_by"])
    assert fact["value"]["left_fingr"][0]["name"] == "left_finger"
    _check_shape(d)


def test_nearest_names_limits_distance():
    assert edit_distance("panda_link_8", "panda_link8") == 1
    assert nearest_names("abc", ["xyz", "abd"]) == [{"name": "abd", "distance": 1}]
    assert nearest_names("abc", ["xyz"]) == []


def test_convert_non_finite_and_future_format(tmp_path):
    _write(tmp_path, "project.yaml", {"name": "t", "robot": {"urdf": "robot.urdf"}})
    probs = [{"demo": "demo_3", "problem": "non_finite", "key": "obs/state", "expected": "有限の値", "actual": "2 個（最初は [17, 2] = nan）"}]
    r = SkillResult(skill="convert_dataset", status="error", errors=["datasets/d.hdf5 の 1 個のデモが…（non_finite）。"],
                    data={"dataset_problems": probs, "dataset_problem_count": 1, "affected_demos": ["demo_3"]})
    _write(tmp_path, "logs/latest_convert_dataset.json", r.model_dump_json())
    d = _diag(Project(tmp_path), "convert_dataset")
    assert d["failure_kind"] == "convert_dataset.non_finite_values"
    assert _by_id(d, "dataset_non_finite")["support"] == "supported"
    _check_shape(d)

    r = SkillResult(skill="convert_dataset", status="error", errors=["この HDF5 の形式（3）はこの版では読めません。"],
                    data={"dataset_format": 3, "supported_formats": [2]})
    _write(tmp_path, "logs/latest_convert_dataset.json", r.model_dump_json())
    d = _diag(Project(tmp_path), "convert_dataset")
    assert d["failure_kind"] == "convert_dataset.format_version"
    assert "新しい" in _by_id(d, "dataset_format_unsupported")["cause"]
    _check_shape(d)


def test_collect_summary_counts_where_episodes_stop():
    eps = [{"outcome": "timeout", "scripted_phase": 4, "object_lift_m": 0.2, "object_to_target_m": 0.28}] * 3
    eps += [{"outcome": "timeout", "scripted_phase": 1, "object_lift_m": 0.0, "object_to_target_m": 0.5}]
    s = collect_summary({"saved": 0, "episodes": eps})
    assert s["carried_lifted_object"] == 3 and s["stopped_at_phase"]["4: 置き場所の真上へ"] == 3


def test_artifacts_effect_warns_about_old_data(tmp_path):
    p = _grasp_project(tmp_path, collision=False)
    (tmp_path / "datasets").mkdir()
    (tmp_path / "datasets" / "demos.hdf5").write_bytes(b"")
    d = _diag(p, "launch_sim")
    assert "demos.hdf5" in d["artifacts"]["data"] and "別の --dataset" in d["artifacts"]["data"]
    assert "generated/robot_config.yaml" in d["artifacts"]["regenerates"]


def test_diagnosis_is_deterministic(tmp_path):
    p = _grasp_project(tmp_path, mass=70.0)
    assert json.dumps(_diag(p, "launch_sim"), sort_keys=True) == json.dumps(_diag(p, "launch_sim"), sort_keys=True)


def test_status_and_skills_warn_about_stale_generated(tmp_path):
    import subprocess
    import sys

    from urdf2vla.diagnosis_evidence import stale_warnings

    p = _grasp_project(tmp_path, overrides={"task": {"render_fix": True}})
    _write(tmp_path, "generated/task.yaml", {"render_fix": False, "objects": []})
    w = stale_warnings(p, "launch_sim")
    assert len(w) == 1 and "configure_task" in w[0] and "render_fix" in w[0]
    assert stale_warnings(p, "configure_task") == []  # その工程自身が作り直す
    assert stale_warnings(p, "configure_robot") == []  # まだ使わない
    out = subprocess.run([sys.executable, "-c", "import sys; from urdf2vla.cli import main; sys.exit(main())", "status", "--project", str(tmp_path)],
                         capture_output=True, text=True, check=False)
    status = json.loads(out.stdout)
    assert status["stale"] == stale_warnings(p)
    # launch_sim まで済んでいても、次は先の工程ではなく、古い生成物を作り直す工程
    done = ["inspect_robot", "configure_robot", "configure_task", "configure_camera", "import_robot", "launch_sim"]
    (tmp_path / "state.json").write_text(json.dumps({k: {"status": "ok"} for k in done}))
    out = subprocess.run([sys.executable, "-c", "import sys; from urdf2vla.cli import main; sys.exit(main())", "status", "--project", str(tmp_path)],
                         capture_output=True, text=True, check=False)
    assert json.loads(out.stdout)["next"] == ["configure_task"]


def test_collect_frozen_camera_uses_launch_evidence(tmp_path):
    _write(tmp_path, "project.yaml", {"name": "t", "robot": {"urdf": "robot.urdf"}})
    _write(tmp_path, "generated/task.yaml", {"render_fix": False, "objects": []})
    _write(tmp_path, "build/launch_report.yaml", {"checks": [{"name": "camera_alive:wrist", "ok": True}, {"name": "camera_alive:left", "ok": True}]})
    _write(tmp_path, "build/collect_report.yaml", {"saved": 2, "episodes": [], "checks": [{"name": "camera_frames_updated", "ok": False, "detail": {"frozen_frames": 40}}]})
    err = "カメラ画像が更新されていない step が 40 回ありました（腕は動いていた）。このまま学習すると画像を使えないモデルになります。"
    _write(tmp_path, "logs/latest_collect_dataset.json", SkillResult(skill="collect_dataset", status="error", errors=[err]).model_dump_json())
    d = _diag(Project(tmp_path), "collect_dataset")
    assert d["failure_kind"] == "collect_dataset.camera_frozen"
    assert _by_id(d, "render_not_updated")["support"] == "supported"
    assert _by_id(d, "camera_source")["support"] == "not_supported"
    assert d["recommended_fix"]["rerun_from"] == "configure_task"
    _check_shape(d)


def test_cli_withholds_setting_changes_from_log_patterns(tmp_path):
    """ログの文言の一致（findings）は、設定を変える対処を出さない（環境の対処 = auto_fix は残す）。"""
    import json
    import subprocess
    import sys

    import pytest
    import yaml

    (tmp_path / "logs").mkdir()
    (tmp_path / "project.yaml").write_text(yaml.safe_dump({"name": "t", "robot": {"urdf": "r.urdf"}}))
    (tmp_path / "state.json").write_text(json.dumps({"launch_sim": {"status": "error"}}))
    (tmp_path / "logs" / "launch_sim.log").write_text("check camera_alive: FAIL\nfrozen_steps': 3\nNo such container: x\n")
    (tmp_path / "logs" / "latest_launch_sim.json").write_text(json.dumps(
        {"skill": "launch_sim", "status": "error", "errors": ["何かが失敗しました"], "log": "logs/launch_sim.log"}))
    out = subprocess.run([sys.executable, "-c", "import sys; from urdf2vla.cli import main; sys.exit(main())", "diagnose", "--project", str(tmp_path)],
                         capture_output=True, text=True, check=False)
    if not out.stdout.strip():
        pytest.skip(f"CLI を実行できません: {out.stderr[-300:]}")
    fs = {f["id"]: f for f in json.loads(out.stdout)["data"]["findings"]}
    assert fs["camera_frozen"]["fix"] == "" and fs["camera_frozen"]["fix_withheld"]
    assert fs["container_down"]["fix"]


def test_answer_resumes_where_the_answer_is_applied(tmp_path):
    """初期姿勢の質問（import_robot）への回答は configure_robot が取り込む。answer の next はそこを示す（import_robot ではない）。"""
    import json

    import yaml

    from urdf2vla.project import Project

    (tmp_path / "logs").mkdir()
    (tmp_path / "project.yaml").write_text(yaml.safe_dump({"name": "t", "robot": {"urdf": "r.urdf"}}))
    (tmp_path / "state.json").write_text(json.dumps({"configure_robot": {"status": "ok"}, "import_robot": {"status": "needs_input"}}))
    (tmp_path / "logs" / "latest_import_robot.json").write_text(json.dumps(
        {"skill": "import_robot", "status": "needs_input", "questions": [{"key": "robot.default_pose", "prompt": "p"}], "next": ["configure_robot"]}))
    p = Project(tmp_path)
    assert p.resume_after_answer({"robot.default_pose": "suggested"}) == ["configure_robot"]
    assert p.resume_after_answer({"something.else": 1}) == []


def test_solver_fix_reruns_from_configure_robot(tmp_path):
    """overrides.robot は configure_robot が generated/robot_config.yaml に入れるので、solver の直し方は configure_robot から。"""
    from urdf2vla.diagnosis import _pipeline_index  # noqa: F401  (import check)
    import re
    from pathlib import Path

    src = (Path(__file__).parents[1] / "src/urdf2vla/diagnosis.py").read_text()
    block = src[src.index('"solver_iterations_low"'): src.index("cands.append(solver)")]
    assert re.findall(r'rerun_from="(\w+)"', block) == ["configure_robot", "configure_robot"]


def test_missing_format_attribute_is_not_identified_as_old_data(tmp_path):
    """属性の消えた HDF5（以前は「古い版、記録し直す」を確認なしで推奨した）: 版を決めず、確かめ方だけを出す。
    convert の実際の結果（_open_source）から診断する（エラー文の正規表現で古い版の候補に戻らないことも見る）。"""
    import pytest

    h5py = pytest.importorskip("h5py")
    import numpy as np

    from urdf2vla.gr00t.convert import _open_source

    _write(tmp_path, "project.yaml", {"name": "t", "robot": {"urdf": "robot.urdf"}})
    _write(tmp_path, "build/collect_report.yaml", {"dataset": "datasets/demos.hdf5", "saved": 2})
    f = tmp_path / "datasets" / "demos.hdf5"
    f.parent.mkdir(parents=True)
    with h5py.File(f, "w") as h5:
        for i in range(2):
            h5.create_group(f"data/demo_{i}")["actions"] = np.zeros((3, 3), np.float32)
    r = SkillResult(skill="convert_dataset")
    with h5py.File(f, "r") as h5:
        _open_source(Project(tmp_path), f, h5, r)
    _write(tmp_path, "logs/latest_convert_dataset.json", r.model_dump_json())
    d = _diag(Project(tmp_path), "convert_dataset")
    assert d["failure_kind"] == "convert_dataset.format_attribute_missing"
    assert d["status"] == "needs_check" and d["recommended_fix"] is None
    assert {c["candidate"] for c in d["checks"]} == {"old_dataset_format", "dataset_attributes_removed"}
    assert all(c["support"] == "unknown" and not c["fix"] for c in d["candidates"])
    assert d["next_safe_action"]["action"].startswith("直さずに確かめる")
    _check_shape(d)


def test_fixes_that_record_again_always_ask_the_user(tmp_path):
    """記録し直す直し方（rerun_from が collect_dataset・generate_mimic）は、支持が十分でも確認の要る印にする。"""
    _write(tmp_path, "project.yaml", {"name": "t", "robot": {"urdf": "robot.urdf"}})
    probs = [{"demo": "demo_3", "problem": "non_finite", "key": "obs/state", "expected": "有限の値", "actual": "2 個"}]
    r = SkillResult(skill="convert_dataset", status="error", errors=["datasets/d.hdf5 の 1 個のデモが…（non_finite）。"],
                    data={"dataset_problems": probs, "dataset_problem_count": 1, "affected_demos": ["demo_3"]})
    _write(tmp_path, "logs/latest_convert_dataset.json", r.model_dump_json())
    d = _diag(Project(tmp_path), "convert_dataset")
    assert d["status"] == "identified" and d["recommended_fix"]["rerun_from"] == "collect_dataset"
    assert d["recommended_fix"]["requires_user_confirmation"] is True
    assert d["next_safe_action"]["action"].startswith("ユーザに確認してから直す")
    assert _by_id(d, "dataset_non_finite")["fix_requires_user"] is True


def test_mimic_needs_one_object_and_a_container(tmp_path):
    # 第3回の練習で起きた: 既定の 4 つの物体のまま record_source_demos を実行した。エラー文の直し方と診断が一致する
    _write(tmp_path, "project.yaml", {"name": "t", "robot": {"urdf": "robot.urdf"}})
    _write(tmp_path, "generated/task.yaml", {"objects": [{"key": k} for k in ("apple", "lime", "pear", "color_cube")],
                                             "target": {"key": "klt_bin", "asset": "https://example/klt.usd", "pos": [0.6, -0.15]}})
    err = "Mimic は物体 1 つと容器のタスクで使います。project.yaml の task.objects を 1 つ（例: [color_cube]）にし、configure_task からやり直してください。"
    _write(tmp_path, "logs/latest_record_source_demos.json", SkillResult(skill="record_source_demos", status="error", errors=[err]).model_dump_json())
    d = _diag(Project(tmp_path), "record_source_demos")
    _check_shape(d)
    assert d["failure_kind"] == "mimic.task_not_one_object_container" and d["status"] == "identified"
    fix = d["recommended_fix"]
    assert fix["rerun_from"] == "configure_task" and fix["requires_user_confirmation"] and "task.objects" in fix["change"]
    assert "task.container" not in fix["change"]  # 置き場所は容器なので変えない
    # 直した後は configure_task から、元のデモの記録まで順に
    assert d["next_safe_action"]["then_rerun"] == ["configure_camera", "import_robot", "launch_sim", "configure_vla_interface",
                                                   "setup_teleoperation", "record_source_demos"]
    # 置き場所が円（容器でない）なら、それも直す
    _write(tmp_path, "generated/task.yaml", {"objects": [{"key": "color_cube"}], "target": {"key": "disc", "pos": [0.6, -0.15]}})
    fix = _diag(Project(tmp_path), "record_source_demos")["recommended_fix"]
    assert "task.container" in fix["change"] and "task.objects" not in fix["change"]


def test_status_sees_a_new_object_choice_before_configure_task(tmp_path):
    # 第3回の練習: task.objects を 4 つから 1 つにしたが configure_task を再実行していない。status は configure_task に戻す
    import subprocess
    import sys

    from urdf2vla.diagnosis_evidence import stale_warnings

    _write(tmp_path, "project.yaml", {"name": "t", "robot": {"urdf": "robot.urdf"}, "task": {"objects": ["color_cube"], "container": "klt_bin"}})
    _write(tmp_path, "generated/task.yaml", {"objects": [{"key": k} for k in ("apple", "lime", "pear", "color_cube")], "target": {"key": "klt_bin"}})
    done = ["inspect_robot", "configure_robot", "configure_task", "configure_camera", "import_robot", "launch_sim", "configure_vla_interface", "setup_teleoperation"]
    (tmp_path / "state.json").write_text(json.dumps({k: {"status": "ok"} for k in done}))
    w = stale_warnings(Project(tmp_path))
    assert len(w) == 1 and "task.objects" in w[0] and "overrides" not in w[0] and "configure_task" in w[0]
    out = subprocess.run([sys.executable, "-c", "import sys; from urdf2vla.cli import main; sys.exit(main())", "status", "--project", str(tmp_path)],
                         capture_output=True, text=True, check=False)
    assert json.loads(out.stdout)["next"] == ["configure_task"]
    # 置き場所を変えたときも
    _write(tmp_path, "generated/task.yaml", {"objects": [{"key": "color_cube"}], "target": {"key": "disc"}})
    assert ["task.container" in x for x in stale_warnings(Project(tmp_path))] == [True]
    # configure_task が開きに入らない物体を除いた（選んだものより少ない）のは、古い生成物ではない
    _write(tmp_path, "project.yaml", {"name": "t", "robot": {"urdf": "robot.urdf"}, "task": {"objects": ["apple", "color_cube"]}})
    _write(tmp_path, "generated/task.yaml", {"objects": [{"key": "color_cube"}], "target": {"key": "klt_bin"}})
    assert stale_warnings(Project(tmp_path)) == []


def test_mimic_error_after_choosing_one_object_but_not_regenerating(tmp_path):
    # project.yaml ではもう物体 1 つ。configure_task を再実行していないだけなら、設定は変えずに configure_task から
    _write(tmp_path, "project.yaml", {"name": "t", "robot": {"urdf": "robot.urdf"}, "task": {"objects": ["color_cube"], "container": "klt_bin"}})
    _write(tmp_path, "generated/task.yaml", {"objects": [{"key": k} for k in ("apple", "lime", "pear", "color_cube")],
                                             "target": {"key": "klt_bin", "asset": "https://example/klt.usd", "pos": [0.6, -0.15]}})
    err = "Mimic は物体 1 つと容器のタスクで使います。project.yaml の task.objects を 1 つ（例: [color_cube]。いまは 4 つ）にし、configure_task からやり直してください。"
    _write(tmp_path, "logs/latest_record_source_demos.json", SkillResult(skill="record_source_demos", status="error", errors=[err]).model_dump_json())
    d = _diag(Project(tmp_path), "record_source_demos")
    _check_shape(d)
    assert d["candidates"][0]["id"] == "generated_config_stale" and d["status"] == "needs_check"
    assert d["recommended_fix"]["rerun_from"] == "configure_task" and "設定は変えずに" in d["recommended_fix"]["change"]
    mimic = next(c for c in d["candidates"] if c["id"] == "mimic_task_not_one_object_container")
    assert mimic["support"] == "not_supported" and mimic["fix"] == ""
