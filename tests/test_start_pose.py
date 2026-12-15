"""evaluate_vla の初期姿勢の確認: 評価の初期姿勢が checkpoint の学習データ（statistics.json の state の範囲）の外なら止める。"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from urdf2vla.gr00t.start_pose import check_start_pose, load_statistics
from urdf2vla.project import Project
from urdf2vla.skills.evaluate import _start_pose_mismatch, _start_pose_problem

# 公開の FANUC CRX-3iA のモデル（umegan/urdf2vla-crx3ia-gr00t-n1.7）の statistics.json の state の範囲
CRX_STATS = {
    "new_embodiment": {
        "state": {
            "main_arm": {
                "min": [-0.1598, 0.0161, -0.3935, -0.0155, -2.2212, -1.8746],
                "max": [0.7123, 0.5649, 1.2044, 0.0106, -0.9961, 0.5578],
            },
            "main_gripper": {"min": [0.4314], "max": [1.0]},
        }
    }
}
GROUPS = [
    {"name": "main_arm", "kind": "joint_position", "joints": ["J1", "J2", "J3", "J4", "J5", "J6"]},
    {"name": "main_gripper", "kind": "gripper_scalar", "joints": [], "gripper": "main_gripper"},
]
TRAINED = {"J1": 0.3208, "J2": 0.2001, "J3": 0.3074, "J4": -0.0, "J5": -1.6781, "J6": -0.3208, "finger_joint": 0.0}
ROTATED = {**TRAINED, "J6": 1.25}  # 2026-11-19 に RTX 5080 で IK が提案した姿勢（3/20）


def test_training_pose_passes():
    assert check_start_pose(CRX_STATS, GROUPS, TRAINED) == []


def test_rotated_wrist_is_caught():
    bad = check_start_pose(CRX_STATS, GROUPS, ROTATED)
    assert [b["joint"] for b in bad] == ["J6"]
    assert bad[0]["trained_max"] == 0.5578


def test_full_turn_is_still_a_different_input():
    # モデルが見るのは関節の値そのもの: 2π ずれた J6 は学習データにない
    assert [b["joint"] for b in check_start_pose(CRX_STATS, GROUPS, {**TRAINED, "J6": -0.3208 + 6.2832})] == ["J6"]


def test_small_settling_noise_passes():
    assert check_start_pose(CRX_STATS, GROUPS, {**TRAINED, "J4": 0.03}) == []


def test_unusable_statistics_are_skipped():
    assert check_start_pose({}, GROUPS, ROTATED) == []
    assert check_start_pose({"other_tag": CRX_STATS["new_embodiment"]}, GROUPS, ROTATED) == []
    short = {"new_embodiment": {"state": {"main_arm": {"min": [0.0], "max": [1.0]}}}}
    assert check_start_pose(short, GROUPS, ROTATED) == []


def _project(tmp_path: Path, pose: dict, stats: dict | None) -> tuple[Project, str]:
    root = tmp_path / "proj"
    (root / "generated").mkdir(parents=True)
    (root / "project.yaml").write_text("name: proj\nrobot: {urdf: robot.urdf}\n")
    (root / "generated" / "vla_interface.yaml").write_text(yaml.safe_dump({"state": {"groups": GROUPS}}))
    (root / "generated" / "robot_config.yaml").write_text(yaml.safe_dump({"default_pose": pose}))
    model = root / "training" / "hf_model"
    model.mkdir(parents=True)
    if stats is not None:
        (model / "statistics.json").write_text(json.dumps(stats))
    return Project(root), "training/hf_model"


def test_evaluate_stops_on_mismatch(tmp_path):
    project, model = _project(tmp_path, ROTATED, CRX_STATS)
    msg = _start_pose_mismatch(project, model)
    assert msg is not None and "J6 = 1.25" in msg and "--ignore-start-pose" in msg


def test_evaluate_passes_matching_pose(tmp_path):
    project, model = _project(tmp_path, TRAINED, CRX_STATS)
    assert _start_pose_mismatch(project, model) is None


def test_only_model_evaluation_is_checked(tmp_path):
    project, model = _project(tmp_path, ROTATED, CRX_STATS)
    assert _start_pose_problem(project, {"model": model}) is not None
    assert _start_pose_problem(project, {"model": model, "replay": True}) is None  # 記録の関節から始める
    assert _start_pose_problem(project, {"model": model, "droid": True}) is None  # DROID の embodiment
    assert _start_pose_problem(project, {"replay": True}) is None


def test_checkpoint_without_statistics_is_not_blocked(tmp_path):
    project, model = _project(tmp_path, ROTATED, None)
    assert load_statistics(project.root / model) is None
    assert _start_pose_mismatch(project, model) is None
