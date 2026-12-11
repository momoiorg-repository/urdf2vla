"""record_source_demos / generate_mimic（ホスト）: Isaac Lab Mimic で、少数の元のデモから物体の位置を変えたデモを生成して記録する。

record_source_demos は 1 の工程だけ（人の操作で元のデモを記録する。配信もできる）。generate_mimic は、--source-device を
省けば record_source_demos が記録した元のデモを使って 2・3 の工程を、--source-device を付ければ 1〜3 を続けて実行する。
3 つの工程を Isaac Sim で順に実行する（それぞれ別のプロセス）:
  1. mimic_source:   元のデモを集める（Mimic の datagen_info 付き。datasets/<name>_mimic_src.hdf5）。--source-device で
                     scripted（スクリプト）か、人の操作（socket: 別の端末の `urdf2vla teleop-keys` / keyboard）
双腕では、元のデモで物体を掴んだ腕（デモごとに同じ腕）が作業する腕になり、もう一方の腕は止まったまま写す。
  2. mimic_generate: Isaac Lab Mimic の生成を --trials 回試す（成功分を datasets/<name>_mimic_gen.hdf5）
  3. collect_dataset --device mimic: 生成したエピソードを再生し、画像付きの urdf2vla のデータセットに記録する
"""

from __future__ import annotations

import sys

from urdf2vla.project import Project
from urdf2vla.registry import LIVESTREAM_ARGS, Arg, skill
from urdf2vla.result import SkillResult
from urdf2vla.runtime.config import load_runtime
from urdf2vla.runtime.dispatch import run_sim_skill
from urdf2vla.schema.robot import RobotConfig
from urdf2vla.schema.task import TaskConfig

_STEP_TEXT = {  # 工程ごとに端末（stderr）に出す案内。結果の JSON は stdout
    "mimic_source": "元のデモを記録しています",
    "mimic_generate": "Mimic でデモを生成しています",
    "collect_dataset": "生成したデモを画像付きで記録しています",
}
_CONNECT_HINT = "[urdf2vla] Isaac Sim の起動に 30 秒〜1 分かかります。その後、配信クライアントで接続してください"
_RECONNECT_HINT = "[urdf2vla] 前の工程の配信は終わりました。Isaac Sim の起動（30 秒〜1 分）の後、配信クライアントでもう一度接続してください"


def _mimic_problem(project: Project) -> str | None:
    """Mimic で使えないロボット・タスクなら理由（使えるなら None）。"""
    robot = RobotConfig.model_validate(project.read_generated("robot_config.yaml"))
    if len(robot.arms) > 2:
        return "Mimic は腕が 1 本か 2 本のロボットで使えます。"
    if not robot.grippers:
        return "Mimic の Pick & Place にはグリッパが要ります。"
    task = TaskConfig.model_validate(project.read_generated("task.yaml"))
    if len(task.objects) != 1 or not task.target.is_container:
        return "Mimic は物体 1 つと容器のタスクで使います。project.yaml の task.objects を 1 つ（例: [color_cube]）にし、configure_task からやり直してください。"
    return None


def _stream_args(opts: dict) -> list[str]:
    if not opts.get("livestream"):
        return []
    stream = ["--livestream", str(opts["livestream"])]
    if opts.get("public_ip"):
        stream += ["--public-ip", str(opts["public_ip"])]
    return stream


def _run_steps(project: Project, steps: list[tuple[str, list[str]]], timeout, result: SkillResult, log, skill_name: str) -> dict:
    """工程を順に Isaac Sim で実行する。失敗したら result を error にして止める。工程ごとの data を返す。"""
    sim = load_runtime("sim")
    data: dict = {}
    for k, (name, extra) in enumerate(steps, 1):
        if name == "collect_dataset":  # 生成で成功したエピソードをすべて再生する
            n = int(data["mimic_generate"].get("generated_successes") or 0)
            extra = extra + ["--num-demos", str(n), "--max-attempts", str(n)]
        log.info("%s %s", name, " ".join(extra))
        sim_log = project.new_log(name)
        streaming = "--livestream" in extra
        print(f"[urdf2vla] {skill_name}: {k}/{len(steps)} {_STEP_TEXT[name]}（ログ: {project.rel(sim_log)}）", file=sys.stderr, flush=True)
        if streaming:
            # 工程ごとに Isaac Sim を起動し直すので、前の工程の配信は切れる
            print(_CONNECT_HINT if k == 1 else _RECONNECT_HINT, file=sys.stderr, flush=True)
        # 人が配信を見ながら操作する工程（元のデモ）は、終わるまで待つ（collect_dataset --livestream と同じ）。
        # 生成と画像付きの記録は人を待たないので、配信しても時間の上限を残す
        r = run_sim_skill(sim, name, project, extra, sim_log, None if streaming and name == "mimic_source" else timeout)
        result.outputs.update(r.outputs)
        result.outputs[f"{name}_log"] = project.rel(sim_log)
        result.warnings += r.warnings
        data[name] = r.data
        if r.status == "error":
            result.errors += [f"{name}: {e}" for e in r.errors]
            result.status = "error"
            break
    return data


