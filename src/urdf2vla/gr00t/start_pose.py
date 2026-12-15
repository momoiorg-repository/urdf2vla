"""学習済みモデルと、評価で使う初期姿勢が合っているか（GR00T の checkpoint の statistics.json で確かめる）。

GR00T の checkpoint は学習データの state の範囲（min / max）を statistics.json に持つ。学習データの各エピソードは
初期姿勢から始まるので、評価の初期姿勢の関節がこの範囲の外にあれば、学習とは違う姿勢から始めている。
例: FANUC CRX-3iA の公開モデルは J6 = -0.3208 から学習した（学習データの J6 は -1.87 〜 0.56）。J6 = 1.25 から評価すると
手先カメラの画像が 90° 回り、20 回中 3 回しか成功しない。

範囲の中なら合っているとは限らない（範囲の外なら確実に違う）。モデルが見るのは関節の値そのものなので、
1 回転（2π）ずれた値も違う姿勢として扱う。numpy を使わない（ホストの CLI が読む）。
"""

from __future__ import annotations

import json
from pathlib import Path

MARGIN = 0.05  # rad。記録の初めの落ち着きのぶれより大きく、取り違えた姿勢（CRX の J6 で 0.69 rad 外）よりずっと小さい
DOCS = "https://momoiorg-repository.github.io/urdf2vla/troubleshooting/#start-pose"


def load_statistics(model_dir: Path) -> dict | None:
    """checkpoint の statistics.json（なければ・読めなければ None）。"""
    p = Path(model_dir) / "statistics.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def check_start_pose(
    stats: dict, state_groups: list[dict], start_pose: dict[str, float], tag: str = "new_embodiment", margin: float = MARGIN,
) -> list[dict]:  # fmt: skip
    """学習データの state の範囲の外にある初期姿勢の関節を返す（[] なら範囲の中、または確かめられない）。

    state_groups: vla_interface の state.groups（joint_position のものだけを見る。グリッパは正規化した値なので見ない）。
    start_pose: 関節名 → 評価の初期姿勢の値 [rad]。"""
    emb = (stats or {}).get(tag) or {}
    out = []
    for g in state_groups:
        if g.get("kind") != "joint_position":
            continue
        s = (emb.get("state") or {}).get(g["name"]) or {}
        lo, hi = s.get("min"), s.get("max")
        joints = g.get("joints") or []
        if not isinstance(lo, list) or not isinstance(hi, list) or len(lo) != len(joints) or len(hi) != len(joints):
            continue
        for j, a, b in zip(joints, lo, hi):
            if j not in start_pose:
                continue
            v = float(start_pose[j])
            if not float(a) - margin <= v <= float(b) + margin:
                out.append({"joint": j, "start": round(v, 4), "trained_min": round(float(a), 4), "trained_max": round(float(b), 4)})
    return out


def mismatch_message(bad: list[dict], model: str) -> str:
    joints = ", ".join(f"{b['joint']} = {b['start']}（学習データでは {b['trained_min']} 〜 {b['trained_max']}）" for b in bad)
    return (
        f"初期姿勢が、モデル {model} の学習データと合いません: {joints}。"
        "学習と違う姿勢から始めると、モデルはほとんど成功しません。robot.default_pose を学習のときの初期姿勢にして、"
        f"configure_robot からやり直してください（{DOCS}）。わざと別の姿勢で試すときは --ignore-start-pose を付けます。"
    )
