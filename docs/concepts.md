# How urdf2vla works

urdf2vla is a command that goes from a robot's URDF to a trained and evaluated VLA in **steps** (skills), one at a
time. Each step checks its own result and asks only what the URDF can't tell it. This page covers the rules of the
tool, which are the same for every robot. The case studies ([Franka](tutorial.md), [FANUC CRX](guides/from-scratch.md))
show them in a real run.

## Steps {#steps}

| Stage | Steps | Runs in | What it does |
|---|---|---|---|
| Build the settings | `inspect_robot` → `configure_robot` → `configure_task` → `configure_camera` | your machine (under a second) | reads the URDF and writes the robot, table and object, and camera settings to `generated/` |
| Import and check | `import_robot` → `launch_sim` | the simulation container | converts the robot to Isaac Sim's USD and checks physics, cameras and grasping |
| Record | `configure_vla_interface` → `setup_teleoperation` → `collect_dataset` (or `record_source_demos` → `generate_mimic`) | mostly the simulation container | sets the model's inputs and outputs and records demonstrations ([recording guide](guides/recording.md)) |
| Train and evaluate | `convert_dataset` → `train_vla` → `evaluate_vla` | the GR00T container (evaluation also uses the simulation container) | converts the recordings, fine-tunes GR00T N1.7 and measures the success rate in simulation ([training guide](guides/training.md)) |

A step doesn't start until the steps it needs are done. What each step needs, reads and writes, and its options, are
in the [reference](reference.md).

## The project folder {#layout}

Make one project per robot under `projects/` inside the urdf2vla repository. Put the robot description inside the
project too (`robot/`): everything stays in one folder, and the Isaac Sim container can read it as is (the container
mounts the whole repository). `projects/` is ignored by git.

```text
urdf2vla/                        ← your clone of urdf2vla (run the commands here)
├── projects/
│   └── my_robot/                ← a project (any name; urdf2vla init writes its project.yaml)
│       ├── project.yaml         ← the only file you edit
│       ├── answers.yaml         ← answers to questions (written by urdf2vla answer)
│       ├── robot/               ← the robot description (you put it here)
│       │   ├── <name>_description/  ← the maker's description, cloned (xacro and meshes)
│       │   └── <model>.urdf     ← the URDF expanded by urdf2vla xacro
│       ├── generated/           ← settings written by the steps (don't edit; use overrides in project.yaml)
│       ├── build/               ← the robot for Isaac Sim (USD) and the check reports (*_report.yaml)
│       ├── snapshots/           ← camera images from launch_sim
│       ├── datasets/            ← recorded demonstrations (*.hdf5)
│       ├── logs/                ← each step's log and last result (latest_<step>.json)
│       └── state.json           ← the state of each step (read by urdf2vla status)
└── examples/ src/ docs/ …
```

Clone or copy the description into `robot/`. A symbolic link to somewhere else isn't followed when meshes are looked
up, and the simulation container (which reads only the repository the project is in) can't read it either.

## The JSON result {#json}

Each command prints its result as JSON and also saves it to `logs/latest_<step>.json`. Look at three keys:

| Key | Meaning |
|---|---|
| `status` | `ok` (done; exit code 0), `needs_input` (answer the questions; 2) or `error` (stopped; 1; run `urdf2vla diagnose`) |
| `next` | the step to run next |
| `warnings` | not a stop, but worth knowing (for example "mounting the Robotiq 2F-85 on 'fanuc_flange'") |

