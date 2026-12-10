"""collect_dataset の追記の前の検査（既存の HDF5 の属性と今の設定）と、convert_dataset の事前検査。"""

import json

import pytest

from urdf2vla.dataset_compat import append_mismatch

VLA = {"state": {"names": ["j1", "j2", "g"]}, "action": {"names": ["j1", "j2", "g"]}, "images": [{"camera": "wrist_cam", "key": "wrist"}]}
CAMS = {"wrist_cam": {"name": "wrist_cam", "width": 224, "height": 224}}


def attrs(**kw):
    a = {"urdf2vla_format": 2, "robot_name": "r", "fps": 15.0, "render_fix": True, "state_names": json.dumps(["j1", "j2", "g"]),
         "action_names": json.dumps(["j1", "j2", "g"]), "cameras": json.dumps(CAMS), "task": json.dumps({"objects": ["cube"]}),
         "vla_interface": json.dumps(VLA)}  # fmt: skip
    a.update(kw)
    return a


def test_same_config_can_append():
    assert append_mismatch(attrs(), attrs()) == []


def test_numpy_scalar_and_float_are_equal():
    np = pytest.importorskip("numpy")
    assert append_mismatch(attrs(fps=np.float64(15.0), urdf2vla_format=np.int64(2)), attrs()) == []


def test_new_field_in_newer_schema_is_ignored():
    vla = dict(VLA, action_horizon=16)  # 版で増えた項目は比べない
    assert append_mismatch(attrs(), attrs(vla_interface=json.dumps(vla))) == []


def test_changed_interface_and_camera_are_reported():
    vla = dict(VLA, state={"names": ["j1", "j2", "j3", "g"]})
    cams = {"front_cam": CAMS["wrist_cam"] | {"name": "front_cam"}}
    out = append_mismatch(attrs(), attrs(vla_interface=json.dumps(vla), cameras=json.dumps(cams), render_fix=False))
    assert [m["key"] for m in out] == ["render_fix", "cameras", "vla_interface"]
    assert all(m["problem"] == "differs" for m in out)


def test_old_file_without_attrs_is_not_appended():
    old = attrs()
    del old["vla_interface"], old["task"]
    out = append_mismatch(old, attrs())
    assert {(m["key"], m["problem"]) for m in out} == {("vla_interface", "missing"), ("task", "missing")}


def test_convert_precheck_finds_missing_camera_and_frame_count(tmp_path):
    h5py = pytest.importorskip("h5py")
    np = pytest.importorskip("numpy")
    from urdf2vla.gr00t.convert import _precheck
    from urdf2vla.schema.vla import ActionSpec, Group, ImageSpec, StateSpec, VlaInterface

    groups = [Group(name="arm", kind="joint_position", joints=["a", "b"]), Group(name="gripper", kind="gripper_scalar", gripper="gripper")]
    vla = VlaInterface(control_hz=15.0, images=[ImageSpec(key="wrist", camera="wrist_cam", width=4, height=4)],
                       state=StateSpec(groups=groups), action=ActionSpec(groups=[g.model_copy() for g in groups]), language_instruction="pick")
    f = tmp_path / "d.hdf5"
    with h5py.File(f, "w") as h5:
        for i, (cam_T, with_cam, sdim) in enumerate(((10, True, 3), (9, True, 3), (10, False, 3), (10, True, 2))):
            g = h5.create_group(f"data/demo_{i}")
            g["obs/state"] = np.zeros((10, sdim), np.float32)
            g["actions"] = np.zeros((10, vla.action.dimension), np.float32)
            if with_cam:
                g["obs/images/wrist_cam"] = np.zeros((cam_T, 4, 4, 3), np.uint8)
    with h5py.File(f, "r") as h5:
        probs = _precheck(h5["data"], [f"demo_{i}" for i in range(4)], vla, ["wrist_cam"])
    assert {(p["demo"], p["problem"]) for p in probs} == {("demo_1", "frame_count"), ("demo_2", "missing_key"), ("demo_3", "state_dim")}


def _vla():
    from urdf2vla.schema.vla import ActionSpec, Group, ImageSpec, StateSpec, VlaInterface

    groups = [Group(name="arm", kind="joint_position", joints=["a", "b"]), Group(name="gripper", kind="gripper_scalar", gripper="gripper")]
    return VlaInterface(control_hz=15.0, images=[ImageSpec(key="wrist", camera="wrist_cam", width=4, height=4)],
                        state=StateSpec(groups=groups), action=ActionSpec(groups=[g.model_copy() for g in groups]), language_instruction="pick")


def _write(f, demos, fmt=2):
    import json as _json

    h5py = pytest.importorskip("h5py")
    with h5py.File(f, "w") as h5:
        d = h5.create_group("data")
        d.attrs["urdf2vla_format"] = fmt
        d.attrs["vla_interface"] = _json.dumps(_vla().model_dump(mode="json"))
        for i, kw in enumerate(demos):
            g = d.create_group(f"demo_{i}")
            for k, v in kw.items():
                g[k] = v


def _sha(f):
    import hashlib

    return hashlib.sha256(f.read_bytes()).hexdigest()


