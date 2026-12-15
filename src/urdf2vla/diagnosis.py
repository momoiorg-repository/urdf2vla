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


# データを記録し直す工程。記録し直す直し方は、記録済みのデモを使わなくするので、いつもユーザに確認してから当てる
RERECORD_STEPS = ("collect_dataset", "record_source_demos", "generate_mimic")


def _cand(cid: str, cause: str, support: str, supported_by=(), against=(), how_to_check: str = "", fix: str = "",
          rerun_from: str | None = None, ask_user: bool = False) -> dict[str, Any]:
    if rerun_from in RERECORD_STEPS:
        ask_user = True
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
        if not hasattr(self, "_model"):
            self._model = self._load_urdf()
        return self._model

    def _load_urdf(self):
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


def vla_dims(ctx: Ctx) -> tuple[int | None, int | None]:
    """generated/vla_interface.yaml の状態・行動の次元（schema の VlaInterface で計算）。読めなければ (None, None) と unknown。
    ファイルの形は state.groups（state.names というキーは無い）。"""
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
                           fix=f"overrides.robot.asset.solver_position_iterations を既定（{default_it}）以上に戻す。", rerun_from="configure_robot")
        else:
            # 既定のままなら、反復回数を原因とする根拠は無い。修正としては出さず、他の候補をすべて否定した後の確かめ方だけを書く（以前は修正として勧めていた）
            solver = _cand("solver_iterations_low", "物理の接触を解く反復回数が足りず、指が物体にめり込む・滑る（既定のままで、根拠は無い）。", "unknown", [], [f_it],
                           how_to_check="反復回数は既定のままで、これを原因とする根拠は記録に無い。ほかの候補（開閉の向き・力の上限・指の衝突形状・物体の重さ）の確かめ方を先に行う。",
                           fix="", rerun_from="configure_robot")
        cands.append(solver)
    # (e) 指の衝突形状: URDF の指の link に <collision> が無いと、シミュレーションでは物体に触れない（形だけ見えて、すり抜ける）
    model = ctx.urdf_model() if not simready else None
    if model is not None:
        from urdf2vla.diagnosis_evidence import finger_collision_counts, prior_warnings

        counts = finger_collision_counts(model, g)
        warn_ids = prior_warnings(ctx, facts, "grasp")
        if counts:
            f_col = facts.add("グリッパの関節の先の link ごとの衝突形状（<collision>）の数", counts, "computed: build/robot.urdf の grippers[].joints の先の link", "computed")
            none = all(v == 0 for v in counts.values())
            cands.insert(0, _cand(
                "finger_collision_missing", "グリッパの指（関節の先の link）に衝突形状が無く、シミュレーションで指が物体に触れない（すり抜ける）。",
                "supported" if none else "not_supported", [f_col] + warn_ids if none else [], [] if none else [f_col],
                how_to_check="URDF の指の link に <collision> があるかを見る。`urdf2vla view` で衝突形状を表示して指に形があるかを見る。",
                fix="URDF の指の link に衝突形状（<collision>、見た目のメッシュか箱）を足す。URDF の修正はユーザーが決める。",
                rerun_from="inspect_robot", ask_user=True))
    # (f) 物体の重さと指の力: 持ち上げるのに要る摩擦係数 μ = m·g / (指の数 × 指の力)。現実の上限（約 1）を超えるなら指の力では持てない
    from urdf2vla.diagnosis_evidence import MU_REALISTIC, grip_budget, user_settings

    us = user_settings(ctx, facts, ("overrides.task.objects", "robot.effort_limits", "overrides.robot.actuators"), leaves=("mass", "effort_limits", "effort_limit"))
    budget = grip_budget(ctx.task().get("objects") or [], g, acts, model if model is not None else ctx.urdf_model()) if not simready else None
    if budget:
        f_b = facts.add("物体を指の力で持ち上げるのに要る摩擦係数 μ = m·g / (指の数 × 指の力)（物体ごと）", budget,
                        "computed: generated/task.yaml の objects[].mass、generated/robot_config.yaml の actuators[].effort_limit（無ければ URDF の effort）", "computed")
        heavy = {k: v for k, v in budget.items() if v["mu_required"] is not None and v["mu_required"] > MU_REALISTIC}
        mass_user = [fid for k, fid in us.items() if ".mass" in k]
        eff_user = [fid for k, fid in us.items() if "effort" in k]
        cause = "物体が指の力に対して重すぎる（持ち上げるのに要る摩擦係数が 1 を超える）。"
        if heavy and mass_user and not eff_user:
            cause += "質量はユーザーが project.yaml に設定した値。"
        cands.insert(0, _cand(
            "object_too_heavy_for_grip", cause, "supported" if heavy else "not_supported", [f_b] + (mass_user + eff_user if heavy else []), [] if heavy else [f_b],
            how_to_check="物体の実物の質量と、グリッパの仕様の把持力を比べる。",
            fix=("project.yaml の overrides.task.objects[].mass を実物の質量にする（ユーザーに確認）。" if mass_user and not eff_user else
                 "物体の質量の設定と、指の力の上限（robot.effort_limits・URDF の effort）のどちらが実物と違うかをユーザーに確認して直す。"),
            rerun_from="configure_task" if mass_user and not eff_user else "configure_robot", ask_user=True))
        if heavy and eff_user:
            for c in cands:
                if c["id"] == "grip_force_low" and c["support"] == "supported":
                    c["supported_by"].append(f_b)
    # (d) 物体の幅と指の開き
    for c in grasp:
        d = c.get("detail") or {}
        if "finger_opening_m" in d and "object_width_m" in d and d["finger_opening_m"] <= 1e-6:
            fid = facts.add("指の開きが 0 m（指が物体の幅まで開いていない、または物体の外で閉じている）", d, f"build/{report_name}: checks[{c['name']}]", "computed")
            if inv_support == "supported":
                cands[0]["supported_by"].append(fid)
    cands.append(_cand(
        "other_physics", "上の候補では説明できない物理の設定（摩擦・関節のゲイン・物体のアセットの質量）。", "unknown", [], [],
        how_to_check="上の候補が否定されたら、import_robot の報告の gripper_motion と、物体ごとの失敗の差（" + f_ratio + "）を見る。",
        fix="", rerun_from="launch_sim"))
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
    collect_frozen = [c for c in checks if c["name"] == "camera_frames_updated"]
    if collect_frozen:
        # collect の記録中に画像が止まった。launch_sim の検査（カメラごとに画像が変わるか）に通っていれば、カメラ自体は画像を作れている
        fz = facts.add("記録中に画像が更新されなかった step の数", collect_frozen[0].get("detail"), f"build/{report_name}: checks[camera_frames_updated]")
        launch_cams = [c for c in (ctx.report("launch_report.yaml").get("checks") or []) if c.get("name", "").startswith("camera_alive")]
        f_l = facts.add("launch_sim の検査 camera_alive の結果（カメラごと）", {c["name"]: c.get("ok") for c in launch_cams},
                        "build/launch_report.yaml: checks[camera_alive:*]") if launch_cams else None
        cams_ok = bool(launch_cams) and all(c.get("ok") for c in launch_cams)
        if rf is False:
            cands.append(_cand("render_not_updated", "RTX カメラが env.step 内の描画で更新されていない（環境によって起きる）。",
                               "supported" if cams_ok else "unknown", [fz, f_rf] + ([f_l] if cams_ok else []), [],
                               how_to_check="launch_sim の camera_alive に通っていたか（カメラは画像を作れるか）を見る。",
                               fix="overrides.task.render_fix: true にして configure_task から再実行する（制御周期が変わることをユーザに伝える）。",
                               rerun_from="configure_task"))
        cands.append(_cand("camera_source", "カメラの画像を作る部分（取付・prim・画像の取り出し）が止まっている。",
                           "not_supported" if cams_ok else "unknown", [fz], [f_l] if cams_ok else [],
                           how_to_check="launch_sim のスナップショット（snapshots/）で各カメラの画像が変わるかを見る。", fix="", rerun_from="configure_camera"))
        return cands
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


