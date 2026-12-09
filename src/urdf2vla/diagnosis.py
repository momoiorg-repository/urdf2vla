"""失敗の構造化した診断（`urdf2vla diagnose` の data.diagnosis）。

ログ・報告・設定・URDF に書かれた事実（observed）と、そこから考えられる原因の候補（candidates）を分けて返す。
候補ごとに、支持する事実・支持しない事実、確かめ方、直し方、直した後に再実行する工程を示す。
事実が候補を支持も否定もしないときは "unknown" とし、断定しない。

- 決定的: 同じプロジェクトの同じファイルからは同じ JSON を返す（時刻・乱数・絶対パスを含めない）。
- 読むだけ: プロジェクトのファイルを書き換えず、Isaac Sim も GPU も使わない。
- しきい値は URDF・物理・ツールの既定値から決め、特定の故障の値に合わせない。
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import yaml

from urdf2vla.project import Project
from urdf2vla.result import SkillResult

SUPPORT_ORDER = {"supported": 0, "unknown": 1, "not_supported": 2}

# 工程を再実行したときにデータ・成果物に起きること（next_safe_action.side_effects）
SIDE_EFFECTS = {
    "inspect_robot": "generated/robot_metadata.yaml を作り直す。project.yaml と answers.yaml は変えない。",
    "configure_robot": "generated/robot_config.yaml と build/robot.urdf を作り直す。データには触れない。",
    "configure_task": "generated/task.yaml を作り直す。データには触れない。",
    "configure_camera": "generated/cameras.yaml を作り直す。データには触れない。",
    "import_robot": "build/ のロボット USD と import の報告を作り直す。データには触れない。",
    "launch_sim": "build/launch_report.yaml とスナップショットを上書きする。データには触れない。",
    "configure_vla_interface": "generated/vla_interface.yaml を作り直す。既に記録したデータの列は変わらないので、変えたら記録し直しが要る。",
    "setup_teleoperation": "build/teleop_report.yaml を上書きする。データには触れない。",
    "collect_dataset": "同じ --dataset 名で実行すると既存の HDF5 に追記する。原因を直す前のデモと混ぜないよう、別の --dataset 名を使うか、古いファイルを退避してから実行する。",
    "convert_dataset": "HDF5 は読むだけ。既存の LeRobot データセットは --force なしでは上書きしない。",
    "train_vla": "training/ のジョブ一式を作り直す。データには触れない。",
    "evaluate_vla": "build/eval_report.yaml と評価の動画を上書きする。",
}


# --------------------------------------------------------------------------- 事実の記録


class Facts:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, fact: str, value: Any, source: str, kind: str = "recorded") -> str:
        """kind: recorded（ファイルに書かれた値）/ computed（ファイルの値から計算した値。method を source に書く）。"""
        fid = f"F{len(self.items) + 1}"
        self.items.append({"id": fid, "fact": fact, "value": _round(value), "source": source, "kind": kind})
        return fid


def _round(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, (list, tuple)):
        return [_round(x) for x in v]
    if isinstance(v, dict):
        return {k: _round(x) for k, x in v.items()}
    return v


def _cand(cid: str, cause: str, support: str, supported_by=(), against=(), how_to_check: str = "", fix: str = "",
          rerun_from: str | None = None, ask_user: bool = False) -> dict[str, Any]:
    return {
        "id": cid,
        "cause": cause,
        "support": support,
        "supported_by": list(supported_by),
        "against": list(against),
        "how_to_check": how_to_check,
        "fix": fix,
        "fix_requires_user": ask_user,
        "rerun_from": rerun_from,
    }


# --------------------------------------------------------------------------- プロジェクトのファイル


class Ctx:
    """診断で読むファイル（なければ None。読めなかったことは unknown に書く）。"""

    def __init__(self, project: Project, skill: str, last: SkillResult, log_tail: str):
        self.project, self.skill, self.last, self.log_tail = project, skill, last, log_tail
        self.unknown: list[str] = []

    def yaml(self, rel: str) -> Any:
        p = self.project.root / rel
        if not p.exists():
            return None
        try:
            return yaml.safe_load(p.read_text())
        except yaml.YAMLError:
            self.unknown.append(f"{rel} を読めませんでした（YAML の書式）。")
            return None

    def report(self, name: str) -> dict:
        return self.yaml(f"build/{name}") or {}

    def robot_config(self) -> dict:
        return self.yaml("generated/robot_config.yaml") or {}

    def task(self) -> dict:
        return self.yaml("generated/task.yaml") or {}

    def answers(self) -> dict:
        return self.project.answers()

    def project_yaml(self) -> dict:
        return self.project.config()

    def urdf_model(self):
        from urdf2vla.urdf.parser import parse_urdf

        # プロジェクトの中の正規化した URDF を先に（失敗したときと同じもの）。無ければ robot_config の asset.host_path
        path = self.project.root / "build" / "robot.urdf"
        if not path.exists():
            path = (self.robot_config().get("asset") or {}).get("host_path") or path
        if not Path(path).exists():
            self.unknown.append("正規化した URDF（build/robot.urdf）が無いため、URDF から計算する事実は出せません。")
            return None
        try:
            return parse_urdf(path)
        except Exception as e:  # noqa: BLE001 - 壊れた URDF でも診断は続ける
            self.unknown.append(f"URDF を読めませんでした: {e}")
            return None


def vla_dims(ctx: "Ctx") -> tuple[int | None, int | None]:
    """generated/vla_interface.yaml の状態・行動の次元（schema の VlaInterface で計算）。読めなければ (None, None) と unknown。
    V2 は state.names を読んでいたが、ファイルの形は state.groups で、次元を常に 0 と出していた。"""
    raw = ctx.yaml("generated/vla_interface.yaml")
    if not raw:
        ctx.unknown.append("generated/vla_interface.yaml が無いため、今の設定の次元は出せません。")
        return None, None
    try:
        from urdf2vla.schema.vla import VlaInterface

        v = VlaInterface.model_validate(raw)
        return v.state.dimension, v.action.dimension
    except Exception as e:  # noqa: BLE001
        ctx.unknown.append(f"generated/vla_interface.yaml を schema で読めなかったため、今の設定の次元は出せません: {type(e).__name__}")
        return None, None


def failed_checks(report: dict) -> list[dict]:
    return [c for c in (report.get("checks") or []) if not c.get("ok")]


# --------------------------------------------------------------------------- URDF から計算する事実


def finger_spread(model, gripper: dict, q: dict[str, float]) -> float | None:
    """グリッパの関節を q にしたときの、指どうしの離れ具合 [m]。
    指（グリッパの関節のうち、上に別のグリッパ関節が無いもの）ごとに、その先の link の原点と衝突形状の原点の重心を求め、
    重心どうしの距離の平均を返す。可動の指が 1 本だけなら、取付 link（固定側の顎）の重心との距離。
    開と閉で比べて向きを調べるための量で、指の腹どうしの距離（開き幅）そのものではない。"""
    from urdf2vla.urdf import analysis as A
    from urdf2vla.urdf.kinematics import Transform

    joints = [j for j in gripper.get("joints", []) if j in model.joints]
    if not joints:
        return None
    mimic = gripper.get("mimic") or {}
    full = dict(q)
    lead = gripper.get("leader")
    for f, (mul, off) in mimic.items():
        if lead in full and f not in q:
            full[f] = mul * full[lead] + off
    tops = [j for j in joints if not _has_gripper_ancestor(model, j, set(joints))]
    mount = model.joints[tops[0]].parent

    def centroid(links: list[str]) -> tuple[float, float, float]:
        pts = []
        for link in links:
            t = A.relative_transform(model, mount, link, full)
            pts.append(t.pos)
            for col in model.links[link].collisions:
                pts.append((t @ Transform.from_xyz_rpy(col.xyz, col.rpy)).pos)
        return tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))

    groups = [centroid(A.subtree_links(model, model.joints[j].child)) for j in tops]
    if len(groups) == 1:
        groups.append(centroid([mount]))
    d = [math.dist(a, b) for i, a in enumerate(groups) for b in groups[i + 1 :]]
    return sum(d) / len(d)


def _has_gripper_ancestor(model, joint: str, names: set[str]) -> bool:
    pj = model.parent_joint(model.joints[joint].parent)
    while pj is not None:
        if pj.name in names:
            return True
        pj = model.parent_joint(pj.parent)
    return False


# --------------------------------------------------------------------------- 工程・検査ごとの解析


def analyze_grasp(ctx: Ctx, facts: Facts, checks: list[dict], report_name: str) -> list[dict]:
    rc = ctx.robot_config()
    grasp = [c for c in checks if c["name"].split(":")[0] in ("grasp_hold", "grasp_opening")]
    all_hold = [c for c in (ctx.report(report_name).get("checks") or []) if c.get("name", "").startswith("grasp_hold")]
    n_fail = sum(1 for c in grasp if c["name"].startswith("grasp_hold"))
    f_checks = [facts.add(f"検査 {c['name']} に失敗", c.get("detail"), f"build/{report_name}: checks[{c['name']}]") for c in grasp]
    f_ratio = facts.add("grasp_hold に失敗した物体の数 / 調べた物体の数", f"{n_fail}/{len(all_hold)}", f"build/{report_name}: checks", "computed")
    gname = grasp[0]["name"].split(":")[1] if grasp and len(grasp[0]["name"].split(":")) > 1 else None
    g = next((x for x in rc.get("grippers") or [] if x.get("name") == gname), (rc.get("grippers") or [None])[0])
    cands: list[dict] = []
    if not g:
        ctx.unknown.append("generated/robot_config.yaml にグリッパの設定が無いため、設定の事実は出せません。")
        return [_cand("unknown_grasp", "記録からは原因を絞れません。", "unknown", f_checks,
                      how_to_check="`urdf2vla view` でグリッパの開閉と把持点を見る。", rerun_from="launch_sim")]
    simready = g.get("simready")
    f_open = facts.add("グリッパの開いた位置（設定）", g.get("open"), "generated/robot_config.yaml: grippers[].open")
    f_close = facts.add("グリッパの閉じた位置（設定）", g.get("close"), "generated/robot_config.yaml: grippers[].close")
    ans = ctx.answers()
    f_ans = None
    for k in sorted(ans):
        if re.fullmatch(r"grippers\.\d+\.open_position|robot\.gripper_open_close", k):
            f_ans = facts.add(f"回答 {k}", ans[k], f"answers.yaml: {k}")
    # (a) 開閉の向き: URDF の順運動学で、開いた位置と閉じた位置の指の離れ具合を比べる
    inv_support, inv_by, inv_against = "unknown", [f_open, f_close] + ([f_ans] if f_ans else []), []
    if simready:
        f_sr = facts.add("グリッパは SimReady のアセット（開閉の値はアセットの定義）", simready, "generated/robot_config.yaml: grippers[].simready")
        inv_support, inv_by, inv_against = "not_supported", [], [f_sr]
    else:
        model = ctx.urdf_model()
        if model is not None:
            try:
                s_open = finger_spread(model, g, g.get("open") or {})
                s_close = finger_spread(model, g, g.get("close") or {})
            except Exception:  # noqa: BLE001
                s_open = s_close = None
            if s_open is not None and s_close is not None:
                f_sp = facts.add(
                    "URDF の順運動学による指の離れ具合 [m]（開いた位置 / 閉じた位置）",
                    {"open": s_open, "close": s_close},
                    "computed: build/robot.urdf の関節を grippers[].open / close にしたときの、指の link の重心どうしの距離",
                    "computed",
                )
                if s_open + 1e-4 < s_close:
                    inv_support, inv_by = "supported", inv_by + [f_sp]
                elif s_open > s_close + 1e-4:
                    inv_support, inv_by, inv_against = "not_supported", [], [f_sp]
    cands.append(_cand(
        "open_close_inverted", "グリッパの開閉の向きが逆（「開いた位置」で指が閉じている）。", inv_support, inv_by, inv_against,
        how_to_check="`urdf2vla view` でグリッパを開閉し、「開」で指が離れるかを見る。URDF の指の関節の可動範囲と向きを見る。",
        fix="開閉の向きはロボットの事実なのでユーザに確認し、`urdf2vla answer grippers.<i>.open_position=<lower|upper>` で直す。",
        rerun_from="configure_robot", ask_user=True))
    # (b) 指の力: ユーザが設定した力の上限が、URDF の値より小さいか
    acts = rc.get("actuators") or []
    gact = next((a for a in acts if set(a.get("joints") or []) & set(g.get("joints") or [])), None)
    user_eff = (ctx.project_yaml().get("robot") or {}).get("effort_limits") or {}
    force_support, force_by, force_against = "unknown", [], []
    if gact is not None and gact.get("effort_limit"):
        f_eff = facts.add("グリッパの関節の力の上限（設定）", gact["effort_limit"], "generated/robot_config.yaml: actuators[].effort_limit")
        hits = {p: v for p, v in user_eff.items() if any(re.fullmatch(p, j) for j in g.get("joints") or [])}
        if hits:
            f_user = facts.add("project.yaml でユーザが設定した力の上限（関節名の正規表現 → 値）", hits, "project.yaml: robot.effort_limits")
            model = ctx.urdf_model()
            urdf_eff = {j: model.joints[j].effort for j in (g.get("joints") or []) if model is not None and j in model.joints}
            if urdf_eff:
                f_urdf = facts.add("URDF に書かれた力の上限", urdf_eff, "build/robot.urdf: joint/limit@effort")
                lower = [j for j, v in gact["effort_limit"].items() if urdf_eff.get(j) not in (None, 0) and v < urdf_eff[j]]
                if lower:
                    force_support, force_by = "supported", [f_eff, f_user, f_urdf]
                else:
                    force_support, force_against = "not_supported", [f_eff, f_user, f_urdf]
            else:
                force_by = [f_eff, f_user]
        else:
            force_support, force_against = "not_supported", [f_eff]
    elif simready:
        force_support = "not_supported"
    cands.append(_cand(
        "grip_force_low", "指の力の上限が小さく、物体を挟み続けられない。", force_support, force_by, force_against,
        how_to_check="project.yaml の robot.effort_limits と URDF の指の関節の effort を比べる。",
        fix="力の上限はロボットの事実なのでユーザに確認し、project.yaml の robot.effort_limits を直す（消せば URDF の値）。",
        rerun_from="configure_robot", ask_user=True))
    # (c) 接触の解き方: solver の反復回数がツールの既定より少ないか
    asset = rc.get("asset") or {}
    it = asset.get("solver_position_iterations")
    default_it = 64 if simready else 32
    if it is not None:
        f_it = facts.add("solver_position_iterations（設定）とツールの既定", {"value": it, "default": default_it},
                         "generated/robot_config.yaml: asset.solver_position_iterations（既定は schema と import_robot）")
        if it < default_it:
            solver = _cand("solver_iterations_low", "物理の接触を解く反復回数が既定より少なく、指が物体にめり込む・滑る。", "supported", [f_it],
                           how_to_check="project.yaml の overrides.robot.asset.solver_position_iterations を見る。",
                           fix=f"overrides.robot.asset.solver_position_iterations を既定（{default_it}）以上に戻す。", rerun_from="import_robot")
        else:
            solver = _cand("solver_iterations_low", "物理の接触を解く反復回数が足りず、指が物体にめり込む・滑る。", "unknown", [], [],
                           how_to_check="他の候補が否定されたときに、反復回数を 2 倍にして launch_sim の結果が変わるかを見る。",
                           fix=f"既定（{default_it}）のままなので、他の候補を確かめてから overrides.robot.asset.solver_position_iterations を 2 倍にする。",
                           rerun_from="import_robot")
        cands.append(solver)
    # (d) 物体の幅と指の開き
    for c in grasp:
        d = c.get("detail") or {}
        if "finger_opening_m" in d and "object_width_m" in d and d["finger_opening_m"] <= 1e-6:
            fid = facts.add("指の開きが 0 m（指が物体の幅まで開いていない、または物体の外で閉じている）", d, f"build/{report_name}: checks[{c['name']}]", "computed")
            if inv_support == "supported":
                cands[0]["supported_by"].append(fid)
    cands.append(_cand(
        "other_physics", "上の候補では説明できない物理の設定（摩擦・質量・関節のゲイン）。", "unknown", [], [],
        how_to_check="上の候補が否定されたら、import_robot の報告の gripper_motion と、物体ごとの失敗の差（" + f_ratio + "）を見る。",
        fix="記録からは決められない。", rerun_from="launch_sim"))
    return cands


def analyze_camera(ctx: Ctx, facts: Facts, checks: list[dict], report_name: str) -> list[dict]:
    task = ctx.task()
    cams = [c for c in checks if c["name"].startswith("camera_alive")]
    fids = [facts.add(f"検査 {c['name']} に失敗", c.get("detail"), f"build/{report_name}: checks[{c['name']}]") for c in cams]
    alive_ok = [c["name"].split(":", 1)[1] for c in (ctx.report(report_name).get("checks") or [])
                if c.get("name", "").startswith("camera_alive") and c.get("ok")]
    f_ok = facts.add("同じ検査に通ったカメラ", alive_ok, f"build/{report_name}: checks", "computed")
    rf = task.get("render_fix")
    f_rf = facts.add("render_fix（設定）", rf, "generated/task.yaml: render_fix")
    cands = []
    if rf is False:
        cands.append(_cand("render_not_updated", "RTX カメラが env.step 内の描画で更新されていない（環境によって起きる）。",
                           "supported" if not alive_ok else "unknown", fids + [f_rf], [f_ok] if alive_ok else [],
                           how_to_check="すべてのカメラが止まっているかを見る（一部だけなら描画の問題ではない可能性が高い）。",
                           fix="overrides.task.render_fix: true（制御周期が変わることをユーザに伝える）。", rerun_from="configure_task"))
    else:
        cands.append(_cand("render_not_updated", "RTX カメラが env.step 内の描画で更新されていない。", "not_supported", [], [f_rf],
                           how_to_check="render_fix は既に有効。", fix="（render_fix は既に有効なので、この直し方は効かない）", rerun_from="configure_task"))
    cands.append(_cand("camera_source", "このカメラの画像を作る部分（カメラの取付・prim・画像の取り出し）が止まっている。",
                       "supported" if alive_ok else "unknown", fids + ([f_ok] if alive_ok else []), [],
                       how_to_check="launch_sim のスナップショット（snapshots/）でこのカメラの start/moving/end が同じ画像かを見る。"
                       "cameras.yaml の取付 link と、ログのカメラの警告を見る。",
                       fix="記録からは決められない。カメラの設定とログをユーザに見せる。", rerun_from="configure_camera", ask_user=True))
    return cands


def analyze_joint_limits(ctx: Ctx, facts: Facts, checks: list[dict], report_name: str) -> list[dict]:
    rc = ctx.robot_config()
    fids = [facts.add(f"検査 {c['name']} に失敗", c.get("detail"), f"build/{report_name}: checks[{c['name']}]") for c in checks
            if c["name"].startswith("joint_limits_hold")]
    g = (rc.get("grippers") or [{}])[0]
    f_src = facts.add("グリッパの出所", g.get("simready") or "URDF", "generated/robot_config.yaml: grippers[].simready")
    f_mim = facts.add("mimic の関節", sorted((g.get("mimic") or {}).keys()), "generated/robot_config.yaml: grippers[].mimic")
    sup = "supported" if not g.get("simready") else "unknown"
    return [_cand("urdf_gripper_limits", "URDF から変換したグリッパの関節の可動範囲（閉リンク・mimic）がシミュレーションで効いていない。",
                  sup, fids + [f_src, f_mim], [],
                  how_to_check="import_robot の報告で、押したときにどの関節が範囲の外へ出たかを見る。",
                  fix="SimReady のグリッパへの付け替え（robot.gripper.simready）か URDF の修正。どちらもユーザが決める。",
                  rerun_from="configure_robot", ask_user=True)]


def analyze_ik_direction(ctx: Ctx, facts: Facts, checks: list[dict]) -> list[dict]:
    rep = ctx.report("teleop_report.yaml")
    motions = rep.get("motions") or {}
    fids = [facts.add(f"検査 {c['name']} に失敗", c.get("detail"), f"build/teleop_report.yaml: checks[{c['name']}]") for c in checks]
    f_all = facts.add("すべての軸の指令と移動 [m]", motions, "build/teleop_report.yaml: motions") if motions else None
    signs = [((c.get("detail") or {}).get("moved_along_m"), (c.get("detail") or {}).get("commanded_m"), (c.get("detail") or {}).get("off_axis_m")) for c in checks]
    reversed_ = any(m is not None and m < 0 for m, _, _ in signs)
    offaxis = any(m is not None and o is not None and abs(o) > abs(m) for m, _, o in signs)
    short = any(m is not None and cmd and 0 <= m < cmd for m, cmd, _ in signs)
    f_short = None
    if short and not reversed_ and not offaxis:
        f_short = facts.add("手先は指令の向きに動いたが、指令の距離より短い（移動 / 指令）",
                            {c["name"]: round(m / cmd, 3) for c, (m, cmd, _) in zip(checks, signs) if m is not None and cmd},
                            "computed: build/teleop_report.yaml の moved_along_m / commanded_m", "computed")
    cands = [_cand("ik_sign_or_axis", "teleop の指令の向き（軸・符号）と手先の動きが合っていない。",
                   "supported" if (reversed_ or offaxis) else "not_supported",
                   fids if (reversed_ or offaxis) else [], [] if (reversed_ or offaxis) else fids,
                   how_to_check="移動量の符号（負なら逆向き）と、軸から外れた量を見る。approach_axis と base_pose の向きを見る。",
                   fix="指令の向きを作る設定（arms[].approach_axis、base_pose、teleop の軸の対応）を確かめる。ロボットの向きはユーザに確認する。",
                   rerun_from="configure_robot", ask_user=True)]
    # 届く範囲: 指令の先に手先を真下に向けて届くかを、ホストの数値 IK で調べる
    reach_sup, reach_by, reach_against = "unknown", [], []
    if short and not reversed_:
        res = _reach_along(ctx, checks)
        if res is not None:
            f_r = facts.add(f"指令した移動の先に手先を真下に向けたまま届くか、作業の構え（ホストの IK の解）での腕の伸び具合（{STRAIGHT} 以上でほぼ伸び切り）", res,
                            "computed: urdf2vla.urdf.reach.ReachChecker（generated/robot_config.yaml、task.yaml の home_tcp から指令の向きへ移動した点）",
                            "computed")
            straight = [r["arm_extension_at_start"] for r in res.values() if r.get("arm_extension_at_start") is not None]
            if any(not r["reachable"] for r in res.values()) or any(v >= STRAIGHT for v in straight):
                reach_sup, reach_by = "supported", fids + [f_r]
            else:
                # ホストの IK で届いても、シミュレータの IK（差分 IK の一歩ずつの動き）が動き切れるとは限らないので、否定はしない
                reach_sup, reach_by = "unknown", [f_short] if f_short else []
                ctx.unknown.append("ホストの数値 IK では指令の先に届くが、シミュレータの IK が動き切れない理由（届く範囲の端・関節の可動範囲・特異姿勢）は、"
                                   "記録からは区別できない。")
        elif f_short:
            reach_by = [f_short]
    elif reversed_:
        reach_sup = "not_supported"
    cands.append(_cand("near_reach_limit", "手先が腕の届く範囲の端（腕がほぼ伸び切った姿勢）にあり、指令した向きに動き切れない。", reach_sup, reach_by, reach_against,
                       how_to_check="`urdf2vla view` で作業の構えの姿勢と台の位置を見る。",
                       fix="台・物体を腕の内側へ寄せる（overrides.task）か、初期姿勢（robot.default_pose）を見直す。", rerun_from="configure_task"))
    if f_all and short and not reversed_ and reach_sup != "supported":
        cands.append(_cand("joint_limit_or_singularity", "指令の向きに動くと関節の可動範囲の端・特異姿勢に近づく。", "unknown", [f_short or f_all], [],
                           how_to_check="import_robot の報告の初期姿勢と各関節の可動範囲を比べる。", fix="初期姿勢を見直す（ユーザに確認）。",
                           rerun_from="configure_robot", ask_user=True))
    return cands


def _reach_along(ctx: Ctx, checks: list[dict]) -> dict | None:
    try:
        from urdf2vla.schema.robot import RobotConfig
        from urdf2vla.urdf.reach import ReachChecker
    except Exception:  # noqa: BLE001
        return None
    rc, task = ctx.robot_config(), ctx.task()
    model = ctx.urdf_model()
    if not rc or not task or model is None:
        return None
    try:
        cfg = RobotConfig.model_validate(rc)
    except Exception:  # noqa: BLE001
        ctx.unknown.append("generated/robot_config.yaml を読めなかったため、届く範囲は調べていません。")
        return None
    out = {}
    for c in checks:
        parts = c["name"].split(":")
        if len(parts) < 3:
            continue
        arm_name, axis = parts[1], parts[2]
        arm = next((a for a in cfg.arms if a.name == arm_name), None)
        home = (task.get("home_tcp") or {}).get(arm_name)
        cmd = (c.get("detail") or {}).get("commanded_m")
        if arm is None or home is None or not cmd:
            continue
        k = "xyz".index(axis[1])
        target = list(home)
        target[k] += cmd if axis[0] == "+" else -cmd
        rcheck = ReachChecker(model, cfg, arm)
        start_ok = bool(_reachable(rcheck, home))
        # 検査は作業の構え（home_tcp）へ手先を動かしてから軸ごとに動かす。その姿勢をホストの IK（初期姿勢から解き始める）で求める
        q_home = list(rcheck._last) if start_ok and rcheck._last else None
        out[c["name"]] = {"from": [round(v, 4) for v in home], "to": [round(v, 4) for v in target],
                          "start_reachable": start_ok, "reachable": bool(_reachable(rcheck, target)),
                          "arm_extension_at_start": _straightness(model, cfg.root_link, arm.joints, q_home) if q_home else None}
    return out or None


def _reachable(rcheck, p) -> bool:
    return bool(rcheck.reachable(tuple(p)))


STRAIGHT = 0.95  # 肩から手首までの距離が、肘を動かしたときの最大の 95% 以上なら腕はほぼ伸び切っている（特異姿勢に近い）


def _straightness(model, root: str, joints: list[str], q: list[float]) -> float | None:
    """腕の伸び具合: 肩（2 番目の関節）から手首（最後から 3 番目の関節）までの距離 / 肘（3 番目の関節）を可動範囲で動かしたときの最大。
    1 で伸び切り。肩・手首の位置は関節の原点（URDF の child link の原点）。"""
    from urdf2vla.urdf import analysis as A

    if len(joints) < 5:
        return None
    qd = dict(zip(joints, q))
    sh, wr, el = model.joints[joints[1]].child, model.joints[joints[-3]].child, model.joints[joints[2]]

    def dist(qq: dict) -> float:
        return math.dist(A.relative_transform(model, root, sh, qq).pos, A.relative_transform(model, root, wr, qq).pos)

    lo = el.lower if el.lower is not None else -math.pi
    hi = el.upper if el.upper is not None else math.pi
    best = max(dist({**qd, el.name: lo + (hi - lo) * k / 360}) for k in range(361))
    return round(dist(qd) / best, 4) if best > 1e-6 else None


def analyze_first_frame(ctx: Ctx, facts: Facts, checks: list[dict]) -> list[dict]:
    rep = ctx.report("collect_report.yaml")
    fids = [facts.add(f"検査 {c['name']} に失敗", c.get("detail"), f"build/collect_report.yaml: checks[{c['name']}]") for c in checks]
    f_n = facts.add("保存したデモ / 試行", f"{rep.get('saved')}/{rep.get('attempts')}", "build/collect_report.yaml: saved, attempts")
    return [_cand("stale_first_frame", "エピソードの最初の画像が reset 前の場面のまま（前のエピソードの画像が残っている）。", "supported", fids + [f_n], [],
                  how_to_check="HDF5 の各デモの最初の 2 フレームを並べて見る。",
                  fix="このデータセットは使わない。原因（描画の立ち上がり）を確かめてから、別の --dataset 名で記録し直す。",
                  rerun_from="collect_dataset")]


def analyze_generic_checks(ctx: Ctx, facts: Facts, checks: list[dict], report_name: str) -> list[dict]:
    cands = []
    for c in checks:
        fid = facts.add(f"検査 {c['name']} に失敗", c.get("detail"), f"build/{report_name}: checks[{c['name']}]")
        if c.get("fix"):
            cands.append(_cand(f"tool_hint:{c['name'].split(':')[0]}", "ツールの検査が示す原因（検査の説明文による。事実での裏付けは検査の失敗のみ）。",
                               "unknown", [fid], [], how_to_check="検査の detail の値を見る。", fix=c["fix"], rerun_from=ctx.skill))
    return cands


# ---- エラー文の解析（工程が例外・エラーで止まったとき）


def analyze_errors(ctx: Ctx, facts: Facts) -> tuple[str, list[dict]]:
    errs = list(ctx.last.errors)
    text = "\n".join(errs)
    # import_robot: 初期位置が関節の可動範囲の外
    m = re.findall(r"'([^']+)':\s*([-\d.eE+]+)\s+not in\s+\[([-\d.eE+]+),\s*([-\d.eE+]+)\]", text)
    data = ctx.last.data or {}
    if data.get("default_pose_out_of_limits"):  # V2 の import_robot が構造化して返した値
        m = [(r["joint"], r.get("value_as_printed", r.get("value")), *(r.get("limits_as_printed") or r.get("limits_in_sim"))) for r in data["default_pose_out_of_limits"]]
        text += "\ndefault positions out of the limits"
    if m and "default positions out of the limits" in text:
        rc = ctx.robot_config()
        gj = {j for g in rc.get("grippers") or [] for j in g.get("joints") or []}
        # Isaac Lab の文の値は小数 3 桁に丸めて表示される。限界ちょうどかは設定の値と URDF の限界で判定する（無ければ表示の値で、その旨を書く）
        lims = rc.get("joint_limits") or {}
        cfg_val = {}
        for g in rc.get("grippers") or []:
            cfg_val.update(g.get("open") or {})
        for k, v in (rc.get("default_pose") or {}).items():
            cfg_val.setdefault(k, v)
        rows = {}
        for n, v, lo, hi in m:
            cv, ul = cfg_val.get(n), lims.get(n)
            if cv is not None and ul and None not in ul[:2]:
                dist, basis = min(abs(float(cv) - ul[0]), abs(float(cv) - ul[1])), "設定の値と URDF の限界"
            else:
                dist, basis = min(abs(float(v) - float(lo)), abs(float(v) - float(hi))), "Isaac Lab の表示（小数 3 桁）"
            rows[n] = {"value_as_printed": float(v), "limits_as_printed": [float(lo), float(hi)], "configured_value": cv, "urdf_limits": ul,
                       "gripper_joint": n in gj, "at_limit": dist <= 1e-6, "at_limit_basis": basis}
        f = facts.add("初期位置が可動範囲の外と判定された関節（表示の値・範囲、設定の値、URDF の限界）", rows,
                      f"logs/latest_{ctx.skill}.json: " + ("data.default_pose_out_of_limits" if data.get("default_pose_out_of_limits") else "errors（Isaac Lab の ValueError）"))
        at_limit = all(r["at_limit"] for r in rows.values())
        f_at = facts.add("どの関節も、限界との差が 1e-6 以下（限界ちょうどの値が、変換の丸めで外と判定された）", at_limit, "computed: 各関節の at_limit_basis の値と限界の差", "computed")
        grip = all(r["gripper_joint"] for r in rows.values())
        f_g = facts.add("該当する関節はすべてグリッパの関節", grip, "computed: generated/robot_config.yaml: grippers[].joints", "computed")
        g = (rc.get("grippers") or [{}])[0]
        f_oc = facts.add("グリッパの開いた位置・閉じた位置（設定）", {"open": g.get("open"), "close": g.get("close")}, "generated/robot_config.yaml: grippers[]")
        c1 = _cand("gripper_value_at_limit", "グリッパの開いた（または閉じた）位置が関節の限界ちょうどで、Isaac Lab が初期位置を範囲の外と判定した。",
                   "supported" if (at_limit and grip) else "unknown", [f, f_at, f_g, f_oc] if (at_limit and grip) else [f], [],
                   how_to_check="表の値と限界を比べる。グリッパは開いた位置から始まる。",
                   fix="開閉の位置を限界のわずかに内側にする（project.yaml の robot.gripper_open_close、例: 限界から 1e-3 rad 内側）。"
                   "値はロボットの事実なのでユーザに確認する。または SimReady のグリッパに付け替える。",
                   rerun_from="configure_robot", ask_user=True)
        c2 = _cand("default_pose_out_of_limits", "arm の初期姿勢（robot.default_pose）が関節の可動範囲の外。",
                   "supported" if not grip else "not_supported", [f] if not grip else [], [f_g] if grip else [],
                   how_to_check="robot.default_pose と URDF の limit を比べる。", fix="robot.default_pose を範囲の中にする（ユーザに確認）。",
                   rerun_from="configure_robot", ask_user=True)
        return "import_robot.default_pose_out_of_limits", [c1, c2]
    # configure_task: グリッパの開きに入る物体が無い
    mo = re.search(r"グリッパの開き（([\d.]+) cm）に入る物体がありません", text)
    if mo:
        est = float(mo.group(1)) / 100
        f_e = facts.add("ツールが使った開き幅 [m]（直動の指は可動量の和、SimReady はカタログの値）", est, f"logs/latest_{ctx.skill}.json: errors")
        widths = {k: float(w) / 100 for k, w in re.findall(r"(\w+)（幅 ([\d.]+) cm）", "\n".join(ctx.last.warnings))}
        f_w = facts.add("除かれた物体と幅 [m]", widths, f"logs/latest_{ctx.skill}.json: warnings") if widths else None
        measured = None
        try:
            from urdf2vla.schema.robot import RobotConfig
            from urdf2vla.skills.scene import _measured_opening

            measured = _measured_opening(ctx.project, RobotConfig.model_validate(ctx.robot_config()))
        except Exception:  # noqa: BLE001
            measured = None
        if measured is None:
            ctx.unknown.append("指の衝突形状から開き幅を測れませんでした（SimReady、回転の指、または形状が読めない）。")
            sup1, by1, ag1 = "unknown", [f_e], []
            sup2, by2, ag2 = "unknown", [f_e] + ([f_w] if f_w else []), []
        else:
            f_m = facts.add("開いた姿勢での指の衝突形状のいちばん近い点どうしの間隔 [m]（URDF の順運動学とメッシュ）", measured,
                            "computed: urdf2vla.urdf.analysis.finger_gap（generated/robot_config.yaml の open、robot_metadata.yaml のメッシュ）", "computed")
            under = measured > est * 1.1
            from urdf2vla.skills.scene import GRASP_MARGIN

            fits = bool(widths) and min(widths.values()) <= measured - GRASP_MARGIN  # configure_task と同じ余裕
            sup1, by1, ag1 = ("supported", [f_e, f_m], []) if under else ("not_supported", [], [f_e, f_m])
            sup2, by2, ag2 = ("not_supported", [], [f_m] + ([f_w] if f_w else [])) if fits else ("supported", [f_m] + ([f_w] if f_w else []), [])
        c1 = _cand("opening_underestimated", "ツールの開き幅の推定（指の可動量の和）が、指の形から決まる実際の開き幅より小さい。", sup1, by1, ag1,
                   how_to_check="`urdf2vla view` で指を開き、指の腹どうしの距離を測る。実機の仕様の開き幅を見る。",
                   fix="実際の開き幅をユーザに確認し、`urdf2vla answer grippers.0.max_opening=<m>` で与える。", rerun_from="configure_task", ask_user=True)
        c2 = _cand("objects_too_wide", "選んだ物体が、このグリッパの実際の開き幅（から指の厚みの余裕を引いた幅）より大きい。", sup2, by2, ag2,
                   how_to_check="物体の幅と、実際の開き幅を比べる。", fix="project.yaml の task.objects に小さい物体（cube、lime など）を選ぶ。",
                   rerun_from="configure_task")
        return "configure_task.no_object_fits", [c1, c2]
    # inspect_robot: メッシュが見つからない
    mm = re.search(r"メッシュ (\d+) 件の場所が分かりません（例: ([^）]+)）", text)
    if mm:
        meta = ctx.yaml("generated/robot_metadata.yaml") or {}
        mdata = (ctx.last.data or {}).get("meshes") or {}
        unresolved = mdata.get("unresolved") or (meta.get("meshes") or {}).get("unresolved") or []
        resolved = (meta.get("meshes") or {}).get("resolved")
        resolved = resolved if isinstance(resolved, dict) else {}
        f_u = facts.add("場所が分からないメッシュ", unresolved, f"logs/latest_{ctx.skill}.json: data.meshes.unresolved")
        pkgs = sorted({u.split("/")[2] for u in unresolved if u.startswith("package://")})
        same_pkg_ok = {p: sum(1 for k in resolved if k.startswith(f"package://{p}/")) for p in pkgs}
        f_p = facts.add("同じ ROS パッケージで場所が分かったメッシュの数", same_pkg_ok, "generated/robot_metadata.yaml: meshes.resolved", "computed")
        # パッケージの場所が分かっているなら、そこに目的のファイルがあるかを直接見る
        exists = {}
        for u in unresolved:
            if not u.startswith("package://"):
                continue
            pkg, rel = u.split("/")[2], "/".join(u.split("/")[3:])
            ref = next(((k, v) for k, v in sorted(resolved.items()) if k.startswith(f"package://{pkg}/")), None)
            if ref:
                root = Path(ref[1][: len(ref[1]) - len("/".join(ref[0].split("/")[3:]))])
                exists[u] = (root / rel).exists()
        f_e = facts.add("分かったパッケージの場所に、そのファイルがあるか", exists, "computed: meshes.resolved のパスからパッケージの場所を求めて確認", "computed") if exists else None
        found_pkg = bool(pkgs) and all(v > 0 for v in same_pkg_ok.values())
        file_absent = bool(exists) and not any(exists.values())
        c1 = _cand("mesh_file_missing", "URDF が参照するメッシュのファイル名が誤っている、またはファイルが無い（パッケージの場所は分かっている）。",
                   "supported" if (found_pkg and (file_absent or not exists)) else "unknown",
                   [f_u, f_p] + ([f_e] if f_e else []) if found_pkg else [f_u], [],
                   how_to_check="表のファイルが、同じパッケージの meshes ディレクトリにあるか（名前の誤り）を見る。",
                   fix="URDF のファイル名を直す、または足りないメッシュを置く（URDF の修正はユーザが決める）。", rerun_from="inspect_robot", ask_user=True)
        c2 = _cand("package_path_missing", "ROS パッケージの場所が分からない（project.yaml の robot.package_paths が足りない）。",
                   "not_supported" if found_pkg else "supported" if pkgs else "unknown",
                   [] if found_pkg else [f_u, f_p], [f_p] if found_pkg else [],
                   how_to_check="同じパッケージの他のメッシュは見つかっているかを見る。", fix="robot.package_paths にパッケージの親ディレクトリを足す。",
                   rerun_from="inspect_robot")
        return "inspect_robot.mesh_missing", [c1, c2]
    # convert_dataset: V2 の事前検査が返した問題の一覧（何も書き出していない）
    if data.get("dataset_problems"):
        probs = data["dataset_problems"]
        kinds = sorted({q["problem"] for q in probs})
        f_p = facts.add("事前検査で見つかった問題（種類ごとの数）", {k: sum(1 for q in probs if q["problem"] == k) for k in kinds},
                        f"logs/latest_{ctx.skill}.json: data.dataset_problems")
        f_d = facts.add("問題のあるデモの数 / 問題の総数", {"demos": len(data.get("affected_demos") or []), "problems": data.get("dataset_problem_count")},
                        f"logs/latest_{ctx.skill}.json: data.affected_demos, data.dataset_problem_count")
        f_1 = facts.add("最初の問題", probs[0], f"logs/latest_{ctx.skill}.json: data.dataset_problems[0]")
        kind = {"missing_key": "missing_key", "frame_count": "frame_count_mismatch"}.get(kinds[0], "dimension_mismatch") if len(kinds) == 1 else "precheck"
        cid = {"missing_key": "dataset_missing_camera", "frame_count": "dataset_frames_mismatch"}.get(kinds[0], "dataset_content_mismatch") if len(kinds) == 1 else "dataset_content_mismatch"
        c = [_cand(cid, "HDF5 の中身が、記録に使った設定・今の設定（vla_interface・カメラ）と合わない（記録の後の設定の変更、データの編集・破損、記録の途中の欠け）。",
                   "supported", [f_p, f_d, f_1], [],
                   how_to_check="HDF5 の /data の属性（vla_interface・cameras）と今の設定を比べる。同じなら HDF5 の中身が壊れている。",
                   fix="記録したときの設定に戻すか、別の --dataset 名で記録し直す。問題のデモだけを除いて変換はしない。", rerun_from="collect_dataset")]
        return f"convert_dataset.{kind}", c
    # collect_dataset: 既存の HDF5 と設定が違う（V2 は追記せずに止める）
    if data.get("append_mismatch"):
        f_m = facts.add("記録済みのデモの属性と今の設定で違う項目", {m["key"]: m["fields"] or m["problem"] for m in data["append_mismatch"]},
                        f"logs/latest_{ctx.skill}.json: data.append_mismatch")
        f_n = facts.add("既存のデモの数", data.get("existing_demos"), f"logs/latest_{ctx.skill}.json: data.existing_demos")
        return "collect_dataset.append_mismatch", [_cand(
            "config_changed_since_recording", "同じ名前のデータセットを、前と違う設定で記録しようとした（そのまま足すと設定の違うデモが混ざる）。",
            "supported", [f_m, f_n], [], how_to_check="違う項目が、意図して変えた設定かを確かめる。",
            fix="新しい設定なら別の名前（--dataset <新しい名前>）で記録する。前の設定で続けるなら設定を戻す。古いファイルは消さずに移す。",
            rerun_from="collect_dataset")]
    # convert_dataset: 状態・行動の次元
    md = re.search(r"(demo_\d+): state \((\d+), (\d+)\) / action \((\d+), (\d+)\) が vla_interface と合いません", text)
    if md:
        exp_s, exp_a = vla_dims(ctx)
        f_d = facts.add("データの次元（デモ、状態、行動）", {"demo": md.group(1), "state_dim": int(md.group(3)), "action_dim": int(md.group(5))}, f"logs/latest_{ctx.skill}.json: errors")
        f_e = (facts.add("今の設定の次元（状態、行動）", {"state_dim": exp_s, "action_dim": exp_a},
                         "computed: generated/vla_interface.yaml の state.groups・action.groups から schema（VlaInterface.dimension）で計算", "computed")
               if exp_s is not None else None)
        c = [_cand("dataset_content_mismatch", "HDF5 の中身の次元が、記録に使った設定・今の設定と合わない（データの破損・編集、または設定の変更）。",
                   "supported" if exp_s is not None and (exp_s, exp_a) != (int(md.group(3)), int(md.group(5))) else "unknown", [f_d] + ([f_e] if f_e else []), [],
                   how_to_check="HDF5 の /data の属性（state_names・action_names）と今の vla_interface を比べる。同じなら HDF5 の中身が壊れている。",
                   fix="属性も今の設定と違うなら、記録したときの設定に戻すか記録し直す。属性が今の設定と同じなら、そのデータセットは使わず記録し直す（別の --dataset 名）。",
                   rerun_from="collect_dataset")]
        ctx.unknown.append("診断は HDF5 を開かない（ホストに h5py が無いことがある）ため、記録したときの属性（state_names・action_names）と"
                           "今の設定が同じか（データの破損か、設定の変更か）は確かめていない。")
        return "convert_dataset.dimension_mismatch", c
    mk = re.search(r"object '([^']+)' doesn't exist", text)
    if mk:
        cams = [c.get("name") for c in (ctx.yaml("generated/cameras.yaml") or {}).get("cameras") or []]
        f_k = facts.add("HDF5 で開けなかったキー", mk.group(1), f"logs/latest_{ctx.skill}.json: errors（h5py の KeyError）")
        f_c = facts.add("今の設定のカメラ", cams, "generated/cameras.yaml: cameras[].name")
        in_cfg = mk.group(1) in cams
        c = [_cand("dataset_missing_camera", "HDF5 に、設定にあるカメラの画像が無い（記録の後にカメラの設定を変えた、またはデータを編集・破損した）。",
                   "supported" if in_cfg else "unknown", [f_k, f_c], [],
                   how_to_check="HDF5 の各デモの obs/images にあるキーを見る（h5ls）。cameras.yaml を記録のときから変えたかを見る。",
                   fix="記録したときのカメラ設定に戻すか、記録し直す（別の --dataset 名）。", rerun_from="collect_dataset")]
        return "convert_dataset.missing_key", c
    mf = re.search(r"(demo_\d+): 画像 (\S+) のフレーム数 (\d+) が step 数 (\d+) と合いません", text)
    if mf:
        f = facts.add("フレーム数と step 数", {"demo": mf.group(1), "camera": mf.group(2), "frames": int(mf.group(3)), "steps": int(mf.group(4))}, f"logs/latest_{ctx.skill}.json: errors")
        return "convert_dataset.frame_count_mismatch", [_cand(
            "dataset_frames_mismatch", "記録の途中で画像が欠けた・増えた、またはデータを編集・破損した。", "supported", [f], [],
            how_to_check="該当するデモの画像と状態の長さを見る。", fix="そのデータセットは使わず、記録し直す（別の --dataset 名）。該当デモだけを除く変換はしない。",
            rerun_from="collect_dataset")]
    mv = re.search(r"urdf2vla_format (\d+)", text)
    if mv:
        f = facts.add("HDF5 の形式の版", int(mv.group(1)), f"logs/latest_{ctx.skill}.json: errors")
        return "convert_dataset.format_version", [_cand(
            "old_dataset_format", "古い版の urdf2vla で記録したデータ（形式が違う）。", "supported", [f], [],
            how_to_check="HDF5 の /data の urdf2vla_format 属性を見る。", fix="今の版の collect_dataset で記録し直す。", rerun_from="collect_dataset")]
    # train_vla: 失敗（ログの末尾を見る）
    if ctx.skill == "train_vla":
        oom = re.search(r"(CUDA out of memory[^\n]{0,200}|OutOfMemoryError[^\n]{0,200})", ctx.log_tail)
        fnf = re.search(r"FileNotFoundError: [^\n]{0,200}", text + "\n" + ctx.log_tail)
        if oom:
            f = facts.add("学習のログに GPU メモリ不足の行がある", oom.group(1).strip(), f"{ctx.last.log}（末尾）")
            data = ctx.last.data or {}
            fg = facts.add("この GPU と、ツールが必要とするメモリ", {k: data.get(k) for k in ("gpu", "gpu_memory_gb", "required_gb") if k in data}, f"logs/latest_{ctx.skill}.json: data") if data else None
            return "train_vla.out_of_memory", [_cand(
                "gpu_memory", "GPU のメモリが学習に足りない。", "supported", [f] + ([fg] if fg else []), [],
                how_to_check="nvidia-smi で GPU のメモリと他のプロセスを見る。", fix="training/ のジョブ一式を大きな GPU のマシンで実行する（train.sh）。--force-local で無理に学習しない。",
                rerun_from="train_vla")]
        if fnf:
            f = facts.add("ファイルが見つからない", fnf.group(0), f"logs/latest_{ctx.skill}.json: errors / ログ")
            return "train_vla.file_not_found", [_cand(
                "missing_project_dir", "プロジェクトに必要なディレクトリ（build/ など）が無い。", "supported", [f], [],
                how_to_check="エラーのパスのディレクトリがあるかを見る。", fix="プロジェクトを init から作るか、足りないディレクトリを作って再実行する。", rerun_from="train_vla")]
    return "", []


# --------------------------------------------------------------------------- 入口


def build_diagnosis(project: Project, skill: str, last: SkillResult, log_tail: str, phase: int | None, pattern_findings: list[dict]) -> dict:
    ctx = Ctx(project, skill, last, log_tail)
    facts = Facts()
    for i, e in enumerate(last.errors):
        facts.add("工程のエラー", e[:600], f"logs/latest_{skill}.json: errors[{i}]")
    report_name = {"import_robot": "import_report.yaml", "launch_sim": "launch_report.yaml", "setup_teleoperation": "teleop_report.yaml",
                   "collect_dataset": "collect_report.yaml", "convert_dataset": "convert_report.yaml"}.get(skill)
    report = ctx.report(report_name) if report_name else {}
    failed = failed_checks(report) if (report and last.status == "error") else []
    # 報告が前の実行のもの（このエラーが検査の失敗でない）ことがあるので、エラー文に名前が出る検査だけを使う
    failed = [c for c in failed if any(c["name"] in e for e in last.errors)] or (failed if not last.errors else [])
    candidates: list[dict] = []
    kinds: list[str] = []
    by_kind = {}
    for c in failed:
        by_kind.setdefault(c["name"].split(":")[0], []).append(c)
    if "grasp_hold" in by_kind or "grasp_opening" in by_kind:
        kinds.append(f"{skill}.grasp")
        candidates += analyze_grasp(ctx, facts, by_kind.get("grasp_hold", []) + by_kind.get("grasp_opening", []), report_name)
    if "camera_alive" in by_kind:
        kinds.append(f"{skill}.camera_frozen")
        candidates += analyze_camera(ctx, facts, by_kind["camera_alive"], report_name)
    if "joint_limits_hold" in by_kind:
        kinds.append(f"{skill}.gripper_limits")
        candidates += analyze_joint_limits(ctx, facts, by_kind["joint_limits_hold"], report_name)
    if "ik_direction" in by_kind:
        kinds.append(f"{skill}.ik_direction")
        candidates += analyze_ik_direction(ctx, facts, by_kind["ik_direction"])
    if "first_frame_fresh" in by_kind:
        kinds.append(f"{skill}.first_frame_stale")
        candidates += analyze_first_frame(ctx, facts, by_kind["first_frame_fresh"])
    rest = [c for k, v in by_kind.items() if k not in ("grasp_hold", "grasp_opening", "camera_alive", "joint_limits_hold", "ik_direction", "first_frame_fresh") for c in v]
    if rest:
        kinds.append(f"{skill}.check_failed")
        candidates += analyze_generic_checks(ctx, facts, rest, report_name)
    if not failed:
        kind, cands = analyze_errors(ctx, facts)
        if kind:
            kinds.append(kind)
            candidates += cands
    # 既知のログのパターン（V1 の findings）: 一致した文言を事実として、原因は候補（未確認）として添える
    for f in pattern_findings:
        if any(c["id"] == f"log_pattern:{f['id']}" for c in candidates):
            continue
        fid = facts.add(f"ログに既知のパターン '{f['id']}' の文言がある", f.get("evidence", "")[:300], f"logs/latest_{skill}.json と {last.log or 'ログ'}")
        candidates.append(_cand(f"log_pattern:{f['id']}", f["cause"], "supported" if not candidates else "unknown", [fid], [],
                                how_to_check="ログの該当箇所を見る。", fix=f["fix"], rerun_from=skill))
    if not candidates:
        ctx.unknown.append("記録から原因の候補を出せませんでした。エラー文とログの末尾をユーザに見せてください。")
    candidates.sort(key=lambda c: SUPPORT_ORDER[c["support"]])  # 安定ソート: 同じ支持の中は解析の順
    top = next((c for c in candidates if c["support"] == "supported"), None)
    rerun = (top or {}).get("rerun_from") or skill
    from urdf2vla.registry import PIPELINE

    later = PIPELINE[PIPELINE.index(rerun) + 1 : PIPELINE.index(skill) + 1] if rerun in PIPELINE and skill in PIPELINE and PIPELINE.index(rerun) < PIPELINE.index(skill) else []
    if top:
        action = ("ユーザに確認してから直す: " if top["fix_requires_user"] else "直す: ") + top["fix"]
        safe_when = "候補「" + top["cause"] + "」を確かめ方（how_to_check）で確かめた後。確かめずに同じ工程を繰り返さない。"
    else:
        action = "直さずに確かめる: 候補の how_to_check を上から順に行い、結果をユーザに見せる。"
        safe_when = "原因が分かるまで、同じ工程をそのまま繰り返さない（結果は変わらない）。"
    return {
        "failure_kind": " + ".join(kinds) if kinds else f"{skill}.unknown",
        "stage": {"skill": skill, "phase": phase, "failed_checks": [c["name"] for c in failed]},
        "observed": facts.items,
        "candidates": candidates,
        "unknown": ctx.unknown,
        "next_safe_action": {
            "action": action,
            "rerun_from": rerun,
            "then_rerun": later,
            "safe_to_rerun_when": safe_when,
            "side_effects": SIDE_EFFECTS.get(rerun, ""),
        },
    }
