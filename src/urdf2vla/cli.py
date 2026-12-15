"""urdf2vla CLI。各 Skill を単体で実行でき、結果は JSON 1 つを stdout に出す。

  urdf2vla init projects/franka --urdf path/to/robot.urdf
  urdf2vla inspect_robot --project projects/franka
  urdf2vla answer --project projects/franka arms.0.ee_link=panda_hand
  urdf2vla status --project projects/franka
  urdf2vla skills --json
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import sys
import traceback
from pathlib import Path

import yaml

from urdf2vla import skills as _skills  # noqa: F401  (Skill を登録する)
from urdf2vla.diagnose import diagnose_text, tail
from urdf2vla.project import Project, ProjectError, file_hash, open_logger
from urdf2vla.registry import OPTIONAL, PIPELINE, SKILLS
from urdf2vla.result import SkillResult
from urdf2vla.runtime.config import load_runtime
from urdf2vla.runtime.dispatch import run_sim_skill, stream_hint
from urdf2vla.urdf.parser import UrdfError

PROJECT_TEMPLATE = """\
# urdf2vla プロジェクト設定（このファイルはユーザが編集します）
name: {name}

robot:
  urdf: {urdf}
  # 以下は任意。書いておくと質問されません。
  # end_effector: panda_hand            # 双腕なら [left_ee, right_ee]
  # control_joints: [joint1, ...]       # arm として制御する関節（双腕なら {{left: [...], right: [...]}}）
  # gripper_joints: [finger1, finger2]  # 指の関節（自動検出を上書き）
  # gripper_open_position: upper        # 指が開くのは関節の lower / upper どちらの限界か
  # gripper_open_close: [[開, 閉], ...]  # 可動範囲のない連続回転の指だけ。グリッパの順に [rad]
  # front_axis: +x                      # 正面が +x でないロボット（+y / -x / -y）
  # default_pose: {{joint1: 0.0}}         # 初期姿勢 [rad or m]
  # effort_limits: {{"joint[0-6]_.*": 10.0}}  # トルク上限 [N·m]（関節名の正規表現。URDF の値が仮値のとき）
  # base_pose: {{pos: [0, 0, 0], rot_xyzw: [0, 0, 0, 1]}}   # 土台の位置・向き（URDF の root link。空の world があればその下の link）。四元数は [x, y, z, w]
  # package_paths: [../my_ws/src]       # package:// を探す追加ディレクトリ
  # gripper: {{simready: robotiq_2f_85}}  # NVIDIA のアセットのグリッパを付ける（腕だけの URDF）・付け替える
  #                                     # （robotiq_2f_85 / ufactory_xarm。取付先は自動、mount_link: tool0 などで変更）

# Pick & Place の物体と容器。既定はりんご・ライム・洋梨・色付きの立方体（エピソードごとに 1 つ）と KLT の箱
# task:
#   objects: [apple, lime, pear, color_cube]   # ほかに rubiks_cube、プリミティブの cube（ダウンロード不要）
#   container: klt_bin                          # トレイなら plastic_tray、平らな緑の円なら disc

# カメラ。書かなければ、URDF にあるカメラ（名前に camera / cam / optical を含む link。手先・頭など）を使い、足りない分を
# DROID と同じ配置で補う（手先のカメラのない腕には wrist、頭・体のカメラがなければ左右の外部カメラ left / right）。
# URDF にカメラがなければ DROID と同じ配置: 手先(wrist) + ロボットの左右の高い位置から台を見下ろす外部カメラ(left / right)。
# `urdf2vla view` の「カメラ」の欄で、取り付け先・位置・向き・視野角を画面で変えて保存できる（answers.yaml。ここより優先）。
# 書く場合の例: プリセット（wrist / left / right / front / side）、URDF のカメラ（urdf）、明示指定
# cameras:
#   - preset: wrist
#   - preset: left
#   - {{preset: urdf, link: head_camera_optical_frame, hfov_deg: 70}}
#   - {{name: head_cam, mount: link, parent_link: head_link, pos: [0, 0, 0], rot_xyzw: [0, 0, 0, 1],
#      convention: ros, width: 640, height: 480, intrinsic_matrix: [fx, 0, cx, 0, fy, cy, 0, 0, 1]}}

# 自動生成された設定の上書き（generated/ の各ファイルと同じ構造で書く）
overrides:
  robot: {{}}
  task: {{}}
  cameras: {{}}