MOVED_ENOUGH = 0.8  # 手先の移動の大きさ（指令の方向と、それ以外を合わせた距離）が指令のこの割合以上なら「動いた」
REVERSED = 0.5  # 指令の向きの移動が、指令の距離のこの割合より大きく負なら「逆向き」


def classify_motion(detail: dict) -> str | None:
    """1 軸の検査の結果を分ける: reversed（逆向きに動いた）/ wrong_axis（十分動いたが別の向き）/ short（十分に動けない）/ ok。
    符号・軸の誤りなら手先は指令と同じくらい動く（向きが違う）。届く範囲の端・特異姿勢・関節の限界では、どの向きにも十分に動けない。"""
    m, cmd, off = detail.get("moved_along_m"), detail.get("commanded_m"), detail.get("off_axis_m")
    if m is None or not cmd:
        return None
    total = math.hypot(m, off or 0.0)
    if m < -REVERSED * cmd:
        return "reversed"
    if total < MOVED_ENOUGH * cmd:
        return "short"
    if off is not None and abs(off) > abs(m):
        return "wrong_axis"
    return "ok"


def analyze_ik_direction(ctx: Ctx, facts: Facts, checks: list[dict]) -> list[dict]:
    from urdf2vla.diagnosis_evidence import prior_warnings, user_settings

    rep = ctx.report("teleop_report.yaml")
    motions = rep.get("motions") or {}
    fids = [facts.add(f"検査 {c['name']} に失敗", c.get("detail"), f"build/teleop_report.yaml: checks[{c['name']}]") for c in checks]
    if motions:
        facts.add("すべての軸の指令と移動 [m]", motions, "build/teleop_report.yaml: motions")
    kinds = {c["name"]: classify_motion(c.get("detail") or {}) for c in checks}
    f_kind = facts.add("軸ごとの動き方（reversed 逆向き / wrong_axis 十分動いたが別の向き / short 指令の 8 割まで動けない）", kinds,
                       "computed: build/teleop_report.yaml の moved_along_m・off_axis_m・commanded_m（動いた距離 = √(moved_along² + off_axis²)）", "computed")
    label = [c for c in (rep.get("checks") or []) if c.get("name", "").startswith("action_label") and not c.get("ok")]
    f_label = facts.add("行動ラベル（IK の関節目標）と関節の状態の差が大きい", label[0].get("detail"), f"build/teleop_report.yaml: checks[{label[0]['name']}]") if label else None
    us = user_settings(ctx, facts, ("robot.default_pose", "overrides.robot.base_pose", "overrides.task.home_tcp", "overrides.task.table"))
    warn = prior_warnings(ctx, facts, "ik")
    wrong = [n for n, k in kinds.items() if k in ("reversed", "wrong_axis")]
    short = [n for n, k in kinds.items() if k == "short"]
    if wrong and not short:
        sign_sup, sign_by, sign_against = "supported", fids + [f_kind], []
    elif short and not wrong:
        sign_sup, sign_by, sign_against = "not_supported", [], [f_kind]
    else:
        sign_sup, sign_by, sign_against = "unknown", [f_kind] if wrong else [], [f_kind] if short else []
    cands = [_cand("ik_sign_or_axis", "teleop の指令の向き（軸・符号）と手先の動きが合っていない。", sign_sup, sign_by, sign_against,
                   how_to_check="逆向き（reversed）か、十分に動いて別の向き（wrong_axis）の軸があるかを見る。approach_axis と base_pose の向きを見る。",
                   fix="指令の向きを作る設定（arms[].approach_axis、base_pose、teleop の軸の対応）を確かめる。ロボットの向きはユーザに確認する。",
                   rerun_from="configure_robot", ask_user=True)]
    # 十分に動けない: 届く範囲の端（腕がほぼ伸び切り）か、関節の限界・特異姿勢。ホストの IK で指令の先に届くかと腕の伸び具合を調べる
    reach_sup, reach_by, reach_against = "unknown", [], []
    pose_user = [fid for k, fid in us.items() if "default_pose" in k]
    src = (ctx.robot_config().get("provenance") or {}).get("default_pose")
    if src:
        f_src = facts.add("初期姿勢の出どころ（user = ユーザーの指定・回答、inferred = ツールの提案、default = 既定）", src,
                          "generated/robot_config.yaml: provenance.default_pose")
        if src != "user":
            pose_user = []
        else:
            pose_user.append(f_src)
    if short:
        res = _reach_along(ctx, [c for c in checks if c["name"] in short])
        if res is not None:
            f_r = facts.add("初期姿勢の手先の位置から、指令した移動の先に手先を真下に向けたまま届くか（ホストの IK）", res,
                            "computed: URDF の順運動学（generated/robot_config.yaml の default_pose）と urdf2vla.urdf.reach.ReachChecker", "computed")
            judged = [r for r in res.values() if r["start_reachable"]]  # 初期姿勢の手先そのものが真下向きで解けないなら、この方法では判断しない
            if any(not r["reachable"] for r in judged):
                reach_sup, reach_by = "supported", [f_kind, f_r] + pose_user + ([f_label] if f_label else [])
            elif judged:
                # 届く解があっても、特異姿勢の近くではシミュレータの微分 IK が動き切れないことがある。否定はしない
                reach_sup, reach_against = "unknown", [f_r]
                ctx.unknown.append("ホストの IK では指令の先に届くが、シミュレータの IK が動き切れない理由（関節の可動範囲・特異姿勢・IK の設定）は、"
                                   "記録からは区別できない。")
            else:
                reach_by = [f_kind]
                ctx.unknown.append("初期姿勢の手先が真下を向いていないため、ホストの IK（手先を真下に向ける）では届く範囲を判断できない。")
        else:
            reach_by = [f_kind]
        reach_by += [w for w in warn if w not in reach_by]
    elif wrong:
        reach_sup, reach_against = "not_supported", [f_kind]
    fix_reach = ("初期姿勢（robot.default_pose）はユーザーが設定した値なので、まずそれを見直す（`urdf2vla answer robot.default_pose=suggested` で提案の姿勢に戻す、"
                 "または `urdf2vla view` で姿勢を保存し直す）。" if pose_user else
                 "台・物体を腕の内側へ寄せる（overrides.task）か、初期姿勢（robot.default_pose）を見直す。")
    cands.append(_cand("near_reach_limit", "作業の構えの手先が腕の届く範囲の端（腕がほぼ伸び切った姿勢）にあり、指令した向きに動き切れない。", reach_sup, reach_by, reach_against,
                       how_to_check="`urdf2vla view` で作業の構えの姿勢と台の位置を見る。初期姿勢がどこから来たか（提案・ユーザーの回答）を見る。",
                       fix=fix_reach, rerun_from="configure_robot" if pose_user else "configure_task", ask_user=bool(pose_user)))
    if short and reach_sup != "supported":
        cands.append(_cand("joint_limit_or_singularity", "指令の向きに動くと関節の可動範囲の端・特異姿勢に近づく。", "unknown", [f_kind], [],
                           how_to_check="import_robot の報告の初期姿勢と各関節の可動範囲を比べる。", fix="",
                           rerun_from="configure_robot", ask_user=True))
    return cands


