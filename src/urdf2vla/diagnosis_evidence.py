"""診断の根拠を工程を横断して集める。読むだけで、プロジェクトのファイルを変えない。

失敗した工程の記録に加えて、次も根拠にする:
- 前の工程の警告（失敗と同じ対象に関するもの）
- project.yaml の overrides と、生成された設定（generated/*.yaml）の食い違い（設定を変えた後に、作り直す工程を再実行していない）
- ユーザーが設定した値（project.yaml・answers.yaml）
- 物理の見積もり（物体の重さと指の力）、URDF の形（指の衝突形状の有無）、名前の近さ（URDF の誤記）
- 記録のエピソードごとの結果（どの段階で止まったか）

しきい値は物理とツールの既定値から決め、特定の故障の値に合わせない。
"""

from __future__ import annotations

import re
from typing import Any

G = 9.81
# 指と物体の摩擦係数として現実的な上限（ゴムと乾いた物体で 1 前後）。これを超える摩擦が要るなら、指の力では持てない
MU_REALISTIC = 1.0

# 前の工程の警告のうち、失敗と関係するものを選ぶ言葉（失敗の種類ごと）
TOPIC_WORDS = {
    "grasp": ("指", "グリッパ", "finger", "gripper", "衝突", "collision", "把持", "TCP", "力", "effort", "質量", "mass", "開き"),
    "camera": ("カメラ", "camera", "render", "描画", "画像"),
    "ik": ("届", "reach", "姿勢", "pose", "IK", "関節", "限界", "limit", "特異"),
    "collect": ("届", "reach", "置き場所", "target", "台", "table", "物体", "object", "把持", "グリッパ", "姿勢"),
    "convert": ("データ", "dataset", "HDF5", "vla_interface", "カメラ", "camera", "フレーム"),
    "import": ("関節", "限界", "limit", "グリッパ", "メッシュ", "mesh", "質量", "inertia"),
    "inspect": ("link", "joint", "メッシュ", "mesh", "URDF"),
}

# project.yaml の overrides の節 → 生成された設定のファイル
OVERRIDE_FILES = {"task": "generated/task.yaml", "cameras": "generated/cameras.yaml", "robot": "generated/robot_config.yaml",
                  "vla_interface": "generated/vla_interface.yaml", "teleop": "generated/teleop.yaml"}


def prior_warnings(ctx, facts, topic: str) -> list[str]:
    """失敗した工程より前の工程の警告のうち、topic の言葉を含むものを事実にする。事実の ID の一覧を返す。"""
    from urdf2vla.registry import PIPELINE
    from urdf2vla.result import SkillResult

    words = TOPIC_WORDS.get(topic, ())
    out = []
    upto = PIPELINE.index(ctx.skill) if ctx.skill in PIPELINE else len(PIPELINE)
    for skill in PIPELINE[:upto]:
        p = ctx.project.logs / f"latest_{skill}.json"
        if not p.exists():
            continue
        try:
            r = SkillResult.model_validate_json(p.read_text())
        except Exception:  # noqa: BLE001, S112 - 壊れた記録は根拠にしない
            continue
        for i, w in enumerate(r.warnings):
            if any(k in w for k in words):
                out.append(facts.add(f"前の工程（{skill}）の警告", w[:400], f"logs/latest_{skill}.json: warnings[{i}]"))
    return out


def _subset_diff(want: Any, have: Any, path: str) -> list[dict]:
    """want（overrides の値）が have（生成された値）に含まれているか。違う場所を返す（生成側の既定値の追加は違いにしない）。"""
    if isinstance(want, dict):
        if not isinstance(have, dict):
            return [{"key": path, "override": want, "generated": have}]
        out = []
        for k, v in want.items():
            out += _subset_diff(v, have.get(k), f"{path}.{k}")
        return out
    if isinstance(want, list):
        if not isinstance(have, list) or len(want) != len(have):
            return [{"key": path, "override": want, "generated": have}]
        out = []
        for i, (a, b) in enumerate(zip(want, have)):
            out += _subset_diff(a, b, f"{path}[{i}]")
        return out
    if isinstance(want, (int, float)) and isinstance(have, (int, float)) and not isinstance(want, bool) and not isinstance(have, bool):
        return [] if abs(float(want) - float(have)) <= 1e-9 * max(1.0, abs(float(want))) else [{"key": path, "override": want, "generated": have}]
    return [] if want == have else [{"key": path, "override": want, "generated": have}]


