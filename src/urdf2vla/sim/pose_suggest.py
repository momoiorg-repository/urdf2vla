"""初期姿勢の提案: 台の上で TCP が真下を向く姿勢を IK（減衰最小二乗）で探す（Isaac Sim 内）。

ユーザが関節角を知らなくても、上から掴む作業を始めやすい姿勢を提示する。
採用するかどうかはユーザが決める（import_robot が質問として返す）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from urdf2vla.schema.robot import ArmConfig, RobotConfig

if TYPE_CHECKING:
    import torch

ITERS = 200
POS_TOL = 0.01  # m
SIGMA_MIN = 0.05  # ヤコビアンの最小特異値の下限（これより小さい姿勢は特異姿勢に近い）
ROT_TOL = 0.05  # rad
# 肘から先の剛体の原点を、台の上面からこれ以上離す（原点は関節の中心なので、筐体の半径の分）。
# IK は台を知らないので、肘を下げた解（UR5 では肘が台の上 3.5 cm）を選ぶと、初期姿勢で腕が台にめり込む
CLEARANCE = 0.08  # m
# 点数の差がこれより小さい候補は同点とみなす。手首の向きが 90° 違う 2 つの解は、最後の関節が変わるだけなので
# 最小の余裕・特異値がまったく同じになり（FANUC CRX-3iA）、どちらが選ばれるかが GPU の数値の差で変わっていた
TIE_TOL = 1e-3


def root_relative_targets(cfg: RobotConfig, task) -> tuple[dict[str, list[float]], float]:
    """初期姿勢の提案の目標（arm ごとの TCP の位置）と台の上面の高さを、ロボットの root（base_pose）からの位置で返す。

    task.yaml の台・home_tcp は env の座標で、ロボットは env の中の base_pose に置かれる。suggest_default_pose は root からの
    位置を受け取って root の位置を足すので、ここで base_pose の位置を引く（公式の FANUC の xacro のように、URDF の world の下で
    土台が持ち上がっているロボットで、高さを二重に足さないように）。"""
    bx, by, bz = cfg.base_pose.pos
    cx, cy = task.table.center
    targets: dict[str, list[float]] = {}
    for k, arm in enumerate(cfg.arms):
        if arm.name in task.home_tcp:
            x, y, z = task.home_tcp[arm.name]
        else:
            side = 0.0 if len(cfg.arms) == 1 else (0.15 if arm.name == "left" else -0.15 if arm.name == "right" else 0.15 * (1 - 2 * k))
            x, y, z = cx, cy + side, task.table.top_z + 0.20
        targets[arm.name] = [x - bx, y - by, z - bz]
    return targets, task.table.top_z - bz


def pick_candidate(cands: list[dict]) -> dict:
    """IK の解の候補から 1 つ選ぶ。どのマシンでも同じものを選ぶ。

    cands: 探索の順の候補。score = (収束していない, 台に近い, 特異姿勢に近い, 連続値: 小さいほどよい)、
    mean_margin = 関節限界からの余裕の平均。
    1. 収束・台からの高さ・特異姿勢でないことを、この順に満たすもの
    2. その中で連続値（収束したものは -(最小の余裕 + 2·最小特異値)、しないものは誤差）が最良から TIE_TOL 以内のもの
    3. その中で余裕の平均が最大から TIE_TOL 以内のもの（最小の余裕が同じなら、ほかの関節も限界から遠い方）
    4. それでも同点なら探索の順で最初のもの
    """
    flags = min(tuple(c["score"][:3]) for c in cands)
    pool = [c for c in cands if tuple(c["score"][:3]) == flags]
    best = min(c["score"][3] for c in pool)
    pool = [c for c in pool if c["score"][3] <= best + TIE_TOL]
    mean = max(c["mean_margin"] for c in pool)
    return next(c for c in pool if c["mean_margin"] >= mean - TIE_TOL)


def _target_rotation(arm: ArmConfig, yaw_90: bool, device) -> torch.Tensor:
    """ik_body の接近方向をワールド -Z に、指の開閉方向をワールド Y（or X）に合わせる回転行列。"""
    import torch

    a = torch.tensor(arm.approach_axis, dtype=torch.float32, device=device)
    f = torch.tensor(arm.finger_axis or [0.0, 1.0, 0.0], dtype=torch.float32, device=device)
    f = f - (f @ a) * a
    if f.norm() < 1e-6:
        f = torch.tensor([1.0, 0.0, 0.0], device=device) if abs(float(a[0])) < 0.9 else torch.tensor([0.0, 1.0, 0.0], device=device)
        f = f - (f @ a) * a
    f = f / f.norm()
    body = torch.stack([a, f, torch.linalg.cross(a, f)], dim=1)
    wa = torch.tensor([0.0, 0.0, -1.0], device=device)
    wf = torch.tensor([1.0, 0.0, 0.0] if yaw_90 else [0.0, 1.0, 0.0], device=device)
    world = torch.stack([wa, wf, torch.linalg.cross(wa, wf)], dim=1)
    return world @ body.T


def suggest_default_pose(
    sim, robot, cfg: RobotConfig, tcp_targets: dict[str, list[float]], seed_count: int = 6,
    table_top: float | None = None, clear_bodies: dict[str, list[int]] | None = None,
) -> dict:  # fmt: skip
    """arm ごとに TCP を tcp_targets[arm]（ロボットの root からの位置。root_relative_targets）へ真下向きで置く関節角を探す。

    table_top（ロボットの root からの台の上面の高さ）と clear_bodies（arm ごとの、台から離す剛体の番号: 肘から先）を渡すと、
    それらが台の上面から CLEARANCE 以上離れた解を優先する（収束した解のうちで）。"""
    import torch
    from isaaclab.controllers import DifferentialIKController, DifferentialIKControllerCfg
    from isaaclab.utils.math import quat_error_magnitude, quat_from_matrix

    from urdf2vla.sim.lab import T, jacobian_w, write_joint_state

    device = robot.device
    names = robot.joint_names
    dt = sim.get_physics_dt()
    q_full = T(robot.data.default_joint_pos).clone()
    limits = T(robot.data.soft_joint_pos_limits)
    lo = limits[0, :, 0].clone()
    hi = limits[0, :, 1].clone()
    # 可動範囲のない関節（continuous）は ±inf になるので、探索は [-π, π] に限る
    finite = torch.isfinite(lo) & torch.isfinite(hi) & ((hi - lo) < 4 * torch.pi)
    lo = torch.where(finite, lo, torch.full_like(lo, -torch.pi))
    hi = torch.where(finite, hi, torch.full_like(hi, torch.pi))
    gen = torch.Generator(device="cpu").manual_seed(0)
    result = {"joint_pos": {}, "arms": {}}

    for arm in cfg.arms:
        ids = [names.index(j) for j in arm.joints]
        body = robot.body_names.index(arm.ik_body)
        tcp = torch.tensor([arm.tcp_offset.pos], device=device)
        ik = DifferentialIKController(
            DifferentialIKControllerCfg(command_type="pose", use_relative_mode=False, ik_method="dls", ik_params={"lambda_val": 0.05}),
            num_envs=1,
            device=device,
        )
        target_tcp = torch.tensor([tcp_targets[arm.name]], device=device) + T(robot.data.root_pos_w)[0:1]

        seeds = [q_full[0, ids].clone(), torch.zeros(len(ids), device=device).clamp(lo[ids], hi[ids])]
        for _ in range(seed_count):
            r = torch.rand(len(ids), generator=gen).to(device)
            seeds.append(lo[ids] + r * (hi[ids] - lo[ids]))

        cands = []
        for yaw_90 in (False, True):
            rot = _target_rotation(arm, yaw_90, device)
            q_des = quat_from_matrix(rot.unsqueeze(0))
            p_body_des = target_tcp - (rot @ tcp[0]).unsqueeze(0)
            ik.set_command(torch.cat([p_body_des, q_des], dim=1))
            for seed in seeds:
                q = q_full.clone()
                q[0, ids] = seed
                for _ in range(ITERS):
                    write_joint_state(robot, q)
                    robot.write_data_to_sim()
                    sim.step(render=False)
                    robot.update(dt)
                    jac = jacobian_w(robot, body, ids)
                    pos = T(robot.data.body_pos_w)[:, body]
                    quat = T(robot.data.body_quat_w)[:, body]
                    q_arm = ik.compute(pos, quat, jac, q[:, ids])
                    q_arm = torch.nan_to_num(q_arm[0], nan=0.0)
                    q[0, ids] = torch.max(torch.min(q_arm, hi[ids] + 2 * torch.pi * (~finite[ids])), lo[ids] - 2 * torch.pi * (~finite[ids]))
                pos = T(robot.data.body_pos_w)[:, body]
                quat = T(robot.data.body_quat_w)[:, body]
                pos_err = float((pos - p_body_des).norm())
                rot_err = float(quat_error_magnitude(quat, q_des))
                # 関節限界からの余裕（大きいほど動かしやすい）
                lim = finite[ids]
                if bool(lim.any()):
                    m = torch.min(q[0, ids] - lo[ids], hi[ids] - q[0, ids]) / (hi[ids] - lo[ids] + 1e-6)
                    margin = float(m[lim].min())
                    mean_margin = float(m[lim].mean())
                else:
                    margin = mean_margin = 0.5
                # 範囲のない関節は初期値（seed）から大きく回り込んでいない方がよい（実機で巻き付かない）
                margin -= 0.05 * float((q[0, ids][~lim]).abs().sum()) if bool((~lim).any()) else 0.0
                ok = pos_err < POS_TOL and rot_err < ROT_TOL
                # 特異姿勢から遠いか（ヤコビアンの最小特異値）。近いと、そこから少し動かそうとしただけで IK が止まる
                sigma = float(torch.linalg.svdvals(jac[0])[-1])
                well = sigma >= SIGMA_MIN
                # 台からの高さ（肘から先の剛体のうち、いちばん低いもの）
                clearance = None
                if table_top is not None and (clear_bodies or {}).get(arm.name):
                    z = T(robot.data.body_pos_w)[0, clear_bodies[arm.name], 2] - T(robot.data.root_pos_w)[0, 2]
                    clearance = float(z.min()) - table_top
                clear = clearance is None or clearance >= CLEARANCE
                score = (0 if ok else 1, 0 if clear else 1, 0 if well else 1, -(margin + 2.0 * min(sigma, 0.2)) if ok else pos_err + rot_err)
                cands.append({"score": score, "mean_margin": mean_margin, "yaw_90": yaw_90, "q": q[0, ids].clone(), "pos_err": pos_err,
                              "rot_err": rot_err, "ok": ok, "margin": margin, "sigma": sigma, "clearance": clearance})  # fmt: skip
        chosen = pick_candidate(cands)
        q_best, pos_err, rot_err, ok = chosen["q"], chosen["pos_err"], chosen["rot_err"], chosen["ok"]
        margin, sigma, clearance = chosen["margin"], chosen["sigma"], chosen["clearance"]
        q_full[0, ids] = q_best
        for j, i in zip(arm.joints, ids):
            result["joint_pos"][j] = round(float(q_best[ids.index(i)]), 4)
        result["arms"][arm.name] = {
            "converged": ok,
            "tcp_target": tcp_targets[arm.name],
            "position_error": round(pos_err, 4),
            "orientation_error": round(rot_err, 4),
            "limit_margin": round(margin, 3),
            "manipulability_sigma_min": round(sigma, 4),
            "table_clearance": None if clearance is None else round(clearance, 3),  # 肘から先の剛体の原点の、台の上面からの高さ [m]
            "wrist_yaw_90": chosen["yaw_90"],
            # 手首の向きごとの最良の候補（選んだ理由を後から確かめられるように）
            "candidates": {
                ("yaw_90" if y else "yaw_0"): {
                    "score": [round(float(v), 6) for v in c["score"]],
                    "mean_margin": round(c["mean_margin"], 6),
                    "joint_pos": [round(float(v), 4) for v in c["q"]],
                }
                for y in (False, True)
                for c in [pick_candidate([c for c in cands if c["yaw_90"] == y])]
            },
        }
    # arm 以外の関節は現在の初期姿勢のまま
    for j, v in cfg.default_pose.items():
        result["joint_pos"].setdefault(j, v)
    # 元の初期姿勢に戻しておく
    write_joint_state(robot, T(robot.data.default_joint_pos).clone())
    return result
