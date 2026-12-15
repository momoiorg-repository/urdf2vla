# Build a robot from its description, from scratch (worked example)

This page takes one robot from `git clone` of the maker's published description (a ROS package) to demonstrations
recorded in Isaac Sim and multiplied with Isaac Lab Mimic. The example is the **FANUC CRX-5iA**, but the steps are the
same for any robot; each section has a "For your robot" note on what changes.

The outputs shown are from running these steps on an RTX 5080 machine on 2026-12-15, and the times are from that run.
Setup is assumed done (`urdf2vla doctor` reports `ok`; see [Brev](brev.md) or [local Linux](../install.md)). To try
every step with the bundled Franka first, see the [Franka tutorial](../tutorial.md); for swapping grippers or dual-arm
robots, see [Simulate your own robot from a URDF](your-robot.md).

## 0. Where things go {#layout}

Make one project per robot under `projects/` inside the urdf2vla repository. Put the robot description inside the
project too (`robot/`): everything stays in one folder, and the Isaac Sim container can read it as is (the container
mounts the whole repository). `projects/` is ignored by git.

```text
urdf2vla/                        ← your clone of urdf2vla (run the commands here)
├── projects/
│   └── my_crx/                  ← a project (any name; urdf2vla init writes its project.yaml)
│       ├── project.yaml         ← the only file you edit
│       ├── answers.yaml         ← answers to questions (written by urdf2vla answer)
│       ├── robot/               ← the robot description (you put it here)
│       │   ├── fanuc_description/   ← the maker's description, cloned (xacro and meshes)
│       │   └── crx5ia.urdf      ← the URDF expanded by urdf2vla xacro
│       ├── generated/           ← settings written by the steps (don't edit; use overrides in project.yaml)
│       ├── build/               ← the robot for Isaac Sim (USD) and the check reports (*_report.yaml)
│       ├── snapshots/           ← camera images from launch_sim
│       ├── datasets/            ← recorded demonstrations (*.hdf5)
│       ├── logs/                ← each step's log and last result (latest_<step>.json)
│       └── state.json           ← the state of each step (read by urdf2vla status)
└── examples/ src/ docs/ …
```

## 1. Get the robot description {#description}

```bash
cd ~/urdf2vla && source .venv/bin/activate
mkdir -p projects/my_crx/robot
git clone https://github.com/FANUC-CORPORATION/fanuc_description projects/my_crx/robot/fanuc_description
```

FANUC's repository holds the CRX (`fanuc_crx_description`) as well as the LR Mate, M-20 and others (about 630 MB, 6 s).
Each CRX model has `fanuc_crx_description/robot/<model>.urdf.xacro` (`crx3ia`, `crx5ia`, `crx10ia`, `crx10ia_l`,
`crx10ia_lp`, `crx20ia_l`, `crx30ia`).

!!! note "For your robot"
    A robot description is usually a ROS package named `<name>_description` (a folder with a `package.xml`), with
    xacro files (`*.urdf.xacro`) in `urdf/` or `robot/` and shape files in `meshes/`. Expand the outermost xacro, the
    one that starts with `<robot name="…">`, not a macro file that others `xacro:include`. If the maker publishes a
    URDF (`*.urdf`), skip the next section and put that URDF in `robot/`.
    Clone or copy the description into `robot/`. A symbolic link to somewhere else isn't followed when meshes are
    looked up, and the simulation container (which reads only the repository the project is in) can't read it either.

## 2. Expand the xacro into a URDF {#xacro}

```bash
urdf2vla xacro projects/my_crx/robot/fanuc_description/fanuc_crx_description/robot/crx5ia.urdf.xacro \
  -o projects/my_crx/robot/crx5ia.urdf
```

```json
{
  "skill": "xacro",
  "status": "ok",
  "outputs": {"urdf": ".../projects/my_crx/robot/crx5ia.urdf"},
  "data": {"packages": {"fanuc_crx_description": ".../projects/my_crx/robot/fanuc_description/fanuc_crx_description"}},
  "next": ["init"]
}
```

Robot xacro files read other files through ROS, as in `$(find fanuc_crx_description)`. On a machine without ROS (a
cloud GPU, for example) the plain `xacro` stops there (`No module named 'ament_index_python'`). `urdf2vla xacro` answers
those lookups from the `package.xml` files in the description repository (`data.packages` lists what it found). With
ROS 2 sourced, the plain `xacro` gives the same URDF.

!!! note "For your robot"
    - Pass xacro arguments as `name:=value` after the file (for example `ur_type:=ur5 name:=ur5` for UR).
    - If a package is in another repository (`パッケージ … が見つかりません`, package not found), add
      `--package-path <that folder>`.