def override_drift(ctx) -> list[dict]:
    """project.yaml の overrides のうち、生成された設定に入っていない値（設定を変えた後に作り直していない）。
    生成するときに overrides をそのまま上から重ねる（Project.write_generated）ので、作り直した後は必ず含まれる。
    task の物体・置き場所の選択（task_selection_drift）も含める。"""
    return project_override_drift(ctx.project) + task_selection_drift(ctx.project)


def project_override_drift(project) -> list[dict]:
    import yaml

    ov = (project.config().get("overrides") or {})
    out = []
    for section, rel in OVERRIDE_FILES.items():
        want = ov.get(section) or {}
        path = project.root / rel
        if not want or not path.exists():
            continue
        try:
            have = yaml.safe_load(path.read_text())
        except yaml.YAMLError:
            continue
        for d in _subset_diff(want, have, section):
            out.append({**d, "file": rel})
    return out


def task_selection_drift(project) -> list[dict]:
    """project.yaml の task.objects・task.container（物体と置き場所の選択）と、generated/task.yaml の違い。
    configure_task は開きに入らない物体を警告を出して除くので、選んだ物体が足りないことは違いにしない。
    生成された物体に、いま選んでいない物体があるとき（選び直した後に作り直していない）だけを返す。"""
    import yaml

    spec = project.config().get("task") or {}
    path = project.root / "generated" / "task.yaml"
    if not spec or not path.exists():
        return []
    try:
        have = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError:
        return []
    out = []
    if spec.get("objects"):
        gen = [o.get("key") for o in have.get("objects") or []]
        if set(gen) - set(spec["objects"]):
            out.append({"key": "task.objects", "override": list(spec["objects"]), "generated": gen, "file": "generated/task.yaml"})
    if "container" in spec:
        gen_c = (have.get("target") or {}).get("key")
        if gen_c is not None and (spec["container"] or "disc") != gen_c:
            out.append({"key": "task.container", "override": spec["container"], "generated": gen_c, "file": "generated/task.yaml"})
    return out


def stale_warnings(project, skill: str | None = None) -> list[str]:
    """skill より前の工程が作る生成物に、project.yaml の overrides（と task の物体・置き場所の選択）が入っていなければ警告の文
    （skill なしなら全部）。"""
    from urdf2vla.registry import PIPELINE

    out = []
    drift = [(d, f"overrides.{d['key']}") for d in project_override_drift(project)] + [(d, d["key"]) for d in task_selection_drift(project)]
    for d, where in drift:
        gen = REGENERATED_BY.get(d["file"])
        if skill is not None and (gen not in PIPELINE or skill not in PIPELINE or PIPELINE.index(gen) >= PIPELINE.index(skill)):
            continue
        out.append(f"project.yaml の {where}（{d['override']!r}）が {d['file']} に入っていません（今は {d['generated']!r}）。"
                   f"設定を変えた後に {gen} を再実行していません。{gen} から再実行してください。")
    return out


REGENERATED_BY = {"generated/task.yaml": "configure_task", "generated/cameras.yaml": "configure_camera", "generated/robot_config.yaml": "configure_robot",
                  "generated/vla_interface.yaml": "configure_vla_interface", "generated/teleop.yaml": "setup_teleoperation"}


