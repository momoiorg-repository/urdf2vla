"""V2.1 のグリッパの規則（ロボット名で分けない）: 手首の roll を指から外す、mimic なしの直動の指ごとに開く側を決める。"""

from urdf2vla.skills.robot import _gripper_config
from urdf2vla.urdf import analysis as A
from urdf2vla.urdf.parser import parse_urdf

INERTIAL = '<inertial><mass value="0.1"/><origin xyz="0 0 0"/><inertia ixx="1" iyy="1" izz="1" ixy="0" ixz="0" iyz="0"/></inertial>'


def _urdf(tmp_path, body: str):
    p = tmp_path / "r.urdf"
    p.write_text(f'<robot name="t">{body}</robot>')
    return parse_urdf(p)


def _link(name):
    return f'<link name="{name}">{INERTIAL}</link>'


def _arm(n=4):
    links = "".join(_link(f"l{i}") for i in range(n + 1))
    joints = "".join(
        f'<joint name="j{i}" type="revolute"><parent link="l{i - 1}"/><child link="l{i}"/><origin xyz="0 0 0.1"/><axis xyz="0 1 0"/>'
        f'<limit lower="-2" upper="2" effort="10" velocity="1"/></joint>' for i in range(1, n + 1))
    return links + joints


def test_wrist_roll_with_one_moving_jaw_is_not_a_finger(tmp_path):
    """動く顎が 1 つのグリッパ: 子 link の名前で候補になる手首の roll（軸が手先の向き）は腕の関節。"""
    body = _arm() + _link("gripper_link") + _link("jaw") + _link("tool")
    body += ('<joint name="wrist_roll" type="revolute"><parent link="l4"/><child link="gripper_link"/><origin xyz="0 0 0.1"/><axis xyz="0 0 1"/>'
             '<limit lower="-3" upper="3" effort="10" velocity="1"/></joint>'
             '<joint name="jaw_joint" type="revolute"><parent link="gripper_link"/><child link="jaw"/><origin xyz="0.02 0 0.03"/><axis xyz="0 1 0"/>'
             '<limit lower="-0.2" upper="1.7" effort="10" velocity="1"/></joint>'
             '<joint name="tool_joint" type="fixed"><parent link="gripper_link"/><child link="tool"/><origin xyz="0 0 0.1"/></joint>')
    m = _urdf(tmp_path, body)
    gs = A.find_grippers(m, A.articulation_root(m, A.root_link(m))[0])
    assert [g.joints for g in gs] == [["jaw_joint"]]
    assert gs[0].mount_link == "gripper_link"


def test_finger_joint_perpendicular_to_the_hand_stays_a_finger(tmp_path):
    """指の関節（軸が手先の向きと直交）は外さない。"""
    body = _arm() + _link("gripper_link") + _link("jaw") + _link("tip")
    body += ('<joint name="gripper_joint" type="revolute"><parent link="l4"/><child link="gripper_link"/><origin xyz="0 0 0.1"/><axis xyz="0 1 0"/>'
             '<limit lower="0" upper="1" effort="10" velocity="1"/></joint>'
             '<joint name="tip_joint" type="revolute"><parent link="gripper_link"/><child link="jaw"/><origin xyz="0 0 0.05"/><axis xyz="0 1 0"/>'
             '<limit lower="0" upper="1" effort="10" velocity="1"/></joint>'
             '<joint name="t" type="fixed"><parent link="jaw"/><child link="tip"/><origin xyz="0 0 0.05"/></joint>')
    m = _urdf(tmp_path, body)
    assert A.wrist_rolls(m, [m.joints["gripper_joint"], m.joints["tip_joint"]]) == set()


def test_independent_prismatic_fingers_open_away_from_each_other(tmp_path):
    """mimic なしの 2 本の直動の指で、片方の可動範囲が負（開くと負）のとき、指ごとに開く側を決める。"""
    body = _arm() + _link("hand") + _link("f1") + _link("f2")
    body += ('<joint name="h" type="fixed"><parent link="l4"/><child link="hand"/><origin xyz="0 0 0.1"/></joint>'
             '<joint name="finger1" type="prismatic"><parent link="hand"/><child link="f1"/><axis xyz="0 1 0"/><limit lower="0" upper="0.035" effort="10" velocity="1"/></joint>'
             '<joint name="finger2" type="prismatic"><parent link="hand"/><child link="f2"/><axis xyz="0 1 0"/><limit lower="-0.035" upper="0" effort="10" velocity="1"/></joint>')
    m = _urdf(tmp_path, body)
    g = A.find_grippers(m, A.articulation_root(m, A.root_link(m))[0])[0]
    gc = _gripper_config(m, g, 0, "main", "upper")
    assert gc.open == {"finger1": 0.035, "finger2": -0.035}
    assert gc.close == {"finger1": 0.0, "finger2": 0.0}


def test_mirrored_axes_keep_the_same_side(tmp_path):
    """軸が逆向きで可動範囲が同じ（両方 0〜0.04）なら、両方とも upper が開（V2 と同じ）。"""
    body = _arm() + _link("hand") + _link("f1") + _link("f2")
    body += ('<joint name="h" type="fixed"><parent link="l4"/><child link="hand"/><origin xyz="0 0 0.1"/></joint>'
             '<joint name="finger1" type="prismatic"><parent link="hand"/><child link="f1"/><axis xyz="0 1 0"/><limit lower="0" upper="0.04" effort="10" velocity="1"/></joint>'
             '<joint name="finger2" type="prismatic"><parent link="hand"/><child link="f2"/><axis xyz="0 -1 0"/><limit lower="0" upper="0.04" effort="10" velocity="1"/></joint>')
    m = _urdf(tmp_path, body)
    g = A.find_grippers(m, A.articulation_root(m, A.root_link(m))[0])[0]
    gc = _gripper_config(m, g, 0, "main", "upper")
    assert gc.open == {"finger1": 0.04, "finger2": 0.04}