def _reach_along(ctx: Ctx, checks: list[dict]) -> dict | None:
    """teleop の検査は、初期姿勢（env.reset の姿勢 = robot_config の default_pose）の手先から軸ごとに動かす（sim/teleop_check.py）。
    その手先の位置（URDF の順運動学）から指令の先へ、手先を真下に向けたまま届くかをホストの IK で調べる。"""
    try:
        from urdf2vla.schema.robot import RobotConfig
        from urdf2vla.urdf.reach import DOWN, ReachChecker
    except Exception:  # noqa: BLE001
        return None
    rc = ctx.robot_config()
    model = ctx.urdf_model()
    if not rc or model is None:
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
        cmd = (c.get("detail") or {}).get("commanded_m")
        if arm is None or not cmd:
            continue
        rcheck = ReachChecker(model, cfg, arm)
        q0 = [float((cfg.default_pose or {}).get(j, 0.0)) for j in arm.joints]
        p0, a0 = rcheck._fk(q0)
        tilt = math.degrees(math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(a0, DOWN))))))
        k = "xyz".index(axis[1])
        target = list(p0)
        target[k] += cmd if axis[0] == "+" else -cmd
        out[c["name"]] = {"from_tcp_at_default_pose": [round(v, 4) for v in p0], "to": [round(v, 4) for v in target],
                          "hand_tilt_from_down_deg": round(tilt, 1),
                          "start_reachable": bool(_reachable(rcheck, p0)), "reachable": bool(_reachable(rcheck, target))}
    return out or None


def _reachable(rcheck, p) -> bool:
    return bool(rcheck.reachable(tuple(p)))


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


def task_reach(ctx: Ctx) -> dict | None:
    """タスクで手先が届くべき点（configure_task の reach_points と同じ作り方）に、手先を真下に向けて届くか（ホストの IK）。"""
    try:
        from urdf2vla.schema.robot import RobotConfig
        from urdf2vla.schema.task import TaskConfig
        from urdf2vla.skills.scene import APPROACH_HEIGHT, PLACE_HEIGHT_OFFSET
        from urdf2vla.urdf.reach import ReachChecker
    except Exception:  # noqa: BLE001
        return None
    rc, task = ctx.robot_config(), ctx.task()
    model = ctx.urdf_model()
    if not rc or not task or model is None:
        return None
    try:
        cfg, t = RobotConfig.model_validate(rc), TaskConfig.model_validate(task)
    except Exception:  # noqa: BLE001
        ctx.unknown.append("生成された設定を schema で読めなかったため、届く範囲は調べていません。")
        return None
    if len(cfg.arms) != 1:
        return None
    top = t.table.top_z
    half = max(o.size[2] for o in t.objects) / 2
    place_z = top + (t.target.size[2] if t.target.is_container else 0.0) + half + PLACE_HEIGHT_OFFSET
    tx, ty = t.target.pos
    grasp_z = top + 0.03
    pts = {
        "置き場所（置く高さ）": (tx, ty, place_z),
        "置き場所の真上（近づく高さ）": (tx, ty, place_z + APPROACH_HEIGHT),
        "物体の範囲の奥の角（掴む高さ）": (t.spawn_x[1], t.spawn_y[0], grasp_z),
        "物体の範囲の手前の角（掴む高さ）": (t.spawn_x[0], t.spawn_y[1], grasp_z),
        "物体の範囲の上（近づく高さ）": (t.spawn_x[1], t.spawn_y[1], grasp_z + APPROACH_HEIGHT),
    }
    rch = ReachChecker(model, cfg, cfg.arms[0])
    return {k: {"point": [round(v, 3) for v in p], "reachable": bool(rch.reachable(p))} for k, p in pts.items()}