def inputs_changed(project, upto: str | None = None) -> list[dict]:
    """project.yaml・answers.yaml が、工程を最後に実行した後に変わったか（state.json の inputs_hash と今の値の比較）。
    変わった値がその工程に関係するかまでは分からない（どの工程も同じ 2 つのファイルの hash を記録する）。"""
    from urdf2vla.project import file_hash
    from urdf2vla.registry import PIPELINE

    now = file_hash(project.root / "project.yaml", project.root / "answers.yaml")
    state = project.state()
    stop = PIPELINE.index(upto) if upto in PIPELINE else len(PIPELINE)
    out = []
    for skill in PIPELINE[:stop]:
        st = state.get(skill) or {}
        h = st.get("inputs_hash")
        if st.get("status") == "ok" and h and h != now:
            out.append({"skill": skill, "finished_at": st.get("finished_at")})
    return out


def user_settings(ctx, facts, prefixes: tuple[str, ...], leaves: tuple[str, ...] = (), answer_prefixes: tuple[str, ...] | None = None) -> dict[str, str]:
    """ユーザーが設定した値（project.yaml の overrides・robot と answers.yaml）のうち、prefixes で始まる場所を事実にする。
    leaves を渡すと、最後の名前がその中にある場所だけ（例: 物体の mass）。{場所: 事実の ID} を返す。"""
    out = {}
    pj = ctx.project_yaml()
    ans = ctx.answers()
    # 回答は project.yaml より優先する（configure_robot など）。回答のある場所の project.yaml の値は使われていないので出さない
    superseded = tuple(k for k in ans if "." in k)

    def walk(v, path):
        if any(path == k or path.startswith(k + ".") for k in superseded):
            return
        if path in prefixes and isinstance(v, dict) and not any(isinstance(x, (dict, list)) for x in v.values()):
            # 指定した場所そのものが関節名 → 値のような平らな表（default_pose など）なら、1 つの値として出す
            out[path] = facts.add(f"ユーザーが設定した値 {path}", v, f"project.yaml: {path}")
            return
        if isinstance(v, dict) and v:
            for k, x in v.items():
                walk(x, f"{path}.{k}" if path else k)
        elif isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            for i, x in enumerate(v):
                walk(x, f"{path}[{i}]")
        elif path and any(path.startswith(p) for p in prefixes) and (not leaves or path.rsplit(".", 1)[-1] in leaves):
            out[path] = facts.add(f"ユーザーが設定した値 {path}", v, f"project.yaml: {path}")

    for top in ("overrides", "robot"):
        if top == "robot":
            walk({k: v for k, v in (pj.get("robot") or {}).items() if k not in ("urdf", "package_paths")}, "robot")
        else:
            walk(pj.get("overrides") or {}, "overrides")
    # 回答のキーは project.yaml の場所と名前の付け方が違う（grippers.0.max_opening など）。answer_prefixes が無ければ prefixes から overrides. を除いたもの
    aps = answer_prefixes if answer_prefixes is not None else tuple(p.split("overrides.")[-1] for p in prefixes)
    for k in sorted(ans):
        if any(k.startswith(p) for p in aps):
            out[f"answers:{k}"] = facts.add(f"回答 {k}", ans[k], f"answers.yaml: {k}")
    return out


def finger_links(model, gripper: dict) -> list[str]:
    """グリッパの関節の先の link（指・顎）。"""
    from urdf2vla.urdf import analysis as A

    links: list[str] = []
    for j in gripper.get("joints") or []:
        if j in model.joints:
            for link in A.subtree_links(model, model.joints[j].child):
                if link not in links:
                    links.append(link)
    return links


def finger_collision_counts(model, gripper: dict) -> dict[str, int]:
    """指の link ごとの衝突形状の数（URDF の <collision>）。"""
    return {link: len(model.links[link].collisions) for link in finger_links(model, gripper) if link in model.links}