"""


def _emit(result: SkillResult) -> int:
    print(result.to_json())
    return {"ok": 0, "needs_input": 2, "error": 1}[result.status]


def _project(args) -> Project:
    root = args.project or os.environ.get("URDF2VLA_PROJECT") or "."
    return Project(root)


def cmd_init(args) -> int:
    root = Path(args.dir).resolve()
    result = SkillResult(skill="init")
    if (root / "project.yaml").exists() and not args.force:
        result.fail(f"{root}/project.yaml は既にあります（上書きするなら --force）")
        return _emit(result)
    template = None
    from_model = getattr(args, "from_model", None)
    if from_model:
        from urdf2vla.models import PUBLISHED, example_for

        example = example_for(from_model)
        if example is None:
            result.fail(f"知らないモデルです: {from_model}（--from-model に使えるもの: {', '.join(PUBLISHED)}）")
            return _emit(result)
        args.from_ = str(example)
    if args.from_:
        src = Path(args.from_).resolve()
        template = src.read_text()
        raw_urdf = (yaml.safe_load(template).get("robot") or {}).get("urdf")
        if not raw_urdf:
            result.fail(f"{src} に robot.urdf がありません")
            return _emit(result)
        urdf = (src.parent / Path(raw_urdf).expanduser()).resolve()
    elif args.urdf:
        urdf = Path(args.urdf).expanduser().resolve()
        if urdf.suffix == ".xacro":
            result.fail(f"{urdf.name} は xacro です。先に URDF に展開してください: urdf2vla xacro {args.urdf} -o {Path(args.dir) / 'robot' / (urdf.name.split('.')[0] + '.urdf')}")
            return _emit(result)
    else:
        result.fail("--urdf か --from（--from-model）を指定してください")
        return _emit(result)
    if not urdf.exists():
        fetch = Path(args.from_).resolve().parent / "fetch_urdf.sh" if args.from_ else None
        hint = f"（この例の URDF は同梱していません。先に bash {os.path.relpath(fetch)} で取得してください）" if fetch and fetch.exists() else ""
        result.fail(f"URDF が見つかりません: {urdf}{hint}")
        return _emit(result)
    root.mkdir(parents=True, exist_ok=True)
    rel = os.path.relpath(urdf, root)
    if rel.count("..") > 3:  # 遠い場所なら絶対パスの方が読みやすい
        rel = str(urdf)
    if template is not None:
        # コメントを残したまま robot.urdf だけ新しい場所からの相対パスに書き換える
        text = re.sub(r"(?m)^(\s*urdf:\s*).*$", lambda m: m.group(1) + rel, template, count=1)
        if args.name:
            text = re.sub(r"(?m)^name:.*$", f"name: {args.name}", text, count=1)
        if from_model:
            from urdf2vla.models import pin_default_pose

            text = pin_default_pose(text, from_model)
    else:
        text = PROJECT_TEMPLATE.format(name=args.name or root.name, urdf=rel)
    (root / "project.yaml").write_text(text)
    result.outputs["project"] = str(root / "project.yaml")
    result.next = ["inspect_robot"]
    if from_model:
        from urdf2vla.models import download, install_modality, model_dir

        dest = model_dir(root, from_model)
        if not args.no_download:
            print(f"[urdf2vla] downloading {from_model} → {dest}（約 12 GB）", file=sys.stderr, flush=True)
            try:
                download(from_model, dest)
            except Exception as e:  # noqa: BLE001  ネットワーク・認証の失敗はそのまま伝える
                result.fail(f"{from_model} を取得できませんでした（{type(e).__name__}: {e}）。hf auth login を確かめるか、--no-download で作ってから hf download {from_model} --local-dir {dest} で取得してください。")
                return _emit(result)
            mod = install_modality(dest, root)
            if mod is None:
                result.fail(f"{dest} に urdf2vla_modality_*.py がありません（urdf2vla で学習したモデルではないかもしれません）")
                return _emit(result)
            result.outputs["modality"] = str(mod)
        result.outputs["model"] = str(dest)
        model_rel = os.path.relpath(dest, root)
        result.data = {
            "evaluate": f"urdf2vla evaluate_vla --project {args.dir} --model {model_rel} --episodes 20 --video",
            "steps_before_evaluate": [s for s in PIPELINE if s not in ("collect_dataset", "convert_dataset", "train_vla", "evaluate_vla")],
        }
        if args.no_download:
            result.warnings.append(f"モデルはまだ取得していません: hf download {from_model} --local-dir {dest} の後、"
                                   f"{model_rel}/urdf2vla_modality_*.py を datasets/demos_gr00t/ にコピーしてください。")
    return _emit(result)


def cmd_xacro(args) -> int:
    """xacro を URDF に展開する（ROS がなくても $(find pkg) を解決する）。"""
    from urdf2vla.urdf.xacro_expand import expand

    result = SkillResult(skill="xacro")
    src = Path(args.file).expanduser()
    if not src.exists():
        result.fail(f"ファイルが見つかりません: {src}")
        return _emit(result)
    if args.output:
        out = Path(args.output).expanduser()
    elif src.name.endswith(".urdf.xacro"):
        out = src.with_name(src.name[: -len(".xacro")])
    else:
        out = src.with_suffix(".urdf")
    mappings = {}
    for a in args.args:
        if ":=" not in a:
            result.fail(f"xacro の引数は name:=value の形で書いてください: {a}")
            return _emit(result)
        k, v = a.split(":=", 1)
        mappings[k] = v
    try:
        used = expand(src, out, mappings, [Path(p).expanduser() for p in args.package_path])
    except Exception as e:  # noqa: BLE001 - xacro の誤り（include・引数・パッケージ）をそのまま伝える
        result.fail(f"xacro の展開に失敗しました: {e}")
        return _emit(result)
    result.outputs["urdf"] = str(out)
    result.data["packages"] = used
    result.next = ["init"]
    return _emit(result)


def cmd_skills(args) -> int:
    items = [SKILLS[n].describe() for n in [*PIPELINE, *OPTIONAL] if n in SKILLS]
    if args.json:
        print(json.dumps({"pipeline": [i["name"] for i in items], "skills": items}, ensure_ascii=False, indent=2))
    else:
        for i in items:
            print(f"[phase {i['phase']}] {i['name']:<24} ({i['runs_in']}) {i['summary']}")
    return 0


def next_skills(project: Project) -> list[str]:
    state = project.state()
    out = []
    for name in PIPELINE:
        if name not in SKILLS:
            break
        status = state.get(name, {}).get("status")
        if not SKILLS[name].satisfied(status):
            out.append(name)
            break
    return out


def cmd_status(args) -> int:
    project = _project(args)
    state = project.state()
    rows = []
    for name in PIPELINE:
        if name not in SKILLS:
            continue
        s = state.get(name, {})
        rows.append({"skill": name, "phase": SKILLS[name].phase, "status": s.get("status", "pending"), "finished_at": s.get("finished_at")})
    out = {"project": str(project.root), "steps": rows, "next": next_skills(project)}
    # 止まっている工程: 失敗は diagnose で原因を、質問待ちは answer で回答を（どちらも、その工程からやり直す）
    attention = []
    for r in rows:
        if r["status"] == "error":
            attention.append({"skill": r["skill"], "status": "error", "log": state[r["skill"]].get("log"),
                              "do": f"urdf2vla diagnose --project {project.root} --skill {r['skill']}"})
        elif r["status"] == "needs_input":
            try:
                resume = (json.loads((project.logs / f"latest_{r['skill']}.json").read_text()).get("next") or [r["skill"]])[0]
            except (OSError, ValueError):
                resume = r["skill"]
            attention.append({"skill": r["skill"], "status": "needs_input",
                              "do": f"logs/latest_{r['skill']}.json の questions に `urdf2vla answer --project {project.root} key=value` で答え、{resume} からやり直す"})
    if attention:
        out["attention"] = attention
    try:  # 設定を変えた後に作り直していない生成物
        from urdf2vla.diagnosis_evidence import stale_warnings

        stale = stale_warnings(project)
    except Exception:  # noqa: BLE001
        stale = []
    if stale:
        out["stale"] = stale
        try:  # 古い生成物があれば、次はそれを作り直すいちばん前の工程（その先に進むと古い設定のまま記録してしまう）
            from urdf2vla.diagnosis_evidence import (
                REGENERATED_BY,
                project_override_drift,
                task_selection_drift,
            )

            drift = project_override_drift(project) + task_selection_drift(project)
            gens = [g for g in (REGENERATED_BY.get(d["file"]) for d in drift) if g in PIPELINE]
            if gens:
                first = min(gens, key=PIPELINE.index)
                if not out["next"] or out["next"][0] not in PIPELINE or PIPELINE.index(first) < PIPELINE.index(out["next"][0]):
                    out["next"] = [first]
        except Exception:  # noqa: BLE001, S110 - next の補正の失敗で status を止めない
            pass
    try:  # project.yaml・answers.yaml を、最後に実行した後に変えた工程。どの値が関係するかは分からないので、変えた値を使う工程からやり直す
        from urdf2vla.diagnosis_evidence import inputs_changed

        changed = inputs_changed(project)
    except Exception:  # noqa: BLE001
        changed = []
    if changed:
        out["inputs_changed_after"] = changed
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_show(args) -> int:
    project = _project(args)
    name = args.file if args.file.endswith(".yaml") else f"{args.file}.yaml"
    data = project.read_generated(name)
    print(yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
    return 0


def _parse_value(raw: str):
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError:
        return raw


def cmd_answer(args) -> int:
    project = _project(args)
    result = SkillResult(skill="answer")
    values = {}
    for item in args.items:
        if "=" not in item:
            result.fail(f"key=value の形で指定してください: {item}")
            return _emit(result)
        k, v = item.split("=", 1)
        values[k.strip()] = _parse_value(v.strip())
    project.set_answers(values)
    result.outputs["answers"] = project.rel(project.root / "answers.yaml")
    result.data = {"recorded": values}
    # 回答を取り込むのは、質問した工程の結果の next（例: 初期姿勢は configure_robot）（質問した工程そのものではない）
    result.next = project.resume_after_answer(values) or next_skills(project) or ["configure_robot"]
    return _emit(result)


def cmd_diagnose(args) -> int:
    project = _project(args)
    result = SkillResult(skill="diagnose")
    target = args.skill
    latest = project.logs / f"latest_{target}.json" if target else None
    if target is None:
        failed = [n for n, s in project.state().items() if s.get("status") == "error"]
        target = failed[-1] if failed else None
        latest = project.logs / f"latest_{target}.json" if target else None
    if not latest or not latest.exists():
        result.data = {"findings": [], "note": "エラーになった Skill はありません"}
        return _emit(result)
    last = SkillResult.model_validate(json.loads(latest.read_text()))
    text = "\n".join(last.errors + last.warnings)
    log_tail = ""
    if last.log and (project.root / last.log).exists():
        log_tail = tail(project.root / last.log, 200)
        text += "\n" + log_tail
    findings = diagnose_text(text)
    from urdf2vla.diagnosis import build_diagnosis

    phase = SKILLS[target].phase if target in SKILLS else None
    try:
        diagnosis = build_diagnosis(project, target, last, log_tail, phase, findings)
    except Exception as e:  # noqa: BLE001 - 構造化の解析が壊れても、従来の findings と log_tail は返す
        diagnosis = {"failure_kind": f"{target}.unknown", "stage": {"skill": target, "phase": phase, "failed_checks": []},
                     "observed": [], "candidates": [], "unknown": [f"構造化した診断を作れませんでした（{type(e).__name__}: {e}）。findings と log_tail を見てください。"],
                     "next_safe_action": {"action": "直さずに確かめる: エラー文とログの末尾をユーザに見せる。", "rerun_from": target, "then_rerun": [],
                                          "safe_to_rerun_when": "原因が分かるまで、同じ工程をそのまま繰り返さない。", "side_effects": ""}}
    if diagnosis.get("candidates") is not None and diagnosis.get("status"):
        # 文言の一致だけでは原因を区別できないので、設定を変える対処（auto_fix でないもの）は findings に出さない。
        # 直し方は data.diagnosis の recommended_fix だけ（環境の対処 = コンテナの起動・timeout・GLX は残す）
        findings = [f if f.get("auto_fix") else {**f, "fix": "", "fix_withheld": "設定の変更は data.diagnosis の recommended_fix と checks を見てください。"}
                    for f in findings]
    result.data = {"skill": target, "errors": last.errors, "findings": findings, "log_tail": log_tail[-3000:], "diagnosis": diagnosis}
    return _emit(result)


def cmd_teleop_keys(args) -> int:
    """端末のキー入力を collect_dataset --device socket に送る（GUI 不要の teleop）。"""
    import socket
    import termios
    import tty

    try:
        sock = socket.create_connection(("127.0.0.1", args.port), timeout=5)
    except OSError:
        print(f"127.0.0.1:{args.port} に接続できません。先に `urdf2vla collect_dataset --device socket` を起動してください。", file=sys.stderr)
        return 1
    print("W/S A/D Q/E: 移動  Z/X T/G C/V: 回転  K: グリッパ  N: arm 切替  R: やり直し  ESC: 終了（Ctrl-C でこの画面だけ終了）")
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        while True:
            ch = sys.stdin.read(1)
            if ch == "\x03":
                break
            key = "ESC" if ch == "\x1b" else ch.upper()
            sock.sendall((key + "\n").encode())
            if key == "ESC":
                break
    except KeyboardInterrupt:
        pass
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        sock.close()
    return 0


_PUBLIC_IP_SERVICES = ("https://checkip.amazonaws.com", "https://api.ipify.org")


def _detect_public_ip() -> str | None:
    """--livestream 1 で --public-ip がないとき、クライアントが接続する IPv4 を調べる（調べられなければ None）。
    環境変数 URDF2VLA_PUBLIC_IP があればそれ、なければ外から見えるアドレスを返すサービスに聞く（クラウドの VM の公開 IP）。"""
    import urllib.request

    env = os.environ.get("URDF2VLA_PUBLIC_IP", "").strip()
    if env:
        return env
    for url in _PUBLIC_IP_SERVICES:
        try:
            with urllib.request.urlopen(url, timeout=5) as response:  # 固定の https の URL
                text = response.read(64).decode("ascii", "replace").strip()
            ipaddress.IPv4Address(text)
            return text
        except (OSError, ValueError):
            continue
    return None


def _livestream_problem(mode: int | None, public_ip: str | None) -> str | None:
    """--livestream / --public-ip の組み合わせの誤り（なければ None）。"""
    if (mode == 1) != (public_ip is not None):
        return "--public-ip は --livestream 1 と一緒に使います。"
    if public_ip is not None:
        try:
            ipaddress.IPv4Address(public_ip)
        except ValueError:
            return (
                f"--public-ip は IPv4 アドレスで指定してください（{public_ip!r}）。"
                "ホスト名なら VM で getent ahostsv4 <ホスト名> を実行して IPv4 を調べます。"
            )
    return None


def run_skill(name: str, args) -> int:
    spec = SKILLS[name]
    if name in ("launch_sim", "collect_dataset", "record_source_demos", "generate_mimic"):
        if args.livestream == 1 and not args.public_ip:
            args.public_ip = _detect_public_ip()
            if args.public_ip is None:
                result = SkillResult(skill=name)
                result.fail("--livestream 1 の接続先（この VM の公開 IPv4）を自動で調べられませんでした。--public-ip <IPv4> で指定してください。")
                return _emit(result)
            print(f"[urdf2vla] 配信の接続先: {args.public_ip}（自動で調べました。配信クライアントの Server に入れます。違うときは --public-ip <IPv4>）", file=sys.stderr)
        problem = _livestream_problem(args.livestream, args.public_ip)
        if problem:
            result = SkillResult(skill=name)
            result.fail(problem)
            return _emit(result)
    project = _project(args)
    log_path = project.new_log(name)
    opts = {a.flags[0].lstrip("-").replace("-", "_"): getattr(args, a.flags[0].lstrip("-").replace("-", "_"), None) for a in spec.args}
    state = project.state()
    missing = [r for r in spec.requires if not SKILLS[r].satisfied(state.get(r, {}).get("status"))]
    if missing:
        result = SkillResult(skill=name)
        result.fail(f"先に {', '.join(missing)} を成功させてください。")
        result.next = missing[:1]
        return _emit(result)

    if spec.runs_in == "host":
        result = SkillResult(skill=name, log=project.rel(log_path))
        log = open_logger(log_path, name)
        try:
            spec.func(project, opts, result, log)
        except (UrdfError, ProjectError, ValueError) as e:
            result.fail(str(e))
            log.error("%s", e)
        except Exception as e:  # noqa: BLE001
            result.fail(f"{type(e).__name__}: {e}")
            log.error("%s", traceback.format_exc())
    else:
        extra = []
        for a in spec.args:
            key = a.flags[0].lstrip("-").replace("-", "_")
            val = getattr(args, key, None)
            if key == "timeout" or val in (None, False):
                continue
            extra += [a.flags[0]] if val is True else [a.flags[0], str(val)]
        stream_hint(spec.runs_in)
        timeout = None if getattr(args, "livestream", False) else getattr(args, "timeout", None)
        result = run_sim_skill(load_runtime(spec.runs_in), name, project, extra, log_path, timeout, kind=spec.runs_in)
    if result.status == "error" and not result.next:
        result.next = ["diagnose"]
    try:  # 設定を変えた後に、前の工程の生成物を作り直していない。警告だけで、結果は変えない
        from urdf2vla.diagnosis_evidence import stale_warnings

        result.warnings += [w for w in stale_warnings(project, name) if w not in result.warnings]
    except Exception:  # noqa: BLE001, S110 - 警告の計算の失敗で工程の結果を変えない
        pass
    project.record(result, inputs_hash=file_hash(project.root / "project.yaml", project.root / "answers.yaml"))
    return _emit(result)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="urdf2vla", description="URDF から Isaac Sim 上の VLA 開発環境を作る")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="プロジェクトを作る")
    s.add_argument("dir")
    s.add_argument("--urdf", help="ロボットの URDF")
    s.add_argument("--from", dest="from_", help="例の project.yaml から作る（examples/*/project.yaml）")
    s.add_argument("--from-model", dest="from_model", help="公開した学習済みモデル（Hugging Face の ID）と同じロボット・初期姿勢で作り、モデルを training/ に取得する")
    s.add_argument("--no-download", action="store_true", help="--from-model: モデルを取得しない（プロジェクトだけ作る）")
    s.add_argument("--name")
    s.add_argument("--force", action="store_true")

    s = sub.add_parser("xacro", help="xacro を URDF に展開する（ROS がなくても $(find pkg) を、記述のリポジトリの package.xml から解決する）")
    s.add_argument("file", help="展開する .xacro（例: robot/crx5ia.urdf.xacro）")
    s.add_argument("args", nargs="*", help="xacro の引数 name:=value（例: ur_type:=ur5）")
    s.add_argument("-o", "--output", help="書き出す URDF（既定: 同じ場所の .urdf）")
    s.add_argument("--package-path", action="append", default=[], help="パッケージを探す追加のフォルダ（既定: .xacro のある git のリポジトリ全体）")

    s = sub.add_parser("skills", help="Skill 一覧")
    s.add_argument("--json", action="store_true")

    for name, helptext in (("status", "工程の状態と次の Skill"), ("answer", "質問に回答する"), ("show", "生成された設定を表示"), ("diagnose", "失敗の原因と対処")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("--project")
        if name == "answer":
            s.add_argument("items", nargs="+", help="key=value")
        if name == "show":
            s.add_argument("file", help="robot_metadata / robot_config / task / cameras ...")
        if name == "diagnose":
            s.add_argument("--skill")

    s = sub.add_parser("doctor", help="実行環境を検査する（GPU ドライバ、Docker、image・コンテナ、ディスク、アセットサーバ）。最初と、環境がおかしいときに")
    s.add_argument("--offline", action="store_true", help="アセットサーバに届くかは調べない")

    s = sub.add_parser("view", help="ブラウザでロボット・把持点・台・カメラを 3D で確かめ、質問に答える（pip install -e '.[view]' が必要）")
    s.add_argument("--project")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=8080)

    s = sub.add_parser("teleop-keys", help="端末のキー入力で teleop する（collect_dataset --device socket と一緒に使う）")
    s.add_argument("--port", type=int, default=50555)

    for name in [*PIPELINE, *OPTIONAL]:
        if name not in SKILLS:
            continue
        spec = SKILLS[name]
        s = sub.add_parser(name, help=spec.summary)
        s.add_argument("--project")
        for a in spec.args:
            s.add_argument(*a.flags, **a.kwargs)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "init":
            return cmd_init(args)
        if args.cmd == "xacro":
            return cmd_xacro(args)
        if args.cmd == "skills":
            return cmd_skills(args)
        if args.cmd == "status":
            return cmd_status(args)
        if args.cmd == "show":
            return cmd_show(args)
        if args.cmd == "answer":
            return cmd_answer(args)
        if args.cmd == "diagnose":
            return cmd_diagnose(args)
        if args.cmd == "teleop-keys":
            return cmd_teleop_keys(args)
        if args.cmd == "doctor":
            from urdf2vla.doctor import default_runtimes, run_doctor
            from urdf2vla.runtime.config import URDF2VLA_ROOT

            return _emit(run_doctor(URDF2VLA_ROOT, default_runtimes(), assets=not args.offline))
        if args.cmd == "view":
            try:
                import viser  # noqa: F401
                import yourdfpy  # noqa: F401
            except ImportError as e:
                print(f"[urdf2vla] view には追加のパッケージが必要です（{e.name} がありません）: uv pip install -e '.[view]'", file=sys.stderr)
                return 1
            from urdf2vla.view import run_viewer

            run_viewer(_project(args), host=args.host, port=args.port)
            return 0
        return run_skill(args.cmd, args)
    except ProjectError as e:
        r = SkillResult(skill=args.cmd)
        r.fail(str(e))
        return _emit(r)


if __name__ == "__main__":
    sys.exit(main())