def analyze_collect_no_success(ctx: Ctx, facts: Facts, rep: dict) -> tuple[str, list[dict]]:
    from urdf2vla.diagnosis_evidence import (
        collect_summary,
        prior_warnings,
        user_settings,
    )

    summ = collect_summary(rep) or {}
    f_s = facts.add("記録の試行のまとめ（結果・止まった段階・持ち上げた高さ・置き場所までの距離）", summ,
                    "computed: build/collect_report.yaml: episodes（scripted_phase、object_lift_m、object_to_target_m、outcome）", "computed")
    phases = summ.get("stopped_at_phase") or {}
    top_phase = max(phases, key=phases.get) if phases else None
    ph = int(top_phase.split(":")[0]) if top_phase else None
    n_eps = summ.get("episodes") or 0
    carried = (summ.get("carried_lifted_object") or 0) * 2 > n_eps  # 半分を超えるエピソードが、持ち上げて運ぶ段階まで進んだ
    us = user_settings(ctx, facts, ("overrides.task.target.pos", "overrides.task.table", "overrides.task.spawn_x", "overrides.task.spawn_y", "robot.default_pose"))
    warn = prior_warnings(ctx, facts, "collect")
    reach = task_reach(ctx)
    f_r = facts.add("タスクの点に手先を真下に向けて届くか（ホストの IK）", reach,
                    "computed: urdf2vla.urdf.reach.ReachChecker（generated/robot_config.yaml、generated/task.yaml の target・spawn・table。configure_task の reach_points と同じ点）",
                    "computed") if reach else None
    tgt_unreach = bool(reach) and any(not v["reachable"] for k, v in reach.items() if k.startswith("置き場所"))
    obj_unreach = bool(reach) and any(not v["reachable"] for k, v in reach.items() if k.startswith("物体"))
    tgt_user = [fid for k, fid in us.items() if "target" in k or "table" in k]
    cands = []
    at_place = carried
    cands.append(_cand(
        "target_unreachable", "置き場所（またはその真上）に手先が届かず、物体を運べない。",
        "supported" if at_place and tgt_unreach else ("not_supported" if reach and not tgt_unreach else "unknown"),
        ([f_s] + ([f_r] if f_r else []) + tgt_user) if at_place and tgt_unreach else ([f_s] if at_place else []), [f_r] if reach and not tgt_unreach else [],
        how_to_check="`urdf2vla view` で置き場所と腕の届く範囲を見る。表の置き場所の点が届くかを見る。",
        fix=("置き場所（project.yaml の overrides.task.target.pos、台）はユーザーが設定した値なので、腕の届く範囲に戻す。" if tgt_user else
             "置き場所を腕の届く範囲に置く（configure_task の自動の配置に戻すか、overrides.task.target.pos を内側へ）。"),
        rerun_from="configure_task", ask_user=bool(tgt_user)))
    early = ph is not None and ph <= 1
    cands.append(_cand(
        "object_unreachable", "物体の置かれる範囲（またはその上）に手先が届かず、掴めない。",
        "supported" if early and obj_unreach else ("not_supported" if reach and not obj_unreach else "unknown"),
        [f_s] + ([f_r] if f_r else []) if early and obj_unreach else ([f_s] if early else []), [f_r] if reach and not obj_unreach else [],
        how_to_check="`urdf2vla view` で物体の範囲と腕の届く範囲を見る。", fix="物体の範囲（overrides.task.spawn_x・spawn_y）を腕の届く範囲にする。",
        rerun_from="configure_task"))
    grasp_stage = ph is not None and ph >= 2 and not carried
    cands.append(_cand(
        "grasp_fails_during_collect", "掴む・持ち上げる段階で物体を保持できていない（把持の問題）。", "unknown" if grasp_stage else "not_supported",
        [f_s] + warn if grasp_stage else [], [] if grasp_stage else [f_s],
        how_to_check="launch_sim の把持の検査（grasp_hold）が通っていたか、episodes の object_lift_m を見る。", fix="", rerun_from="launch_sim"))
    return "collect_dataset.no_success", cands


# ---- エラー文の解析（工程が例外・エラーで止まったとき）