def grip_budget(objects: list[dict], gripper: dict, actuators: list[dict], model) -> dict | None:
    """物体を指の力で持ち上げるのに要る摩擦係数 μ = m·g / (指の数 × 指の力)。直動の指だけ（回転の指は腕の長さが要るので出さない）。
    物体ごとに {mass_kg, weight_n, finger_force_n, fingers, mu_required} を返す。"""
    joints = [j for j in gripper.get("joints") or [] if model is not None and j in model.joints]
    if not joints or any(model.joints[j].type != "prismatic" for j in joints):
        return None
    act = next((a for a in actuators if set(a.get("joints") or []) & set(joints)), None)
    eff = (act or {}).get("effort_limit") or {}
    forces = [float(eff[j]) for j in joints if j in eff] or [float(model.joints[j].effort) for j in joints if model.joints[j].effort]
    if not forces:
        return None
    f = min(forces)
    n = max(2, len(joints)) if len(joints) > 1 or gripper.get("mimic") else 2  # 1 つの関節で 2 本の指を動かす形（mimic）も 2 本で挟む
    out = {}
    for o in objects:
        m = o.get("mass")
        if m is None or o.get("asset"):
            continue  # アセットの物体の質量はアセットが決める（設定に無い）
        w = float(m) * G
        out[o.get("key", "?")] = {"mass_kg": float(m), "weight_n": round(w, 3), "finger_force_n": f, "fingers": n,
                                  "mu_required": round(w / (n * f), 3) if f > 0 else None}  # 力の上限が 0 なら求めない（JSON に inf を書かない）
    return out or None


def edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def nearest_names(name: str, names: list[str], k: int = 3) -> list[dict]:
    """name に近い名前（編集距離が小さい順。名前の長さの 1/3 まで）。"""
    lim = max(1, len(name) // 3)
    scored = sorted((edit_distance(name, n), n) for n in names if n != name)
    return [{"name": n, "distance": d} for d, n in scored[:k] if d <= lim]


def undefined_names(text: str) -> list[str]:
    """エラー文の中の、引用符で囲んだ名前。"""
    return sorted(set(re.findall(r"'([A-Za-z0-9_./-]+)'", text)))


LIFTED_M = 0.05  # 物体が台からこれ以上持ち上がっていれば「持ち上げた」（物体の大きさ数 cm より大きく、置き場所の高さより小さい）
SCRIPTED_PHASES = ["物体の真上へ", "掴む高さへ下降", "閉じる", "持ち上げ", "置き場所の真上へ", "置く高さへ下降", "開く", "離れる"]


def collect_summary(report: dict) -> dict | None:
    """collect_report.yaml のエピソードごとの結果を、止まった段階・持ち上げの高さ・目標までの距離にまとめる。"""
    eps = report.get("episodes") or []
    if not eps:
        return None
    outcomes: dict[str, int] = {}
    phases: dict[str, int] = {}
    for e in eps:
        outcomes[str(e.get("outcome"))] = outcomes.get(str(e.get("outcome")), 0) + 1
        ph = e.get("scripted_phase")
        if ph is not None:
            name = SCRIPTED_PHASES[ph] if 0 <= ph < len(SCRIPTED_PHASES) else str(ph)
            phases[f"{ph}: {name}"] = phases.get(f"{ph}: {name}", 0) + 1
    carried = sum(1 for e in eps if (e.get("scripted_phase") or 0) >= 4 and (e.get("object_lift_m") or 0.0) > LIFTED_M)
    lifts = [e["object_lift_m"] for e in eps if e.get("object_lift_m") is not None]
    dists = [e["object_to_target_m"] for e in eps if e.get("object_to_target_m") is not None]
    return {
        "episodes": len(eps),
        "saved": report.get("saved"),
        "outcomes": outcomes,
        "stopped_at_phase": phases,
        "carried_lifted_object": carried,  # 物体を持ち上げたまま、置き場所へ運ぶ段階（4 以降）まで進んだエピソードの数
        "object_lift_m": {"min": round(min(lifts), 4), "max": round(max(lifts), 4)} if lifts else None,
        "object_to_target_m": {"min": round(min(dists), 4), "max": round(max(dists), 4)} if dists else None,
    }