@skill(
    "record_source_demos",
    phase=2,
    runs_in="host",
    summary="Isaac Lab Mimic の元のデモを記録する（人の操作: keyboard / socket、またはスクリプト）。generate_mimic がこれを使ってデモを増やす（物体 1 つ + 容器のタスク）",
    inputs=["generated/teleop.yaml", "generated/vla_interface.yaml"],
    outputs=["datasets/<name>_mimic_src.hdf5"],
    requires=["setup_teleoperation"],
    args=[
        Arg(("--device",), {"choices": ["keyboard", "socket", "scripted"], "default": "keyboard",
                            "help": "元のデモを記録する装置: keyboard（Isaac Sim の画面か配信）/ socket（別の端末の urdf2vla teleop-keys）/ scripted"}),
        Arg(("--num-demos",), {"type": int, "default": 2, "help": "記録する成功デモの数（試行は人の操作なら 10 倍まで）"}),
        Arg(("--dataset",), {"default": "demos", "help": "datasets/<名前>_mimic_src.hdf5（generate_mimic の --dataset と同じ名前にする）"}),
        Arg(("--seed",), {"type": int, "default": 0}),
        Arg(("--timeout",), {"type": float, "default": 7200.0, "help": "秒数の上限（--livestream では無制限）"}),
        *LIVESTREAM_ARGS,
    ],
)
def record_source_demos(project: Project, opts: dict, result: SkillResult, log) -> None:
    problem = _mimic_problem(project)
    if problem:
        result.fail(problem)
        return
    extra = ["--dataset", opts["dataset"], "--seed", str(opts["seed"]), "--source-demos", str(opts["num_demos"]),
             "--source-device", opts.get("device") or "keyboard", *_stream_args(opts)]  # fmt: skip
    data = _run_steps(project, [("mimic_source", extra)], opts.get("timeout"), result, log, "record_source_demos")
    result.data = data.get("mimic_source", {})
    if result.status != "error":
        result.next = ["generate_mimic"]


@skill(
    "generate_mimic",
    phase=2,
    runs_in="host",
    summary="Isaac Lab Mimic で、少数の元のデモ（record_source_demos で記録したもの、または --source-device で集めるもの）から物体の位置を変えたデモを --trials 回生成し、成功分を記録する（物体 1 つ + 容器のタスク。単腕・双腕）",
    inputs=["generated/teleop.yaml", "generated/vla_interface.yaml"],
    outputs=["datasets/<name>_mimic_src.hdf5", "datasets/<name>_mimic_gen.hdf5", "datasets/<name>.hdf5"],
    requires=["setup_teleoperation"],
    args=[
        Arg(("--source-demos",), {"type": int, "default": 10, "help": "--source-device のとき: 集める元のデモの数"}),
        Arg(("--source-device",), {"choices": ["scripted", "socket", "keyboard"], "default": None,
                                   "help": "元のデモを集めてから生成する: scripted（スクリプト）/ socket（別の端末の urdf2vla teleop-keys）/ keyboard。"
                                           "省くと record_source_demos で記録した元のデモを使う（なければ scripted で集める）"}),  # fmt: skip
        Arg(("--trials",), {"type": int, "default": 100, "help": "Mimic の生成を試す回数（generation_num_trials。成功するまで続けない）"}),
        Arg(("--dataset",), {"default": "demos", "help": "datasets/<名前>.hdf5"}),
        Arg(("--seed",), {"type": int, "default": 0}),
        Arg(("--timeout",), {"type": float, "default": 7200.0, "help": "工程ごとの秒数の上限（--livestream では元のデモの工程は無制限）"}),
        *LIVESTREAM_ARGS,  # すべての工程（元のデモ・生成・画像付きの記録）を配信する。工程ごとに接続し直す
    ],
)
def generate_mimic(project: Project, opts: dict, result: SkillResult, log) -> None:
    problem = _mimic_problem(project)
    if problem:
        result.fail(problem)
        return
    ds = opts["dataset"]
    base = ["--dataset", ds, "--seed", str(opts["seed"])]
    src = project.root / "datasets" / f"{ds}_mimic_src.hdf5"
    reuse = opts.get("source_device") is None and src.exists()
    steps = []
    if reuse:
        teleop = project.generated / "teleop.yaml"
        if teleop.exists() and src.stat().st_mtime < teleop.stat().st_mtime:
            result.fail(f"{project.rel(src)} は setup_teleoperation より前に記録されたものです。record_source_demos で記録し直すか、"
                        "--source-device scripted を付けて集め直してください。")  # fmt: skip
            return
        print(f"[urdf2vla] generate_mimic: 元のデモ {project.rel(src)}（record_source_demos で記録したもの）を使います", file=sys.stderr, flush=True)
        result.outputs["mimic_source"] = project.rel(src)
    else:
        device = opts.get("source_device") or "scripted"
        steps.append(("mimic_source", base + ["--source-demos", str(opts["source_demos"]), "--source-device", device] + _stream_args(opts)))
    steps += [
        ("mimic_generate", base + ["--trials", str(opts["trials"])] + _stream_args(opts)),
        ("collect_dataset", ["--device", "mimic", "--source", f"datasets/{ds}_mimic_gen.hdf5", "--dataset", ds, "--seed", str(opts["seed"])]
                            + _stream_args(opts)),
    ]  # fmt: skip
    data = _run_steps(project, steps, opts.get("timeout"), result, log, "generate_mimic")
    result.data = data
    if result.status != "error":
        gen = data.get("mimic_generate", {})
        source = data.get("mimic_source", {}).get("saved")
        if reuse:
            source = _recorded_count(project)
        result.data["summary"] = {
            "source_demos": source,
            "source_reused": reuse,
            "trials": gen.get("trials"),
            "generated_successes": gen.get("generated_successes"),
            "recorded_demos": data.get("collect_dataset", {}).get("saved"),
        }
        result.next = ["convert_dataset"]


def _recorded_count(project: Project) -> int | None:
    """record_source_demos の結果に書いた、記録できた元のデモの数（なければ None）。"""
    import json

    f = project.logs / "latest_record_source_demos.json"
    try:
        return json.loads(f.read_text()).get("data", {}).get("saved")
    except (OSError, ValueError):
        return None