def analyze_errors(ctx: Ctx, facts: Facts) -> tuple[str, list[dict]]:
    errs = list(ctx.last.errors)
    text = "\n".join(errs)
    # import_robot: 初期位置が関節の可動範囲の外
    m = re.findall(r"'([^']+)':\s*([-\d.eE+]+)\s+not in\s+\[([-\d.eE+]+),\s*([-\d.eE+]+)\]", text)
    data = ctx.last.data or {}
    if data.get("default_pose_out_of_limits"):  # import_robot が構造化して返した値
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
    # record_source_demos・generate_mimic: Mimic は物体 1 つと容器のタスクで使う（工程の前の検査。何も記録していない）
    if "Mimic は物体 1 つと容器のタスクで使います" in text:
        t = ctx.task()
        objs = [o.get("key") or o.get("name") for o in t.get("objects") or []]
        target = t.get("target") or {}
        container = target.get("asset") is not None
        f_o = facts.add("生成されたタスクの物体", objs, "generated/task.yaml: objects[].key")
        f_t = facts.add("置き場所と、それが容器（アセットのあるもの）か", {"key": target.get("key"), "container": container},
                        "generated/task.yaml: target.key・target.asset")
        bad = len(objs) != 1 or not container
        # project.yaml ではもう条件を満たしている（選び直した後に configure_task を再実行していない）なら、設定の変更は要らない
        spec = (ctx.project_yaml().get("task") or {})
        spec_objs = spec.get("objects")
        spec_ok = spec_objs is not None and len(spec_objs) == 1 and spec.get("container", "klt_bin") not in (None, "disc")
        if bad and spec_ok:
            f_s = facts.add("project.yaml の task（物体・置き場所の選択）", spec, "project.yaml: task")
            c = _cand("mimic_task_not_one_object_container", "Mimic の条件（物体 1 つと容器）を、いまのタスクが満たしていない。",
                      "not_supported", [], [f_s],
                      how_to_check="project.yaml の task はすでに条件を満たしている。generated/task.yaml が古くないか（configure_task を再実行したか）を見る。",
                      rerun_from="configure_task")
            return "mimic.task_not_one_object_container", [c]
        want = []
        if len(objs) != 1:
            want.append("task.objects を 1 つ（例: [color_cube]）")
        if not container:
            want.append("task.container を容器（klt_bin または plastic_tray）")
        c = _cand("mimic_task_not_one_object_container", "Mimic の条件（物体 1 つと容器）を、いまのタスクが満たしていない。",
                  "supported" if bad else "not_supported", [f_o, f_t] if bad else [], [] if bad else [f_o, f_t],
                  how_to_check="generated/task.yaml の objects の数と target を見る（project.yaml の task を変えた後は configure_task を実行したか）。",
                  fix="project.yaml の " + "、".join(want) + "にする（どの物体にするかはユーザが決める）。" if bad else "",
                  rerun_from="configure_task", ask_user=True)
        return "mimic.task_not_one_object_container", [c]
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
        # ロボットの能力（URDF から決まる開き幅）がタスクの要求に足りないとき、記録からは「URDF の指の可動範囲が実物と違う」か
        # 「物体の選び方が大きすぎる」かを区別できない（どちらも同じ記録になる）。実物の仕様で確かめるまで、どちらも推奨しない
        from urdf2vla.diagnosis_evidence import user_settings

        rc = ctx.robot_config()
        g = (rc.get("grippers") or [{}])[0]
        lims = rc.get("joint_limits") or {}
        f_lim = facts.add("URDF のグリッパの関節の可動範囲", {j: lims.get(j) for j in g.get("joints") or []},
                          "generated/robot_config.yaml: joint_limits（URDF の limit）") if g.get("joints") else None
        us = user_settings(ctx, facts, ("overrides.task.objects", "robot.gripper", "overrides.robot.grippers"),
                           answer_prefixes=("grippers.", "robot.gripper", "task.objects"))
        sup_task = "not_supported" if sup2 == "not_supported" else "unknown"
        c2 = _cand("objects_too_wide", "選んだ物体が、このグリッパの実物の開き幅より大きい（タスクの選び方）。", sup_task,
                   by2 if sup2 == "supported" else [], ag2,
                   how_to_check="グリッパの仕様（カタログ）の最大の開き幅と、物体の幅を比べる。仕様の開き幅が URDF から求めた値と同じなら、この候補。",
                   fix="（仕様で確かめた後）project.yaml の task.objects に、開き幅に入る物体を選ぶ。", rerun_from="configure_task")
        c3 = _cand("urdf_gripper_range_wrong", "URDF の指の関節の可動範囲（limit）が実物より狭く、ツールが開き幅を小さく見積もった（ロボットの記述の誤り）。",
                   "not_supported" if sup2 == "not_supported" else "unknown", (by2 + ([f_lim] if f_lim else [])) if sup2 == "supported" else [], ag2,
                   how_to_check="グリッパの仕様の最大の開き幅と、URDF の指の関節の limit から求まる開き幅を比べる。仕様の方が大きければ、この候補。",
                   fix="（仕様で確かめた後）URDF の指の関節の limit を実物の値に直す（URDF の修正はユーザーが決める）。", rerun_from="inspect_robot", ask_user=True)
        if sup2 == "supported":
            ctx.unknown.append("URDF から求めた開き幅が物体より小さいことは記録で分かるが、URDF の値が実物と同じか（物体の選び方の問題か、ロボットの記述の誤りか）は、"
                               "グリッパの仕様と比べないと分からない。")
        if sup2 == "supported":
            c2["supported_by"] += list(us.values())
        return "configure_task.no_object_fits", [c1, c2, c3]
    # inspect_robot: エラー文の名前が URDF に無い（参照の誤記）→ URDF にある近い名前を事実にする
    if ctx.skill == "inspect_robot" and re.search(r"存在しない|not found|undefined|does not exist", text):
        from urdf2vla.diagnosis_evidence import nearest_names, undefined_names

        urdf = ctx.project.root / str((ctx.project_yaml().get("robot") or {}).get("urdf") or "")
        names = {"link": [], "joint": []}
        if urdf.is_file():
            src = urdf.read_text(errors="replace")
            names = {"link": re.findall(r"<link\s+name=\"([^\"]+)\"", src), "joint": re.findall(r"<joint\s+name=\"([^\"]+)\"", src)}
        else:
            ctx.unknown.append("project.yaml の robot.urdf のファイルを読めないため、URDF の名前と比べていません。")
        missing = [n for n in undefined_names(text) if n not in names["link"] and n not in names["joint"]]
        if missing and (names["link"] or names["joint"]):
            near = {n: nearest_names(n, names["link"] + names["joint"]) for n in missing}
            f_n = facts.add("エラー文の名前のうち URDF に無いものと、URDF にある近い名前（編集距離）", near,
                            "computed: logs/latest_inspect_robot.json の errors の名前と、project.yaml の robot.urdf の <link>・<joint> の名前", "computed")
            typo = any(v for v in near.values())
            return "inspect_robot.undefined_reference", [_cand(
                "urdf_reference_typo", "URDF の中の参照（joint の parent/child など）が、存在しない名前を指している（名前の誤記）。",
                "supported" if typo else "unknown", [f_n], [],
                how_to_check="URDF でエラー文の joint を探し、参照している名前と、近い名前の link を比べる。",
                fix="URDF の参照を正しい名前に直す（表の近い名前が候補。URDF の修正はユーザーが決める）。", rerun_from="inspect_robot", ask_user=True)]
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
    # convert_dataset: 事前検査が返した問題の一覧（何も書き出していない）
    if data.get("dataset_problems"):
        probs = data["dataset_problems"]
        kinds = sorted({q["problem"] for q in probs})
        f_p = facts.add("事前検査で見つかった問題（種類ごとの数）", {k: sum(1 for q in probs if q["problem"] == k) for k in kinds},
                        f"logs/latest_{ctx.skill}.json: data.dataset_problems")
        f_d = facts.add("問題のあるデモの数 / 問題の総数", {"demos": len(data.get("affected_demos") or []), "problems": data.get("dataset_problem_count")},
                        f"logs/latest_{ctx.skill}.json: data.affected_demos, data.dataset_problem_count")
        f_1 = facts.add("最初の問題", probs[0], f"logs/latest_{ctx.skill}.json: data.dataset_problems[0]")
        names = {"missing_key": "missing_key", "frame_count": "frame_count_mismatch", "non_finite": "non_finite_values", "image_format": "image_format", "empty": "empty_demo"}
        kind = names.get(kinds[0], "dimension_mismatch") if len(kinds) == 1 else "precheck"
        if kinds == ["non_finite"]:
            c = [_cand("dataset_non_finite", "HDF5 の状態・行動に NaN・Inf がある（データの編集・破損、または記録中のシミュレーションの発散）。",
                       "supported", [f_p, f_d, f_1], [],
                       how_to_check="該当するデモの、最初の非有限値の前後の値を見る（急に大きくなっていれば記録中の発散、1 か所だけなら破損・編集）。"
                       "launch_sim の検査（姿勢を保てるか）が通っていたかを見る。",
                       fix="そのデータセットは使わず、別の --dataset 名で記録し直す。値を埋めて変換はしない。", rerun_from="collect_dataset")]
        else:
            cid = {"missing_key": "dataset_missing_camera", "frame_count": "dataset_frames_mismatch"}.get(kinds[0], "dataset_content_mismatch") if len(kinds) == 1 else "dataset_content_mismatch"
            c = [_cand(cid, "HDF5 の中身が、記録に使った設定・今の設定（vla_interface・カメラ）と合わない（記録の後の設定の変更、データの編集・破損、記録の途中の欠け）。",
                       "supported", [f_p, f_d, f_1], [],
                       how_to_check="HDF5 の /data の属性（vla_interface・cameras）と今の設定を比べる。同じなら HDF5 の中身が壊れている。",
                       fix="記録したときの設定に戻すか、別の --dataset 名で記録し直す。問題のデモだけを除いて変換はしない。", rerun_from="collect_dataset")]
        return f"convert_dataset.{kind}", c
    if data.get("format_attribute_missing"):
        # 形式の版の属性が無い: 古い版の記録か、記録の後に属性が消えたかを、記録からは区別できない。どちらも確かめ方だけを出す
        f_a = facts.add("HDF5 の /data にある属性", data.get("data_attrs"), f"logs/latest_{ctx.skill}.json: data.data_attrs")
        f_d = facts.add("HDF5 にあるデモの数", data.get("demos_in_file"), f"logs/latest_{ctx.skill}.json: data.demos_in_file")
        crep = ctx.report("collect_report.yaml") or {}
        f_r = (facts.add("このプロジェクトの collect_dataset の報告（データセット、保存したデモ）", {"dataset": crep.get("dataset"), "saved": crep.get("saved")},
                         "build/collect_report.yaml: dataset, saved") if crep.get("dataset") else None)
        ctx.unknown.append("HDF5 には記録した urdf2vla の版が無く、state.json にも版は残らないため、どの版で記録したかは記録から分からない。")
        by = [f_a, f_d] + ([f_r] if f_r else [])
        return "convert_dataset.format_attribute_missing", [
            _cand("old_dataset_format", "古い版の urdf2vla で記録したデータ（形式の版の属性を書かない版）。", "unknown", by, [],
                  how_to_check="このファイルをいつ・どの版の urdf2vla で記録したかを確かめる（Isaac Lab 2.x 版で記録したデータなら記録し直しが要る）。",
                  rerun_from="collect_dataset"),
            _cand("dataset_attributes_removed", "記録の後に HDF5 の /data の属性が消えた（ファイルの編集・コピーの誤り・破損）。デモの中身は残っていることがある。", "unknown", by, [],
                  how_to_check="h5ls -v で /data の属性と各デモの obs・actions を見る。デモの数を collect_dataset の報告（saved）と比べる。"
                  "属性を消した操作（スクリプト・手での編集）や、元のファイル・バックアップが残っていないかを確かめる。"),
        ]
    if data.get("dataset_format") is not None and data.get("supported_formats"):
        f = facts.add("HDF5 の形式の版と、この版が読める版", {"dataset_format": data["dataset_format"], "supported": data["supported_formats"]},
                      f"logs/latest_{ctx.skill}.json: data.dataset_format, data.supported_formats")
        newer = data["dataset_format"] > max(data["supported_formats"])
        return "convert_dataset.format_version", [_cand(
            "dataset_format_unsupported", ("この版より新しい urdf2vla で記録したデータ（形式が違う）。" if newer else "古い版の urdf2vla で記録したデータ（形式が違う）。"),
            "supported", [f], [], how_to_check="HDF5 の /data の urdf2vla_format 属性と、記録に使った urdf2vla の版を見る。",
            fix=("記録した版の urdf2vla で変換するか、この版の collect_dataset で記録し直す。" if newer else "今の版の collect_dataset で記録し直す。"),
            rerun_from="collect_dataset")]
    # collect_dataset: 既存の HDF5 と設定が違う（追記せずに止める）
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
    # collect_dataset: 成功したデモが無い → エピソードがどの段階で止まったか、物体と置き場所に手先が届くか
    rep_c = ctx.report("collect_report.yaml") if ctx.skill == "collect_dataset" else {}
    if rep_c and (rep_c.get("saved") == 0 or "成功したデモがありません" in text):
        return analyze_collect_no_success(ctx, facts, rep_c)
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
    # 検査の名前を書かないエラー文（collect の画像の停止）は、文の言葉で結ぶ
    phrases = {"camera_frames_updated": "カメラ画像が更新されていない"}
    failed = [c for c in failed if any(c["name"] in e or (phrases.get(c["name"]) or "\0") in e for e in last.errors)] or (failed if not last.errors else [])
    candidates: list[dict] = []
    kinds: list[str] = []
    by_kind = {}
    for c in failed:
        by_kind.setdefault(c["name"].split(":")[0], []).append(c)
    if "grasp_hold" in by_kind or "grasp_opening" in by_kind:
        kinds.append(f"{skill}.grasp")
        candidates += analyze_grasp(ctx, facts, by_kind.get("grasp_hold", []) + by_kind.get("grasp_opening", []), report_name)
    if "camera_alive" in by_kind or "camera_frames_updated" in by_kind:
        kinds.append(f"{skill}.camera_frozen")
        candidates += analyze_camera(ctx, facts, by_kind.get("camera_alive", []) + by_kind.get("camera_frames_updated", []), report_name)
    if "joint_limits_hold" in by_kind:
        kinds.append(f"{skill}.gripper_limits")
        candidates += analyze_joint_limits(ctx, facts, by_kind["joint_limits_hold"], report_name)
    if "ik_direction" in by_kind:
        kinds.append(f"{skill}.ik_direction")
        candidates += analyze_ik_direction(ctx, facts, by_kind["ik_direction"])
    if "first_frame_fresh" in by_kind:
        kinds.append(f"{skill}.first_frame_stale")
        candidates += analyze_first_frame(ctx, facts, by_kind["first_frame_fresh"])
    rest = [c for k, v in by_kind.items() if k not in ("grasp_hold", "grasp_opening", "camera_alive", "camera_frames_updated", "joint_limits_hold", "ik_direction",
                                                        "first_frame_fresh") for c in v]
    if rest:
        kinds.append(f"{skill}.check_failed")
        candidates += analyze_generic_checks(ctx, facts, rest, report_name)
    if not failed:
        kind, cands = analyze_errors(ctx, facts)
        if kind:
            kinds.append(kind)
            candidates += cands
    # 設定を変えた後に、生成された設定を作り直していない（project.yaml の overrides が generated/*.yaml に入っていない）。どの失敗にも関わりうる
    from urdf2vla.diagnosis_evidence import REGENERATED_BY, override_drift

    drift = override_drift(ctx)
    if drift:
        f_dr = facts.add("project.yaml の overrides（と task の物体・置き場所）のうち、生成された設定に入っていない値（設定の後に作り直していない）", drift,
                         "computed: project.yaml の overrides と generated/*.yaml の同じ場所の比較", "computed")
        gens = sorted({REGENERATED_BY[d["file"]] for d in drift if d["file"] in REGENERATED_BY}, key=lambda k: _pipeline_index(k))
        from urdf2vla.project import file_hash

        now = file_hash(project.root / "project.yaml", project.root / "answers.yaml")
        at_fail = (project.state().get(skill) or {}).get("inputs_hash")
        f_h = facts.add("失敗した実行のときの project.yaml・answers.yaml と、今のものが同じか", at_fail == now if at_fail else None,
                        f"computed: state.json の {skill}.inputs_hash と、今のファイルの hash の比較", "computed")
        if at_fail and at_fail != now:
            cause = ("失敗の後に project.yaml・answers.yaml が変わったが、その設定を使う工程（" + "・".join(gens) + "）をまだ再実行していない"
                     "（変えた値は生成物に入っていない。その変更で直るかは、作り直してから確かめる）。")
        else:
            cause = "project.yaml の設定を変えた後に、その設定を使う工程（" + "・".join(gens) + "）を再実行していない（失敗した実行は古い生成物を使っていた）。"
        candidates.insert(0, _cand(
            "generated_config_stale", cause,
            "supported", [f_dr, f_h], [],
            how_to_check="表の値を、project.yaml と generated/*.yaml で見比べる。",
            fix=f"設定は変えずに {gens[0]} から再実行する（生成された設定を作り直す）。" if gens else "設定は変えずに、生成された設定を作り直す工程から再実行する。",
            rerun_from=gens[0] if gens else ctx.skill))
        kinds.append("config.not_regenerated")
    # 前の工程の後に project.yaml・answers.yaml が変わった（state.json）。関係する変更かは分からないので、事実と確かめ方にだけ出す
    from urdf2vla.diagnosis_evidence import inputs_changed

    changed = [c for c in inputs_changed(project, skill) if c["skill"] in REGENERATED_BY.values()]
    if changed and not drift:
        f_ch = facts.add("この工程の前の工程のうち、最後の実行の後に project.yaml・answers.yaml が変わったもの", changed,
                         "computed: state.json の inputs_hash と、今の project.yaml・answers.yaml の hash の比較")
        candidates.append(_cand(
            "inputs_changed_after_step", "設定（project.yaml・answers.yaml）を変えた後に、その設定を使う工程を再実行していない可能性。", "unknown", [f_ch], [],
            how_to_check="変えた値が表の工程の生成物（generated/*.yaml）に入っているかを見る。入っていなければ、その工程から再実行する。",
            fix="", rerun_from=changed[0]["skill"]))
    # 既知のログのパターン（findings）: 一致した文言を事実として、原因は候補（未確認）として添える
    for f in pattern_findings:
        if any(c["id"] == f"log_pattern:{f['id']}" for c in candidates):
            continue
        fid = facts.add(f"ログに既知のパターン '{f['id']}' の文言がある", f.get("evidence", "")[:300], f"logs/latest_{skill}.json と {last.log or 'ログ'}")
        # 文言の一致は、原因を区別する根拠ではない（同じ文言は別の原因でも出る）ので、支持にはしない
        candidates.append(_cand(f"log_pattern:{f['id']}", f["cause"], "unknown", [fid], [],
                                how_to_check="ログの該当箇所を見る。", fix=f["fix"], rerun_from=skill))
    if not candidates:
        ctx.unknown.append("記録から原因の候補を出せませんでした。エラー文とログの末尾をユーザに見せてください。")
    candidates.sort(key=lambda c: SUPPORT_ORDER[c["support"]])  # 安定ソート: 同じ支持の中は解析の順
    return assemble(ctx, skill, phase, failed, kinds, facts, candidates)


