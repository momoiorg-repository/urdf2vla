# Troubleshoot setup and pipeline errors

When a step fails, its JSON result has `"status": "error"` and `errors` names the failed check. Three commands help:

```bash
urdf2vla doctor                                  # checks the machine: GPU driver, Docker, images, containers, disk
urdf2vla diagnose --project projects/myrobot     # candidate causes with their evidence and how to check them (failure record, earlier warnings, settings)
urdf2vla status   --project projects/myrobot     # which steps have run and what to run next
```

If the problem looks like the environment rather than your robot — a container won't start, the GPU isn't found —
start with `urdf2vla doctor`.

Each step also writes a report with the measured values behind every check: `build/import_report.yaml`,
`build/launch_report.yaml`, `build/teleop_report.yaml`, `build/collect_report.yaml`, `build/convert_report.yaml`,
`build/eval_report.yaml`. Full logs are in `logs/`.

!!! tip "Changing settings"
    Never edit files in `generated/` — they are rewritten on the next run. Put changes under `overrides:` in
    `project.yaml` (same structure as the generated file) and re-run the step that generates that file, then the steps
    after it. `urdf2vla status` helps: generated files that miss an `overrides` value are listed under `stale` (every
    step's `warnings` mention them too), and steps that ran before `project.yaml` or `answers.yaml` last changed are
    listed under `inputs_changed_after`. Which of those steps must run again depends on the value you changed: redo from
    the step that uses it (for an answer, the step named in `next` of the step that asked).

## Reading the diagnosis (`diagnose`) {#diagnose}

`urdf2vla diagnose` looks beyond the failed step's own record. It gathers the earlier steps' warnings, your settings in
`project.yaml` and `answers.yaml`, the generated files and the reports, and lists each candidate cause with the facts
for and against it. It never changes anything. `data.diagnosis` has these fields:

| Field | Meaning |
|---|---|
| `status` | `identified` (the facts support exactly one cause) / `needs_check` (something must be checked first) / `unknown` (no candidate can be drawn from the record) |
| `stage` | The failed step and checks. |
| `observed` | The facts, each with an ID and its source (file and key). `computed` facts are calculated from the record, such as object weight against finger force, or whether the hand can reach a point. |
| `candidates` | Candidate causes, with `support`: supported / unknown / not_supported. Only supported candidates carry a fix (`fix`). |
| `unknown` | What the record cannot tell. |
| `checks` | How to check each candidate. |
| `recommended_fix` | The fix, when distinguishing facts support exactly one candidate; otherwise `null` (change nothing and check first, using `checks`). `requires_user_confirmation` is always `true` for a fix that records data again (`rerun_from` is `collect_dataset` or `generate_mimic`). |
| `artifacts` | The steps to redo after the fix, the files they regenerate, and what to do with data already recorded. |
| `next_safe_action` | The next safe action. |

If a setting you changed has not reached the generated files (`generated_config_stale`), `status` is `needs_check` and
`recommended_fix` is only to regenerate from the step it names, changing no setting; diagnose again after that.
When `recommended_fix` is `null`, don't try any candidate's fix: check first with `checks`. Once you have fixed what the
check found, run `diagnose` again and the candidates' support changes accordingly.

`identified` means the records support one of the causes `diagnose` knows about, not that the cause is certain. On a
fault it has not seen, that cause can be wrong.
Before you apply `recommended_fix`, check the facts it cites; for a fix that re-records data, first check whether the
recorded data can be repaired.

## By symptom

### The arm faces away from the table, or objects fall to the floor {#base}

Signs:

- `launch_sim` snapshots show the arm beside or behind the robot instead of over the table, and the wrist camera sees
  the floor. Every check can still pass: the grasp check holds the object in the air wherever the arm is, so look at
  the snapshots.
- If the base isn't fixed as well, the robot itself turns during `launch_sim`, and `grasp_hold` fails with the object
  far from the TCP (about 1 m when it falls past the table to the floor).

This happens when the URDF starts with more than one empty link — no mass, no shape — before the first real link, and
the links between them are rotated. Universal Robots' official URDF is like this
(`world` → `base_link` → `base_link_inertia`, turned 180°). Isaac Sim makes no rigid body from an empty link. If such a
link stays the robot's base, the base isn't fixed and the turn is lost. urdf2vla now skips the whole empty chain and
puts the turn into `base_pose`.

1. Update urdf2vla (`git pull`). In `generated/robot_metadata.yaml`, `articulation_root` should be the first link with
   mass (`base_link_inertia` for UR).
2. In an existing project, remove any workarounds you added to `project.yaml` (`robot.base_pose`, `robot.front_axis`,
   `robot.gripper.mount_link`) and `robot.default_pose` from `answers.yaml`.
3. Redo from `inspect_robot`, with `import_robot --force`.

### The starting pose hits the table {#start-pose}

When `import_robot` proposes a starting pose, answer `suggested`: it keeps the arm from the elbow on at least 8 cm above
the table. `keep` keeps the pose you have; if you never set one, that's the middle of each joint's range. For a UR,
that's the arm stretched out at the height of the table top. To choose the pose yourself, set it with the sliders in
`urdf2vla view` and save it ([Saving the starting pose](guides/view.md#default-pose)), then redo from `configure_robot`.

### The gripper closes but the object slips out or falls

| Failed check | Step | What it means | What to do |
|---|---|---|---|
| `joint_limits_hold` | `import_robot` | A finger joint was pushed past its limits — the simulator isn't enforcing them. Common with simplified URDF grippers. | Replace the gripper with a SimReady asset: `robot.gripper.simready` ([guide](guides/your-robot.md#simready)), then redo from `configure_robot`. |
| `grasp_hold` | `launch_sim` | With the object between the fingers, it drifted away after being released. | Run `urdf2vla diagnose`. It lists the possible causes with the facts for and against each: open/close direction reversed, finger effort limit lowered, no collision shape on the finger links, object too heavy for the finger force, solver iterations below the default (32; SimReady grippers 64). Apply `recommended_fix` if there is one; otherwise check first with `checks`. If the object fell off the table (`object_offset_from_tcp_m` near 1 m), it was never between the fingers: see [The arm faces away from the table](#base), and check in the wrist camera's snapshots that the gripper points out of the arm. |
| `grasp_opening` | `launch_sim` | Prismatic fingers did not stop at the object's width: they sank into it, or never opened that wide. | Run `urdf2vla diagnose` (same causes as `grasp_hold`). Raise `overrides.robot.asset.solver_position_iterations` only when the diagnosis supports it. |
| `object_on_table:<object>` | `launch_sim` | The object doesn't come to rest on the table at the height its size implies. | Usually an asset problem (its rigid body or collision shape doesn't match its look). Remove it from `task.objects` and report it with `build/launch_report.yaml` (`object_frames`). |
| `asset_size:<object>` | `launch_sim` | The spawned object's size differs from the catalog by more than 15 % — a wrong scale or unit in the asset. | Remove it from `task.objects` and report it. |

With several objects, the grasp checks are reported per object (`grasp_hold:<gripper>:<object>`). An object that fails
them can be left out of `task.objects` while you keep the others. Objects wider than the gripper opens are already left
out by `configure_task`, with a warning. If every object is left out, `configure_task` fails. The opening is computed
from the finger joint limits in the URDF, so compare it with the gripper's specified opening, as `diagnose` describes:
the record alone cannot tell a URDF that differs from the real gripper from objects that are too large.

### The robot doesn't hold its pose, shakes or explodes

| Failed check | What it means | What to do |
|---|---|---|
| `no_nan` | The simulation diverged. | Lower the joint gains (see below), check for links without mass or inertia in the URDF, and turn self-collision off if you enabled it (`overrides.robot.asset.self_collision`). |
| `default_pose_tracking` | A joint can't reach the starting pose. | Check the joint's effort limit (`robot.effort_limits` if the URDF values are placeholders) and the starting pose; raise the stiffness (see below). |
| `within_limits` | The starting pose is outside a joint's limits. | Fix `robot.default_pose`. |
| `gripper_motion` | The gripper doesn't reach its open or closed position. | Check the open direction (`grippers.0.open_position`) and the finger joints' effort and velocity limits. |

**Changing joint gains:** `actuators` is a list, and a list in `overrides` replaces the generated one entirely. Copy the
whole `actuators:` list from `generated/robot_config.yaml` to `overrides.robot.actuators` in `project.yaml`, change
`stiffness` / `damping`, and redo from `configure_robot`.

### The hand moves the wrong way

| Failed check | Step | What to do |
|---|---|---|
| `ik_direction:<arm>:+x` / `+z` / `-y` | `setup_teleoperation` | Commanding the hand to move along an axis moved it elsewhere, or not far enough. `urdf2vla diagnose` classifies each axis: if the hand moved the full distance backwards or sideways, check the direction settings (`robot.front_axis`, `arms.0.ee_link`); if it could not move far in any direction, the starting pose puts the hand at the edge of its reach (it computes whether the commanded point is reachable from the hand's starting position). |
| `action_label` | `setup_teleoperation` | The joint targets the controller produces don't match the robot. Usually follows from one of the problems above. |

### A camera shows nothing, or the wrong thing

| Failed check | What it means | What to do |
|---|---|---|
| `camera_not_black` | The image is (almost) black — usually a camera inside the robot's geometry. | Move it: `cameras:` in `project.yaml`, or for the wrist camera an `offset` (`- {preset: wrist, offset: 0.12}`). Redo from `configure_camera`. If the wrist camera shows the inside of the robot, the gripper may point into the arm: urdf2vla misread which way the arm's flange faces (`approach_axis` under `arms` in `generated/robot_config.yaml`). Choosing another `mount_link` doesn't change the direction; report it with the URDF. |
| `camera_alive`, `camera_frames_updated` | The image didn't change between two steps. A frozen camera ruins training data. | Run `urdf2vla diagnose`. If it supports rendering as the cause (the cameras produced images in `launch_sim` and `render_fix` is off), set `overrides.task.render_fix: true` and redo from `configure_task` (each control step then renders once more). If only some cameras freeze, suspect how they are mounted. |
| `camera_mount` | The wrist camera isn't where it was configured. | Report it as a bug, with `build/launch_report.yaml`. |
| `first_frame_fresh` | An episode's first image still shows the previous episode. | Don't use that dataset; record again under a new `--dataset` name. |

Look at the pictures: `snapshots/<camera>_start.png` and `_end.png` from `launch_sim`, or open
[`urdf2vla view`](guides/view.md), which draws every camera's field of view.

### Recording fails or succeeds rarely

`build/collect_report.yaml` lists every attempt (`object_lift_m`: did the object come up? `object_to_target_m`: how far
from the target did it end?) and `snapshots/collect_fail_*.png` shows the last frame of failed attempts.

- **The object is never lifted** — a grasping problem: see the gripper section above, or adjust the grasp height
  (`overrides.teleop.grasp_height_offset`).
- **It's lifted but not placed** — the target is hard to reach.
- **No success at all** — `urdf2vla diagnose` shows where the attempts stopped and whether the hand, pointing down, can reach
  the object area and the target (host IK).
- **`label_replay` fails** — replaying the recorded actions doesn't reproduce the motion, so the labels don't describe
  what the robot did. Check `ik_direction` and the gripper checks first.

### Conversion or training fails

`convert_dataset` checks the HDF5 before writing anything and stops, writing nothing, if it finds a problem (it only reads
the HDF5). The problems are listed in the result's `data.dataset_problems`.

| Failed check | What to do |
|---|---|
| `non_finite` | NaN or Inf in the states or actions (corrupted or edited data, or the simulation diverged while recording). Don't use that dataset; record again under another `--dataset` name. |
| `image_format` | Images with the wrong shape or type (not H×W×3 uint8). Record again. |
| `empty` | A demo with no frames. Record again. |
| `missing_key`, `frame_count`, dimension mismatch | The HDF5 content doesn't match the current settings (`vla_interface`, cameras). Restore the settings you recorded with, or record again. |
| Format version (`urdf2vla_format`) | A format this version cannot read (recorded with an older or newer urdf2vla). Convert with the version that recorded it, or record again. |
| Format attribute missing | `/data` has no `urdf2vla_format`: the file was recorded by an old urdf2vla, or its attributes were lost after recording (an edit, a bad copy). The file alone can't tell which, so nothing is converted and `diagnose` gives checks, not a fix. Before recording again, check which version recorded the file and whether the demos (`obs`, `actions`) are still there. |
| Append refused (`collect_dataset`, `append_mismatch`) | The HDF5 with the same `--dataset` name holds demos recorded with other settings (task, cameras, VLA inputs/outputs, control rate). It stops before the simulator starts and leaves the file unchanged. Record under another name. |
| `gr00t_loader` | GR00T couldn't load the converted dataset. Re-run `convert_dataset --force`; if it persists, report it with `build/convert_report.yaml`. |
| `video_matches:<camera>` | The encoded video differs from the recorded images. Re-run `convert_dataset --force`. |
| `finetune_args_valid` | GR00T rejected the training arguments. Check the values you passed to `train_vla`. |
| `gripper_timing` | A gripper change falls where no training sample can execute it, so the model won't learn it. Re-run `convert_dataset --force` (it adds the frames that fix this). |
| `release_check` | The trained model doesn't open the gripper where the demonstrations do; in evaluation it will carry the object and never let go. Convert again with `--force`, check `gripper_timing`, and train again. |
| `401 … Cannot access gated repo` | Training and evaluation need `nvidia/Cosmos-Reason2-2B`: accept its license and log in ([Hugging Face setup](install.md#huggingface)). |
| "This GPU can't train GR00T N1.7" warning | Not an error: train on a machine with 44 GB or more — see [Fine-tune and evaluate GR00T](guides/training.md#another-machine). |

### The trained model fails in evaluation

`evaluate_vla` names each failed episode in `build/eval_report.yaml` (`failure`) and reports the most common one in
`warnings`. Watch that episode's video with `--video`.

| `failure` | What happened | What to do |
|---|---|---|
| `never_closed` | The gripper never closed. | The model doesn't reach the object: more demonstrations, or check that the cameras show it. |
| `missed_grasp` | It closed but the object wasn't lifted. | Grasping is off: more demonstrations, or less variety in object positions. |
| `never_released` | It lifted the object and never opened. | See `gripper_timing` and `release_check` above. |
| `released_off_target` | It let go, but not in the container. | The model hasn't learned where to go: more demonstrations or training steps. |

### Evaluation stops: the starting pose doesn't match the model {#start-pose}

`evaluate_vla --model` compares the robot's starting pose (`robot.default_pose`) with the joint ranges in the model's
training data (`statistics.json` in the checkpoint). Every training episode starts from the starting pose, so a joint
outside those ranges means you start somewhere the model has never seen, and it will almost always fail. The FANUC
CRX-3iA model scored 3/20 with its wrist turned by 90° (J6 = 1.25 instead of −0.3208); the wrist camera's image was
rotated too.

- **A published model:** create the project with `urdf2vla init <dir> --from-model <model>` ([Use a model](models.md#use-a-model)),
  which writes the training pose.
- **Your own model:** set `robot.default_pose` to the pose you recorded the demonstrations from (`answers.yaml` or
  `project.yaml`) and redo from `configure_robot`.
- **On purpose** (testing the model from another pose): add `--ignore-start-pose`; the mismatch becomes a warning.

The check catches a joint outside the training range. A pose inside the ranges can still differ from the training pose.

## Environment problems

Run `urdf2vla doctor` first: it checks all of these and prints the fix for each.

| Message or symptom | Cause | What to do |
|---|---|---|
| `nvidia-smi` fails, or `nvidia-container-cli: … driver not loaded` | The GPU driver isn't loaded. Often the kernel was updated automatically and the driver modules for the new kernel weren't. | `urdf2vla doctor` prints the `apt install` command that updates the driver and its kernel modules together (then reboot), or the older kernel you can boot instead. |
| `permission denied` on the Docker socket | Your user isn't in the `docker` group. | `sudo usermod -aG docker $USER`, then log in again. |
| "コンテナ … が起動していません" / `No such container` | The container isn't running. | `bash docker/run.sh` (and `bash docker/run.sh gr00t` for conversion, training and evaluation). |
| "…秒以内に終わりませんでした" (timed out) | The first start of Isaac Sim compiles shaders and can take several minutes. | Run the step again with a larger `--timeout`. |
| `GLXBadFBConfig` | OpenGL setup doesn't match the GPU (common on laptops with two GPUs). | Add `__NV_PRIME_RENDER_OFFLOAD: "1"` and `__GLX_VENDOR_LIBRARY_NAME: nvidia` under `env:` in `runtime.yaml`. |
| Mesh files can't be opened | The URDF references meshes the container can't see. | Check `urdf2vla show --project … robot_metadata` (meshes) and add the folder to `robot.package_paths`. |
| `CUDA out of memory` | Another process uses the GPU. | Check `nvidia-smi`; stop other training jobs or containers. Training and evaluation don't fit on one 46 GB GPU together. |
| `The NVIDIA driver on your system is too old (found version 12070)` | Driver older than 580; the images need CUDA 13. | Upgrade the driver to 580 or newer ([Brev guide](guides/brev.md#driver)). |
| `unresolvable CDI devices nvidia.com/gpu=all` | Docker's GPU description (CDI) is missing or from an older driver. | `sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml` ([details](guides/brev.md#cdi)). |
| Training stops while saving a checkpoint | The disk is full: a checkpoint is 24 GB. | Free space or lower `train_vla --save-total-limit`; `train_vla` resumes from the last checkpoint. |
| `urdf2vla view` says a package is missing | The viewer's extra packages aren't installed. | `uv pip install -e '.[view]'` |

## Asking for help

[Open an issue](https://github.com/momoiorg-repository/urdf2vla/issues) with the command you ran, its JSON output, the report file of that step (`build/*_report.yaml`) and the
end of the log in `logs/`. `urdf2vla diagnose` prints the relevant part of the log.