On `error`, `errors` says why. The other fields (`questions`, `outputs`, `data`, …) are in the [reference](reference.md).
With the exit codes, a shell script can decide whether to continue, wait for input or stop
([automation](reference.md#automation)).

!!! note "Messages are in Japanese"
    urdf2vla's command output, questions and the comments in `project.yaml` are currently in Japanese. The keys
    (`arms.0.ee_link`, `status`, …) and file names are the same in every language, and these guides explain each of them.

## Answering questions {#answer}

On `needs_input`, each item in `questions` holds what is asked (`key`, `prompt`) and the candidates (`candidates`) or a
suggestion (`suggestion`). There are three ways to answer:

- Write it under `robot:` in `project.yaml`. What you write there in advance is not asked.
- Answer with `urdf2vla answer --project … key=value` (it goes to `answers.yaml`). To take the suggested starting
  pose, use `robot.default_pose=suggested`.
- Answer in [`urdf2vla view`](guides/view.md), looking at the robot in 3D (saved to the same `answers.yaml`).

After answering, rerun from the step in the result's `next`. The list of questions you may get is in
[Bring your own robot](guides/your-robot.md#run).

<figure markdown="span">
  ![The question panel of urdf2vla view with the CRX-3iA](assets/view_questions_crx3ia.png){ width="900" }
  <figcaption>The starting-pose question for the CRX-3iA in <code>urdf2vla view</code>. <b>提案の姿勢を見る</b> (show the
  suggested pose) moves the robot to the proposed pose before you answer <code>suggested</code>. The gray box stands in
  for the attached gripper, which the viewer doesn't load.</figcaption>
</figure>

## After changing a setting, run `status` {#status}

Don't edit the files in `generated/` (the next run rewrites them). Change `project.yaml`, and to change a generated
value, write it under `overrides:`. After you change a setting, `urdf2vla status` shows which step to rerun from. For
example, in the project of the [FANUC CRX case study](guides/from-scratch.md), switch the object to a lime:

```yaml
task:
  objects: [lime]
```

```bash
urdf2vla status --project projects/my_crx
```

```text
"next": ["configure_task"],
"stale": ["project.yaml の task.objects（['lime']）が generated/task.yaml に入っていません（今は ['color_cube']）。
          設定を変えた後に configure_task を再実行していません。configure_task から再実行してください。"],
"inputs_changed_after": [{"skill": "inspect_robot", …}, …]
```

- `stale`: the new value isn't in the generated settings yet (here: `task.objects` is `['lime']` but
  `generated/task.yaml` still has `['color_cube']`; rerun `configure_task`). `next` becomes the step that regenerates it.
- `inputs_changed_after`: the steps that ran before `project.yaml` or `answers.yaml` last changed. It can't tell which
  value changed, so when `stale` is empty, rerun from the step that uses the value you changed (if unsure, from
  `inspect_robot`; the host steps take under a second).

Rerun from the `next` step through `setup_teleoperation`. **If you change a setting that recording depends on, don't
mix the old demonstrations in: record under a new `--dataset` name** (appending to the same name stops, because
`collect_dataset` notices the different settings).

## When a step stops, run `diagnose` {#diagnose}

When a step stops with `"status": "error"`, run `urdf2vla diagnose` before repeating the step. It changes nothing. For
example, running `record_source_demos` in the same project with the default four objects:

```text
"errors": ["Mimic は物体 1 つと容器のタスクで使います。project.yaml の task.objects を 1 つ（例: [color_cube]。
           いまは 4 つ）にし、configure_task からやり直してください。"]
```

(Mimic works on a task with one object and a container: make `task.objects` one object, for example `[color_cube]`
(it has 4 now), and redo from `configure_task`.)

```bash
urdf2vla diagnose --project projects/my_crx
```

```text
"status": "identified"
"observed": [{"id": "F1", "fact": "工程のエラー" (the step's error), …},
             {"id": "F2", "fact": "生成されたタスクの物体" (objects in the generated task), "value": ["apple", "lime", "pear", "color_cube"]},
             {"id": "F3", "fact": "置き場所と、それが容器か" (the place, and whether it is a container), "value": {"key": "klt_bin", "container": true}}]
"recommended_fix": {"change": "project.yaml の task.objects を 1 つ（例: [color_cube]）にする（どの物体にするかはユーザが決める）。",
                    "requires_user_confirmation": true, "rerun_from": "configure_task"}
```

Read it in this order:

1. **The stopped step and the facts** (`stage`, `observed`): facts read from files, each with its `source`.
2. **Candidate causes** (`candidates`): candidates the facts support (`supported`) and unchecked ones (`unknown`). A
   candidate stays a candidate even when `status` is `identified`; on an unfamiliar failure it can be wrong.
3. **How to check** (`checks`) and **the fix** (`recommended_fix`): check, then fix. A fix with
   `requires_user_confirmation: true` (choosing the object, recording again, …) is yours to decide.

What each field means, and more examples: [Reading diagnose](troubleshooting.md#diagnose). For problems with the
machine (a container doesn't start, no GPU found), run `urdf2vla doctor`.

## You and an agent {#agent}

Codex or Claude Code runs the same steps ([Run with Codex or Claude Code](guides/claude-code.md)). The agent asks you
before it applies any fix, `recommended_fix` included, and before recording demonstrations again. When it asks, look
at the facts and checks from `diagnose` before you answer.
