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