def _pipeline_index(skill: str) -> int:
    from urdf2vla.registry import PIPELINE

    return PIPELINE.index(skill) if skill in PIPELINE else len(PIPELINE)


# 工程を再実行したときに作り直すファイル（既存の成果物への影響）
REGENERATES = {
    "inspect_robot": ["generated/robot_metadata.yaml"],
    "configure_robot": ["generated/robot_config.yaml", "build/robot.urdf"],
    "configure_task": ["generated/task.yaml"],
    "configure_camera": ["generated/cameras.yaml"],
    "import_robot": ["build/ のロボットの USD", "build/import_report.yaml"],
    "launch_sim": ["build/launch_report.yaml", "snapshots/"],
    "configure_vla_interface": ["generated/vla_interface.yaml"],
    "setup_teleoperation": ["generated/teleop.yaml", "build/teleop_report.yaml"],
    "collect_dataset": ["datasets/<--dataset>.hdf5（同じ名前なら追記）", "build/collect_report.yaml"],
    "convert_dataset": ["datasets/<--dataset>_gr00t/（--force のときだけ上書き）", "build/convert_report.yaml"],
    "train_vla": ["training/"],
    "evaluate_vla": ["build/eval_report.yaml"],
}


def artifacts_effect(ctx: Ctx, rerun: str, later: list[str]) -> dict:
    """直した後に再実行する工程が作り直すファイルと、記録済みのデータの扱い。"""
    steps = [rerun] + later
    regen = [f for s in steps for f in REGENERATES.get(s, [])]
    datasets = sorted(p.name for p in (ctx.project.root / "datasets").glob("*.hdf5")) if (ctx.project.root / "datasets").is_dir() else []
    if datasets and _pipeline_index(rerun) < _pipeline_index("collect_dataset"):
        # collect_dataset が追記の前に比べるのは task・cameras・vla_interface・fps・render_fix・robot_name（sim/preflight.py の dataset_attrs）。
        # ロボットの設定（configure_robot・import_robot の生成物）の違いは比べない
        detected = rerun in ("configure_task", "configure_camera", "configure_vla_interface")
        data = (f"記録済みのデータ（{', '.join(datasets)}）は直す前の設定で記録したもの。直した後は別の --dataset 名で記録し直し、混ぜない"
                + ("（同じ名前で記録すると collect_dataset が設定の違いを見つけて止まる）。" if detected else
                   "（この工程の設定の違いは collect_dataset の追記の検査では見つからないので、同じ名前で記録すると混ざる）。"))
    elif datasets and rerun == "collect_dataset":
        data = f"記録済みのデータ（{', '.join(datasets)}）は原因を直す前のもの。同じ --dataset 名で記録すると追記になるので、別の名前で記録する。"
    else:
        data = "記録済みのデータには触れない。" if datasets else "記録済みのデータは無い。"
    return {"rerun_steps": steps, "regenerates": regen, "data": data}