def test_convert_precheck_finds_non_finite_values_and_image_layout(tmp_path):
    """V1・V2 は NaN・Inf を見ずに変換した（旧 holdout の H10）。画像の形・型も見ていなかった。"""
    h5py = pytest.importorskip("h5py")
    np = pytest.importorskip("numpy")
    from urdf2vla.gr00t.convert import _precheck

    vla = _vla()
    ok = {"obs/state": np.zeros((5, 3), np.float32), "actions": np.zeros((5, 3), np.float32), "obs/images/wrist_cam": np.zeros((5, 4, 4, 3), np.uint8)}
    nan_state = dict(ok, **{"obs/state": np.zeros((5, 3), np.float32)})
    nan_state["obs/state"][2, 1] = np.nan
    inf_act = dict(ok, **{"actions": np.zeros((5, 3), np.float32)})
    inf_act["actions"][4, 0] = np.inf
    gray = dict(ok, **{"obs/images/wrist_cam": np.zeros((5, 4, 4), np.uint8)})
    floats = dict(ok, **{"obs/images/wrist_cam": np.zeros((5, 4, 4, 3), np.float32)})
    empty = {"obs/state": np.zeros((0, 3), np.float32), "actions": np.zeros((0, 3), np.float32), "obs/images/wrist_cam": np.zeros((0, 4, 4, 3), np.uint8)}
    f = tmp_path / "d.hdf5"
    _write(f, [ok, nan_state, inf_act, gray, floats, empty])
    before = _sha(f)
    with h5py.File(f, "r") as h5:
        probs = _precheck(h5["data"], [f"demo_{i}" for i in range(6)], vla, ["wrist_cam"])
    got = {(p["demo"], p["problem"], p["key"]) for p in probs}
    assert got == {("demo_1", "non_finite", "obs/state"), ("demo_2", "non_finite", "actions"), ("demo_3", "image_format", "obs/images/wrist_cam"),
                   ("demo_4", "image_format", "obs/images/wrist_cam"), ("demo_5", "empty", "actions")}
    first = next(p for p in probs if p["demo"] == "demo_1")
    assert "[2, 1]" in first["actual"]  # 最初の非有限値の位置（フレーム、列）
    assert _sha(f) == before  # 調べるだけで、データは変えない


def test_convert_rejects_unsupported_format_versions(tmp_path):
    """V1・V2 は形式の版 3 以上（新しい版の urdf2vla が書いた形式）をそのまま変換した（V1 の F12B）。"""
    h5py = pytest.importorskip("h5py")
    from urdf2vla.gr00t.convert import _open_source
    from urdf2vla.project import Project
    from urdf2vla.result import SkillResult

    (tmp_path / "project.yaml").write_text("name: t\n")
    for fmt, ok in ((1, False), (2, True), (3, False), (99, False)):
        f = tmp_path / f"v{fmt}.hdf5"
        _write(f, [], fmt=fmt)
        before = _sha(f)
        r = SkillResult(skill="convert_dataset")
        with h5py.File(f, "r") as h5:
            vla = _open_source(Project(tmp_path), f, h5, r)
        assert (vla is not None) is ok, fmt
        if not ok:
            assert r.status == "error" and r.data["dataset_format"] == fmt and r.data["supported_formats"] == [2]
        assert _sha(f) == before


def test_convert_does_not_call_a_file_without_format_attribute_old(tmp_path):
    """V2・V2.1 は /data の属性が消えたファイルを「Isaac Lab 2.x 版のデータ」と言い、記録し直すよう案内した。
    属性が無いだけでは、古い版の記録か、記録の後に属性が消えたかは分からない。版 1 を明示したファイルは今までどおり 2.x 版と言う。"""
    h5py = pytest.importorskip("h5py")
    import numpy as np

    from urdf2vla.gr00t.convert import _open_source
    from urdf2vla.project import Project
    from urdf2vla.result import SkillResult

    (tmp_path / "project.yaml").write_text("name: t\n")
    f = tmp_path / "noattr.hdf5"
    _write(f, [{"actions": np.zeros((3, 3), np.float32)}] * 2)
    with h5py.File(f, "a") as h5:
        for k in list(h5["data"].attrs):
            del h5["data"].attrs[k]
    before = _sha(f)
    r = SkillResult(skill="convert_dataset")
    with h5py.File(f, "r") as h5:
        assert _open_source(Project(tmp_path), f, h5, r) is None
    assert r.status == "error" and "2.x" not in r.errors[0] and "記録し直す前に" in r.errors[0]
    assert r.data["format_attribute_missing"] is True and r.data["dataset_format"] is None
    assert r.data["data_attrs"] == [] and r.data["demos_in_file"] == 2
    assert _sha(f) == before

    f1 = tmp_path / "v1.hdf5"
    _write(f1, [], fmt=1)
    r = SkillResult(skill="convert_dataset")
    with h5py.File(f1, "r") as h5:
        assert _open_source(Project(tmp_path), f1, h5, r) is None
    assert "2.x" in r.errors[0] and r.data["dataset_format"] == 1