Most of FANUC's xacro files (the CRX-5iA among them) lift the robot's base 0.75 m off the floor (`base_joint` under
`world`; the CRX-3iA and CRX-10iA/LP use 0 m). urdf2vla keeps that height, puts a grey stand under a raised base in the
simulation, and sets the table to the base height.

## 3. Create the project and answer the first question {#init}

```bash
urdf2vla init projects/my_crx --urdf projects/my_crx/robot/crx5ia.urdf
urdf2vla inspect_robot --project projects/my_crx
```

`init` writes `projects/my_crx/project.yaml` (`robot.urdf: robot/crx5ia.urdf`). `inspect_robot` reads the URDF and,
when something can't be read from it, returns `"status": "needs_input"` with `questions`. The CRX URDF has no gripper,
so it asks (command output is in Japanese):

```text
"status": "needs_input"
"key": "robot.gripper_joints"
"prompt": No gripper (finger) joints were found. The last joint of each arm (J6) turns more than half a turn, so it is
a wrist, not a finger; this URDF probably has no gripper. If it is an arm-only URDF, instead of answering, add
`gripper: {simready: robotiq_2f_85}` under robot in project.yaml to mount a gripper from NVIDIA's asset library on the
end of the arm (the mount frame is chosen from J6_link, flange, fanuc_flange, ee_link; change it with mount_link). …
```

Add the line under `robot:` as the question says. Since this example uses Mimic, also choose the object and the place
now (Mimic works on a task with one object and a container).

```yaml title="projects/my_crx/project.yaml (the changed parts)"
robot:
  urdf: robot/crx5ia.urdf
  gripper: {simready: robotiq_2f_85}   # mount a Robotiq 2F-85 on the end of the arm

overrides:
  task: {episode_length_s: 60}         # keyboard control is slow: 60 s per episode

task:
  objects: [color_cube]                # one object
  container: klt_bin                   # a bin as the place
```

!!! note "For your robot"
    If the URDF has a gripper, this question doesn't come up. The possible questions and their answers are listed in
    [Questions you may be asked](your-robot.md#run). Answer in `project.yaml` (under `robot:`) or with
    `urdf2vla answer --project … key=value`; [`urdf2vla view`](view.md) lets you answer while looking at the robot in 3D.

## 4. Generate the settings and import into Isaac Sim {#configure}

```bash
urdf2vla inspect_robot    --project projects/my_crx   # under a second
urdf2vla configure_robot  --project projects/my_crx   # arm, gripper, joints
urdf2vla configure_task   --project projects/my_crx   # table, object and bin layout
urdf2vla configure_camera --project projects/my_crx   # wrist, left and right cameras
urdf2vla import_robot     --project projects/my_crx   # into Isaac Sim (30–60 s; longer the first time)
```

Each command prints its result as JSON. Look at three keys:

| Key | Meaning |
|---|---|
| `status` | `ok` (done), `needs_input` (answer the questions) or `error` (stopped; run `urdf2vla diagnose`) |
| `next` | the step to run next |
| `warnings` | not a stop, but worth knowing (for example "mounting the Robotiq 2F-85 on 'fanuc_flange'") |

`import_robot` puts the arm in its starting pose and checks it. The CRX URDF's starting pose (all joints at 0) doesn't
point the hand down, so it suggests a pose that can grasp from above and asks:

```text
"status": "needs_input"
"key": "robot.default_pose"
"prompt": The hand doesn't point down in the current starting pose (not suited to top-down pick and place). IK found a
pose with the hand pointing straight down at the working position chosen by configure_task (21 cm above the table).
Use this suggested pose as the starting pose?
"suggestion": {"J1": 0.2144, "J2": 0.4347, "J3": 0.2724, "J4": -0.0, "J5": -1.4085, "J6": -0.2144}
"next": ["configure_robot"]
```

The `warnings` may say that an arm's initial pose is close to a singular pose. That is about the current pose (all joints
at 0, the arm pointing straight up); it goes away once you take the suggestion. Answer that you take the suggestion, then
rerun from the `next` step:

```bash
urdf2vla answer --project projects/my_crx robot.default_pose=suggested
urdf2vla configure_robot  --project projects/my_crx
urdf2vla configure_task   --project projects/my_crx
urdf2vla configure_camera --project projects/my_crx
urdf2vla import_robot     --project projects/my_crx   # now "status": "ok"
```

To look at the pose before answering, use **Show the suggested pose** in the Questions panel of
`urdf2vla view --project projects/my_crx`.

## 5. Check the simulation {#launch}

```bash
urdf2vla launch_sim --project projects/my_crx   # 40–130 s
```

