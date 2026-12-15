# FANUC CRX: from the maker's description, from scratch

A case study of **your own robot**: FANUC's **CRX** collaborative arm, taken from `git clone` of the maker's published
description (a ROS package) into Isaac Sim, to demonstrations recorded there and multiplied with Isaac Lab Mimic.

The bundled [Franka](../tutorial.md) has a gripper in its URDF and urdf2vla settings in its example. It is also widely
used in VLA research, with Isaac Lab tasks and public data such as DROID. What the CRX has is the description its maker
publishes (xacro). It comes without a gripper, and the pick-and-place environment to record demonstrations in is yours
to build. Most robots are in the CRX's position.

The example is the **CRX-5iA**. The steps are the same for any robot: what changes from robot to robot is in
[Bring your own robot](your-robot.md), and the rules of the tool (JSON, questions, `status`, `diagnose`) are in
[How urdf2vla works](../concepts.md). The outputs shown are from running these steps on an RTX 5080 machine on
2026-12-15, and the times are from that run. Setup is assumed done (`urdf2vla doctor` reports `ok`; see [Brev](brev.md)
or [local Linux](../install.md)).

The project is `projects/my_crx`, with the robot description in its `robot/` folder ([the project folder](../concepts.md#layout)).

## 1. Get the robot description {#description}

```bash
cd ~/urdf2vla && source .venv/bin/activate
mkdir -p projects/my_crx/robot
git clone https://github.com/FANUC-CORPORATION/fanuc_description projects/my_crx/robot/fanuc_description
```

FANUC's repository holds the CRX (`fanuc_crx_description`) as well as the LR Mate, M-20 and others (about 630 MB, 6 s).
Each CRX model has `fanuc_crx_description/robot/<model>.urdf.xacro` (`crx3ia`, `crx5ia`, `crx10ia`, `crx10ia_l`,
`crx10ia_lp`, `crx20ia_l`, `crx30ia`).

How to find your own robot's description, and which xacro to expand: [Bring your own robot](your-robot.md#description).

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

If the URDF has a gripper, this question doesn't come up. How to answer (`project.yaml`, `urdf2vla answer`,
`urdf2vla view`) is in [Answering questions](../concepts.md#answer); the list of questions is in
[Bring your own robot](your-robot.md#run).

## 4. Generate the settings and import into Isaac Sim {#configure}

```bash
urdf2vla inspect_robot    --project projects/my_crx   # under a second
urdf2vla configure_robot  --project projects/my_crx   # arm, gripper, joints
urdf2vla configure_task   --project projects/my_crx   # table, object and bin layout
urdf2vla configure_camera --project projects/my_crx   # wrist, left and right cameras
urdf2vla import_robot     --project projects/my_crx   # into Isaac Sim (30–60 s; longer the first time)
```

Each command prints its result as JSON; look at `status`, `next` and `warnings` ([the JSON result](../concepts.md#json)).
`configure_robot` warns that it is mounting the Robotiq 2F-85 on `fanuc_flange`.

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

## 6. Record source demonstrations by teleoperation and multiply them with Mimic {#record}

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

## 7. After changing a setting, or when a step stops {#status}

After you change a setting, `urdf2vla status` shows which step to rerun from. When a step stops with
`"status": "error"`, run `urdf2vla diagnose` before repeating it. The `status` output after switching this project's
object to a lime, and the `diagnose` output after recording with four objects, are in
[How urdf2vla works](../concepts.md#status).

## Models checked {#verified}

These steps (1–6, with 2 source demonstrations from `--device scripted` and Mimic with `--num-demos 10`) were run for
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

## The CRX-3iA of the published model {#crx3ia}

The [published FANUC model](../models.md#crx3ia) was trained on the CRX-3iA. The bundled example builds the same setup.
Its script downloads a pinned version of
[FANUC-CORPORATION/fanuc_description](https://github.com/FANUC-CORPORATION/fanuc_description) (Apache-2.0) and expands
the CRX-3iA into a URDF. It needs `xacro`. Without ROS (for example on a cloud GPU), install it into urdf2vla's
environment; it gives the same URDF as ROS 2's xacro:

```bash
uv pip install xacro                  # or, with ROS 2: source /opt/ros/jazzy/setup.bash
bash examples/crx3ia/fetch_urdf.sh    # → examples/crx3ia/fanuc_description/crx3ia.urdf
urdf2vla init projects/crx3ia --from examples/crx3ia/project.yaml
```

```yaml title="projects/crx3ia/project.yaml"
name: crx3ia

robot:
  urdf: ../../examples/crx3ia/fanuc_description/crx3ia.urdf
  gripper: {simready: robotiq_2f_85, mount_link: fanuc_flange}   # attach a gripper

cameras:          # DROID layout: wrist + left + right
  - preset: wrist
  - preset: left
  - preset: right

overrides:        # change generated values without editing generated/
  robot: {}
  task: {}
  cameras: {}
```

Other CRX models expand with the same script — `bash examples/crx3ia/fetch_urdf.sh crx10ia_l` (also `crx5ia`,
`crx10ia`, `crx10ia_lp`, `crx20ia_l`, `crx30ia`). The example files (`examples/crx3ia/`) are tested with the CRX-3iA.

The steps are the same as above:

```bash
urdf2vla inspect_robot    --project projects/crx3ia
urdf2vla configure_robot  --project projects/crx3ia
urdf2vla configure_task   --project projects/crx3ia
urdf2vla configure_camera --project projects/crx3ia
urdf2vla import_robot     --project projects/crx3ia   # needs_input: robot.default_pose
urdf2vla answer --project projects/crx3ia robot.default_pose=suggested
urdf2vla configure_robot  --project projects/crx3ia
urdf2vla configure_task   --project projects/crx3ia
urdf2vla configure_camera --project projects/crx3ia
urdf2vla import_robot     --project projects/crx3ia
urdf2vla launch_sim       --project projects/crx3ia
```

With the CRX-3iA you'll see:

- **`configure_robot`** — *mounting the Robotiq 2F-85 on `fanuc_flange`*. The hand questions (which link is the hand,
  which way the fingers open) are not asked, because the gripper's geometry comes from the asset.
- **`configure_task`** — *moved the table 10 cm closer*. The CRX-3iA is small, and a gripper pointing straight down
  raises its wrist by the gripper's length, so urdf2vla checks with inverse kinematics that the hand can reach the
  whole work area pointing down, and brings the table in until it can.
- **`import_robot`** — `needs_input`: FANUC's zero pose doesn't point the hand at the table, so it proposes a starting
  pose found by inverse kinematics and asks `robot.default_pose`. The proposal is the pose the published model was
  trained from.
- **`launch_sim`** — all 21 checks pass, including `grasp_hold` with the apple, the lime, the pear and the cube.

<figure markdown="span">
  ![The CRX-3iA's wrist, left and right cameras at the start of an episode](../assets/crx3ia_cameras.png){ width="900" }
  <figcaption>The FANUC CRX-3iA with a Robotiq 2F-85 from NVIDIA's asset library, seen by its wrist, left and right
  cameras. The arm comes from FANUC's URDF; the gripper was attached by urdf2vla.</figcaption>
</figure>

The published model's data (50 demonstrations) was recorded by the scripted controller (`--device scripted`). To try
the flow, 10 are enough:

```bash
urdf2vla configure_vla_interface --project projects/crx3ia
urdf2vla setup_teleoperation     --project projects/crx3ia
urdf2vla collect_dataset         --project projects/crx3ia --device scripted --num-demos 10
```

On our machine the scripted controller recorded 10 demonstrations in 12 attempts, and all four replayed from the
converted dataset succeeded (`convert_dataset`, then `evaluate_vla --replay --episodes 4`). Training and evaluation
results are in [Published models and datasets](../models.md#crx3ia).

<figure markdown="span">
  ![A recorded CRX-3iA episode replayed](../assets/crx3ia_replay.gif){ width="900" }
  <figcaption>A scripted CRX-3iA demonstration, replayed from the converted dataset (<code>evaluate_vla
  --replay</code>).</figcaption>
</figure>

The same CRX-3iA with its gripper swapped for a UFactory xArm Gripper: [Attach or swap the gripper](your-robot.md#simready).
