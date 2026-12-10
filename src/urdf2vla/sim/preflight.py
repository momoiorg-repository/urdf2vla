"""Isaac Sim を起動する前の検査（preflight）。torch・Isaac を import しない（sim/entry.py が Kit の起動より前に呼ぶ）。

失敗なら result.fail を設定して False を返す。entry はその結果を記録し、シミュレータを起動せずに終わる。
"""

from __future__ import annotations

import json

from urdf2vla.dataset_compat import DATASET_FORMAT, append_mismatch
from urdf2vla.project import Project
from urdf2vla.result import SkillResult


def dataset_attrs(c) -> dict:
    """collect_dataset が HDF5 の /data に書く、設定から決まる属性（追記の可否の比較に使う）。c は sim.common.load_configs の結果。"""
    return {
        "urdf2vla_format": DATASET_FORMAT,
        "robot_name": c.robot.robot_name,
        "fps": c.vla.control_hz,
        "render_fix": c.task.render_fix,
        "state_names": json.dumps(c.vla.state.names),
        "action_names": json.dumps(c.vla.action.names),
        "cameras": json.dumps({cam.name: cam.model_dump(mode="json") for cam in c.cameras.cameras}),
        "task": json.dumps(c.task.model_dump(mode="json")),
        "vla_interface": json.dumps(c.vla.model_dump(mode="json")),
    }


def collect_append_check(project: Project, args, result: SkillResult, c=None) -> bool:
    """同じ --dataset 名の HDF5 に、違う設定で記録したデモがあれば追記しない（設定の違うデモが 1 つのファイルに混ざるのを防ぐ）。"""
    from urdf2vla.sim.common import load_configs

    if c is None:
        c = load_configs(project)
    if c.vla is None or c.teleop is None:
        return True  # collect 本体が「先に configure_vla_interface・setup_teleoperation を」と止める
    path = project.root / "datasets" / f"{args.dataset}.hdf5"
    if not path.exists():
        return True
    import h5py

    with h5py.File(path, "r") as h5r:
        d = h5r.get("data")
        n_old = len([k for k in d.keys() if k.startswith("demo_")]) if d is not None else 0
        mism = append_mismatch(dict(d.attrs), dataset_attrs(c)) if n_old else []
    if not mism:
        return True
    result.data = {"append_mismatch": mism, "existing_demos": n_old, "dataset": project.rel(path)}
    result.fail(
        f"{project.rel(path)} には別の設定で記録したデモが {n_old} 個あります（違う属性: {', '.join(m['key'] for m in mism)}）。"
        "追記すると設定の違うデモが混ざるので、記録していません（ファイルは変えていません）。新しい設定で記録するなら別の名前（--dataset <新しい名前>）を使うか、"
        "古いファイルを別の場所へ移してください（違う項目は data.append_mismatch）。"
    )
    return False


def _collect(project: Project, args, result: SkillResult) -> bool:
    from urdf2vla.project import ProjectError

    try:
        return collect_append_check(project, args, result)
    except ProjectError:
        return True  # 設定が読めないことは collect 本体が同じ文で報告する


# 工程の名前 → Kit を起動する前に呼ぶ検査
CHECKS = {"collect_dataset": _collect}
