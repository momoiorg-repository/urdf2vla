"""import_robot の推奨姿勢の選び方（pick_candidate）: どのマシンでも同じ候補を選ぶ。"""

from __future__ import annotations

import pytest

from urdf2vla.sim.pose_suggest import TIE_TOL, pick_candidate


def _c(name, score, mean_margin):
    return {"name": name, "score": score, "mean_margin": mean_margin}


def test_crx3ia_wrist_tie_picks_the_wrist_away_from_its_limits():
    # 2026-12-04 に RTX 5080 で測った FANUC CRX-3iA の 2 つの手首の向き: 最初の 4 つの点数はまったく同じ。
    # J6 = 1.25（yaw_0）と J6 = -0.3208（yaw_90、公開モデルの学習の初期姿勢）。J6 の可動範囲は ±3.927
    yaw_0 = _c("yaw_0", (0, 0, 0, -0.491039), 0.459 - 0.118 / 6)
    yaw_90 = _c("yaw_90", (0, 0, 0, -0.491039), 0.459)
    assert pick_candidate([yaw_0, yaw_90])["name"] == "yaw_90"
    # 数値の差でどちらかがわずかに良くなっても同じ
    assert pick_candidate([_c("yaw_0", (0, 0, 0, -0.491040), 0.4393), yaw_90])["name"] == "yaw_90"
    assert pick_candidate([yaw_0, _c("yaw_90", (0, 0, 0, -0.491038), 0.459)])["name"] == "yaw_90"


def test_clear_winner_is_kept():
    # UR5: 2 つの向きの点数は 0.4 違う（2026-12-04 の測定）
    a = _c("yaw_0", (0, 0, 0, -0.418613), 0.30)
    b = _c("yaw_90", (0, 0, 0, -0.018392), 0.45)
    assert pick_candidate([a, b])["name"] == "yaw_0"
    # 差が TIE_TOL より大きければ、余裕の平均は見ない
    c = _c("yaw_90", (0, 0, 0, -0.418613 + 2 * TIE_TOL), 0.9)
    assert pick_candidate([a, c])["name"] == "yaw_0"


def test_flags_come_first():
    converged_near_table = _c("a", (0, 1, 0, -0.9), 0.9)
    converged_clear = _c("b", (0, 0, 1, -0.1), 0.1)
    not_converged = _c("c", (1, 0, 0, 0.001), 0.9)
    assert pick_candidate([not_converged, converged_near_table, converged_clear])["name"] == "b"


def test_full_tie_keeps_search_order():
    a, b = _c("a", (0, 0, 0, -0.5), 0.4), _c("b", (0, 0, 0, -0.5), 0.4 + TIE_TOL / 2)
    assert pick_candidate([a, b])["name"] == "a"


def test_suggestion_targets_are_relative_to_a_raised_base():
    # 公式の FANUC の xacro は world の下で土台を 0.75 m 持ち上げる。台（env の座標）は土台と同じ高さに置かれる。
    # suggest_default_pose は root からの位置を受け取るので、高さを二重に足さない（足すと目標が 1.7 m になり届かない）
    from types import SimpleNamespace as NS

    from urdf2vla.sim.pose_suggest import root_relative_targets

    cfg = NS(base_pose=NS(pos=[0.0, 0.0, 0.75]), arms=[NS(name="main")])
    task = NS(table=NS(center=[0.611, 0.0], top_z=0.75), home_tcp={})
    targets, top = root_relative_targets(cfg, task)
    assert targets["main"] == pytest.approx([0.611, 0.0, 0.2]) and top == pytest.approx(0.0)
    # 土台が原点なら、env の座標のまま（いままでと同じ）
    cfg0 = NS(base_pose=NS(pos=[0.0, 0.0, 0.0]), arms=[NS(name="main")])
    task0 = NS(table=NS(center=[0.352, 0.0], top_z=0.0), home_tcp={"main": [0.35, 0.0, 0.25]})
    assert root_relative_targets(cfg0, task0) == ({"main": [0.35, 0.0, 0.25]}, 0.0)
