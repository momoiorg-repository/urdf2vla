"""RTX カメラの描画に関する判定（torch・Isaac を import しない。ホストのテストからも使う）。"""

from __future__ import annotations


def rtx_sensors_active(env) -> bool:
    """この環境に RTX のカメラ（センサ）があるか。

    Isaac Lab 3.0 では SimulationContext に has_rtx_sensors() が無く、環境を作るときに
    設定 /isaaclab/render/rtx_sensors の値が env.has_rtx_sensors に写される（ManagerBasedEnv.__init__）。
    古い Isaac Lab の sim.has_rtx_sensors() と、設定の直接の読み出しも順に試す。
    どれでも判定できなければ True（render_fix は描画を 1 回足すだけなので、足す側に倒す）。
    """
    v = getattr(env, "has_rtx_sensors", None)
    if v is not None and not callable(v):
        return bool(v)
    sim = getattr(env, "sim", None)
    f = getattr(sim, "has_rtx_sensors", None)
    if callable(f):
        return bool(f())
    get = getattr(sim, "get_setting", None)
    if callable(get):
        return bool(get("/isaaclab/render/rtx_sensors"))
    return True
