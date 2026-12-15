"""urdf2vla xacro: ROS がなくても $(find pkg) を記述のリポジトリの package.xml から解決して展開する。
展開した URDF を記述のリポジトリの外（projects/<名前>/robot/）に置いても、package:// のメッシュが見つかる。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("xacro")

MACRO = """<?xml version="1.0"?>
<robot xmlns:xacro="http://wiki.ros.org/xacro">
  <xacro:macro name="arm" params="parent prefix:=''">
    <link name="${prefix}base_link">
      <visual><geometry><mesh filename="package://my_arm_description/meshes/base.stl"/></geometry></visual>
    </link>
    <joint name="${prefix}base_joint" type="fixed"><parent link="${parent}"/><child link="${prefix}base_link"/></joint>
  </xacro:macro>
</robot>
"""
TOP = """<?xml version="1.0"?>
<robot name="my_arm" xmlns:xacro="http://wiki.ros.org/xacro">
  <xacro:arg name="prefix" default=""/>
  <xacro:include filename="$(find my_arm_description)/urdf/arm_macro.xacro"/>
  <link name="world"/>
  <xacro:arm parent="world" prefix="$(arg prefix)"/>
</robot>
"""


def _description(root: Path) -> Path:
    """ROS のパッケージの形の記述のリポジトリ（git clone したもの）を作る。"""
    pkg = root / "my_robot_description_repo" / "my_arm_description"
    (pkg / "urdf").mkdir(parents=True)
    (pkg / "robot").mkdir()
    (pkg / "meshes").mkdir()
    (pkg.parent / ".git").mkdir()
    (pkg / "package.xml").write_text("<package format='3'><name>my_arm_description</name></package>")
    (pkg / "urdf" / "arm_macro.xacro").write_text(MACRO)
    (pkg / "robot" / "my_arm.urdf.xacro").write_text(TOP)
    (pkg / "meshes" / "base.stl").write_text("solid x\nendsolid x\n")
    return pkg


def _run(capsys, *argv) -> tuple[int, dict]:
    from urdf2vla.cli import main

    rc = main(list(argv))
    return rc, json.loads(capsys.readouterr().out)


def test_xacro_resolves_find_without_ros(tmp_path, capsys):
    robot = tmp_path / "projects" / "my_arm" / "robot"
    pkg = _description(robot)
    out = robot / "my_arm.urdf"
    rc, r = _run(capsys, "xacro", str(pkg / "robot" / "my_arm.urdf.xacro"), "prefix:=a_", "-o", str(out))
    assert rc == 0 and r["status"] == "ok" and r["next"] == ["init"]
    assert r["data"]["packages"] == {"my_arm_description": str(pkg.resolve())}
    text = out.read_text()
    assert 'link name="a_base_link"' in text and "package://my_arm_description/meshes/base.stl" in text


def test_xacro_default_output_is_next_to_the_file(tmp_path, capsys):
    pkg = _description(tmp_path)
    rc, r = _run(capsys, "xacro", str(pkg / "robot" / "my_arm.urdf.xacro"))
    assert rc == 0 and Path(r["outputs"]["urdf"]) == pkg / "robot" / "my_arm.urdf"


def test_xacro_names_the_missing_package(tmp_path, capsys):
    pkg = _description(tmp_path)
    (pkg / "package.xml").write_text("<package format='3'><name>other_name</name></package>")
    rc, r = _run(capsys, "xacro", str(pkg / "robot" / "my_arm.urdf.xacro"))
    assert rc == 1 and r["status"] == "error"
    assert "my_arm_description" in r["errors"][0] and "--package-path" in r["errors"][0]


def test_xacro_rejects_args_without_assignment(tmp_path, capsys):
    pkg = _description(tmp_path)
    rc, r = _run(capsys, "xacro", str(pkg / "robot" / "my_arm.urdf.xacro"), "prefix=a_")
    assert rc == 1 and "name:=value" in r["errors"][0]


def test_init_with_a_xacro_points_to_urdf2vla_xacro(tmp_path, capsys):
    pkg = _description(tmp_path)
    rc, r = _run(capsys, "init", str(tmp_path / "proj"), "--urdf", str(pkg / "robot" / "my_arm.urdf.xacro"))
    assert rc == 1 and "urdf2vla xacro" in r["errors"][0]
    assert not (tmp_path / "proj" / "project.yaml").exists()


def test_meshes_of_a_description_cloned_under_the_urdf_folder(tmp_path):
    # projects/<名前>/robot/<記述のリポジトリ>/<パッケージ>/meshes と projects/<名前>/robot/<名前>.urdf
    from urdf2vla.urdf.normalize import resolve_mesh

    robot = tmp_path / "projects" / "my_arm" / "robot"
    pkg = _description(robot)
    found = resolve_mesh("package://my_arm_description/meshes/base.stl", robot, None, [])
    assert found == str(pkg / "meshes" / "base.stl")
    assert resolve_mesh("package://no_such_package/meshes/base.stl", robot, None, []) is None