def assemble(ctx: Ctx, skill: str, phase, failed: list[dict], kinds: list[str], facts: Facts, candidates: list[dict]) -> dict:
    """9 つの項目にまとめる: 失敗した工程 / 事実 / 候補 / 各候補の根拠 / 不足している情報 / 確かめ方 / 推奨する修正 / 再実行する工程 / 成果物への影響。
    推奨する修正は、区別する根拠で支持された候補が 1 つだけで、修正が書かれているときだけ出す。それ以外は確かめ方を先に出す。"""
    from urdf2vla.registry import PIPELINE

    # 直し方は、事実が支持する候補だけに書く（未確認・否定された候補の直し方は、確かめる前に読まれて実行されやすい）。
    # 未確認の候補は確かめ方（how_to_check）だけを出し、確かめた結果で支持が変われば、もう一度 diagnose が直し方を出す
    for c in candidates:
        if c["support"] != "supported":
            c["fix"] = ""
    supported = [c for c in candidates if c["support"] == "supported"]
    stale = next((c for c in supported if c["id"] == "generated_config_stale"), None)
    others = [c for c in supported if c is not stale]
    if stale is not None:
        status, top = "needs_check", stale  # 設定が古いままの記録で原因を決めない。まず作り直してから
    elif len(others) == 1 and others[0]["fix"]:
        status, top = "identified", others[0]
    elif others:
        status, top = "needs_check", None
    else:
        status, top = ("needs_check" if candidates else "unknown"), None
    rerun = (top or {}).get("rerun_from") or skill
    # Mimic の工程（record_source_demos・generate_mimic）は PIPELINE に無いが、setup_teleoperation の後（collect_dataset の位置）で動く
    seq = PIPELINE if skill in PIPELINE else (PIPELINE[: PIPELINE.index("collect_dataset")] + [skill] if skill in ("record_source_demos", "generate_mimic") else PIPELINE)
    later = seq[seq.index(rerun) + 1 : seq.index(skill) + 1] if rerun in seq and skill in seq and seq.index(rerun) < seq.index(skill) else []
    checks = [{"candidate": c["id"], "how_to_check": c["how_to_check"] or ("根拠の事実（" + "、".join(c["supported_by"]) + "）を記録のファイルで確かめる。")}
              for c in candidates if c["support"] != "not_supported" and (c["how_to_check"] or c["supported_by"])]
    if top:
        recommended = {"candidate": top["id"], "change": top["fix"], "requires_user_confirmation": bool(top["fix_requires_user"]),
                       "rerun_from": rerun}
        action = ("ユーザに確認してから直す: " if top["fix_requires_user"] else "直す: ") + top["fix"]
        safe_when = "候補「" + top["cause"] + "」を確かめ方（how_to_check）で確かめた後。確かめずに同じ工程を繰り返さない。"
    else:
        recommended = None
        action = "直さずに確かめる: checks を上から順に行い、結果をユーザに見せる。根拠の無い設定の変更はしない。"
        safe_when = "原因が分かるまで、同じ工程をそのまま繰り返さない（結果は変わらない）。"
    return {
        "failure_kind": " + ".join(kinds) if kinds else f"{skill}.unknown",
        "status": status,
        "stage": {"skill": skill, "phase": phase, "failed_checks": [c["name"] for c in failed]},
        "observed": facts.items,
        "candidates": candidates,
        "unknown": list(dict.fromkeys(ctx.unknown)),
        "checks": checks,
        "recommended_fix": recommended,
        "artifacts": artifacts_effect(ctx, rerun, later),
        "next_safe_action": {
            "action": action,
            "rerun_from": rerun,
            "then_rerun": later,
            "safe_to_rerun_when": safe_when,
            "side_effects": SIDE_EFFECTS.get(rerun, ""),
        },
    }
