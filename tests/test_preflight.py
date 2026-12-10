"""Isaac Sim を起動する前の検査（preflight）。設定の違う追記は、Kit を起動する前に拒否する（起動には約 18 秒かかる）。"""

import hashlib
import json
import sys
from types import SimpleNamespace

import pytest

from urdf2vla.project import Project
from urdf2vla.result import SkillResult


def _configs(task_value: int):
    from urdf2vla.schema.vla import ActionSpec, Group, ImageSpec, StateSpec, VlaInterface

    groups = [Group(name="arm", kind="joint_position", joints=["a", "b"]), Group(name="gripper", kind="gripper_scalar", gripper="gripper")]
    vla = VlaInterface(control_hz=15.0, images=[ImageSpec(key="wrist", camera="wrist_cam", width=4, height=4)],
                       state=StateSpec(groups=groups), action=ActionSpec(groups=[g.model_copy() for g in groups]), language_instruction="pick")
    task = SimpleNamespace(render_fix=False, model_dump=lambda mode: {"objects": [{"key": "cube", "mass": task_value}]})
    return SimpleNamespace(robot=SimpleNamespace(robot_name="r"), vla=vla, task=task, cameras=SimpleNamespace(cameras=[]), teleop=object())


def _sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def _dataset(tmp_path, c):
    h5py = pytest.importorskip("h5py")
    from urdf2vla.sim.preflight import dataset_attrs

    (tmp_path / "project.yaml").write_text("name: t\n")
    (tmp_path / "datasets").mkdir()
    f = tmp_path / "datasets" / "demos.hdf5"
    with h5py.File(f, "w") as h5:
        d = h5.create_group("data")
        for k, v in dataset_attrs(c).items():
            d.attrs[k] = v
        d.create_group("demo_0")
    return f


def test_append_with_same_config_passes(tmp_path):
    from urdf2vla.sim.preflight import collect_append_check

    c = _configs(1)
    _dataset(tmp_path, c)
    r = SkillResult(skill="collect_dataset")
    assert collect_append_check(Project(tmp_path), SimpleNamespace(dataset="demos"), r, c) is True
    assert r.status != "error"


def test_append_with_changed_config_is_refused_and_file_unchanged(tmp_path):
    from urdf2vla.sim.preflight import collect_append_check

    f = _dataset(tmp_path, _configs(1))
    before = _sha(f)
    r = SkillResult(skill="collect_dataset")
    assert collect_append_check(Project(tmp_path), SimpleNamespace(dataset="demos"), r, _configs(70)) is False
    assert r.status == "error" and r.data["existing_demos"] == 1
    assert [m["key"] for m in r.data["append_mismatch"]] == ["task"]
    assert _sha(f) == before


def test_new_dataset_name_passes(tmp_path):
    from urdf2vla.sim.preflight import collect_append_check

    _dataset(tmp_path, _configs(1))
    r = SkillResult(skill="collect_dataset")
    assert collect_append_check(Project(tmp_path), SimpleNamespace(dataset="other"), r, _configs(70)) is True


def test_entry_stops_before_launching_the_simulator(tmp_path, monkeypatch):
    """entry は preflight が失敗したら、isaaclab を import せずに結果を書いて終わる。"""
    from urdf2vla.sim import entry, preflight

    (tmp_path / "project.yaml").write_text("name: t\n")
    (tmp_path / "logs").mkdir()

    def refuse(project, args, result):
        result.fail("refused")
        return False

    monkeypatch.setitem(preflight.CHECKS, "collect_dataset", refuse)
    monkeypatch.setattr(sys, "argv", ["entry", "collect_dataset", "--project", str(tmp_path), "--dataset", "demos"])
    monkeypatch.setitem(sys.modules, "isaaclab", None)  # import されたら ImportError になる

    def fake_exit(code):
        raise SystemExit(code)

    monkeypatch.setattr(entry.os, "_exit", fake_exit)
    with pytest.raises(SystemExit):
        entry.main()
    out = json.loads((tmp_path / "logs" / "latest_collect_dataset.json").read_text())
    assert out["status"] == "error" and out["data"]["stopped_before_simulator"] is True