`launch_sim` builds the scene and checks the cameras, the objects and grasping (`build/launch_report.yaml`). For the
CRX-5iA every check was `OK`: the cameras update and see the scene, the objects rest on the table, and the gripper can
pick up and hold each object (`grasp_hold`). Each camera's first, middle and last images go to `snapshots/`; look at
the scene there.

<figure markdown="span">
  ![CRX-5iA launch_sim images (left, right and wrist cameras)](../assets/scratch_crx5ia_snapshots.jpg){ width="900" }
  <figcaption>The CRX-5iA built from FANUC's description (<code>snapshots/</code>, left, right and wrist cameras). The grey
  stand under the base is only for looks: urdf2vla adds it because the CRX-5iA's description puts the base 0.75 m up.</figcaption>
</figure>

!!! note "Wrist camera orientation"
    Which way is up in the wrist image depends on the robot and how the gripper is mounted (on the CRX-5iA the robot's
    right side is up). If it is upside down, `flip: true` on the `wrist` camera turns it 180°. For teleoperation,
    watching the overall view is the least confusing.

## 6. After changing a setting, run `status` {#status}

After you change a setting, `urdf2vla status` shows which step to rerun from. For example, switch the object to a lime:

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

## 7. Record source demonstrations by teleoperation and multiply them with Mimic {#record}

```bash
urdf2vla configure_vla_interface --project projects/my_crx   # the model's inputs and outputs (state, action, cameras)
urdf2vla setup_teleoperation     --project projects/my_crx   # checks keyboard control (about 45 s)
urdf2vla record_source_demos     --project projects/my_crx --device keyboard --num-demos 3 --dataset demo
urdf2vla generate_mimic          --project projects/my_crx --num-demos 10 --dataset demo
```

`record_source_demos` records source demonstrations that you drive with the keyboard (keys in
[Record training demonstrations](recording.md); on a cloud GPU add `--livestream 1` and watch the stream).
`generate_mimic` adapts the source demonstrations to new object positions, runs them, and records the successful ones
in `datasets/demo.hdf5`. `--num-demos 10` is the target number of successes; it stops after 20 failures by default.

In the run here, Mimic turned 2 source demonstrations (`--device scripted` in place of the keyboard, 70 s) into 10
successes out of 10 attempts and recorded 10 demonstrations (502 s, 538 MB).

## 8. When a step stops, run `diagnose` {#diagnose}

When a step stops with `"status": "error"`, run `urdf2vla diagnose` before repeating the step. For example, running
`record_source_demos` with the default four objects:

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

More examples: [Reading diagnose](../troubleshooting.md#diagnose).

## 9. Working with an agent {#agent}

Codex or Claude Code runs the same steps ([Run with Codex or Claude Code](claude-code.md)). The agent asks you before
it applies any fix, `recommended_fix` included, and before recording demonstrations again. When it asks, look at the
facts and checks from `diagnose` before you answer.

## Models checked {#verified}

These steps (1–7, with 2 source demonstrations from `--device scripted` and Mimic with `--num-demos 10`) were run for
seven CRX models on an RTX 5080 machine (2026-12-15). Every model asked the same two questions (gripper, starting pose);
the only difference in the steps is the model name.

| Model | Base height (xacro) | Table center (in front of the robot) | Suggested starting pose J1–J6 [rad] | `launch_sim` | Mimic (successes / attempts) |
|---|---|---|---|---|---|
| CRX-3iA | 0 m | 0.35 m | 0.32, 0.20, 0.31, 0, −1.68, −0.32 | ok | 10 / 10 |
| CRX-5iA | 0.75 m | 0.61 m | 0.21, 0.43, 0.27, 0, −1.41, −0.21 | ok | 10 / 10 |
| CRX-10iA | 0.75 m | 0.74 m | 0.20, 0.45, 0.01, 0, −1.13, −0.20 | ok | 10 / 10 |
| CRX-10iA/L | 0.75 m | 0.83 m | 0.18, 0.58, −0.09, 0, −0.90, −0.18 | ok | 10 / 10 |
| CRX-10iA/LP | 0 m | 0.74 m | 0.20, 0.63, −0.34, 0, −0.61, −0.20 | ok | 10 / 10 |
| CRX-20iA/L | 0.75 m | 0.83 m | 0.18, 0.58, −0.09, 0, −0.90, −0.18 | ok | 10 / 10 |
| CRX-30iA | 0.75 m | 1.05 m | 0.18, 0.63, −0.25, 0, −0.69, −0.18 | ok | 10 / 10 |

`configure_task` places the table from the arm's length. The Mimic counts are one run under these conditions (2 scripted
source demonstrations, the cube), not the success rate of a trained model.
