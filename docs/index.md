# What urdf2vla does

urdf2vla turns a robot URDF into a pick-and-place environment in NVIDIA Isaac Sim. Record demonstrations,
fine-tune a Vision-Language-Action (VLA) model with GR00T, and measure how often it completes the task in simulation.

## Who it's for

The Franka, widely used in VLA research, comes with Isaac Lab tasks and public data such as DROID, so you can try a VLA
on it right away. Most robots have none of that. FANUC's CRX collaborative arm, for example, has the robot description
its maker publishes (xacro), but no gripper, and the pick-and-place environment to record demonstrations in is yours to
build.

urdf2vla is for robot developers who want to start VLA development with **their own robot** like that — build a
simulation environment from the robot's description, record demonstrations, fine-tune a VLA and measure how well it
works — without first becoming experts in Isaac Sim, Omniverse or VLA training.

## How these docs are organized

| Part | Contents |
|---|---|
| **The tool** | [How urdf2vla works](concepts.md) (steps, the JSON result, questions, `status`, `diagnose`), setup ([NVIDIA Brev](guides/brev.md), [local Linux](install.md)), [checking in the browser](guides/view.md), [troubleshooting](troubleshooting.md), [reference](reference.md) |
| **Case studies** | [Franka](tutorial.md) (the bundled robot, from recording to training and evaluation), [FANUC CRX](guides/from-scratch.md) (your own robot, from the maker's description to demonstrations and Mimic; seven models), [published models and datasets](models.md) |
| **Apply it to your robot** | [Bring your own robot](guides/your-robot.md) (description, gripper, questions, objects, cameras, two arms), [recording and Mimic](guides/recording.md), [training and evaluation](guides/training.md), [working with an agent](guides/claude-code.md) |

If you're new: set up, run every step once with the Franka case study, read the FANUC CRX case study, then apply it to
your own robot.

## Ways to work

Besides running the commands yourself, you can hand them to an agent or call them from a script.

| How you want to work | Start here |
|---|---|
| **Run commands yourself** | Follow the [Franka CLI tutorial](tutorial.md) with the bundled robot. Run each step in your terminal, from importing the URDF to evaluating the trained model. |
| **Ask an AI agent to run the steps** | Open the repo in [Codex or Claude Code](guides/claude-code.md) and describe your goal. The agent uses the repo's skill to run the CLI and asks you for robot-specific decisions as needed. |
| **Automate with shell scripts** | Call the same CLI from a script and use exit codes and JSON results to decide when to continue, pause for input, or stop. See [shell script automation](reference.md#automation). |

## What you can do with it

- **Build a pick-and-place environment in Isaac Sim from a URDF.** urdf2vla uses the arm's reach to place the table,
  objects, bin and cameras. You can attach or swap a gripper from NVIDIA's asset library. [Bring your own robot](guides/your-robot.md).
- **Check the robot and cameras.** Inspect the gripper, initial pose and camera placement, and answer configuration
  questions. [Inspect the setup in the browser](guides/view.md).
- **Record demonstrations.** Use a scripted robot controller or keyboard teleoperation, and optionally expand the
  dataset with Isaac Lab Mimic. [Record training demonstrations](guides/recording.md).
- **Fine-tune NVIDIA Isaac GR00T N1.7 and evaluate it in simulation.** See the success rate, failure reasons and
  episode videos. [Fine-tune and evaluate GR00T](guides/training.md).

```mermaid
flowchart LR
  U[Robot URDF] --> S[Isaac Sim environment<br/>+ physics checks] --> R[Demonstrations] --> T[GR00T N1.7<br/>fine-tuning] --> E[Evaluation<br/>in simulation]
```

## Results

| Robot | Model | Training data | Success in simulation |
|---|---|---|---|
| FANUC CRX-3iA + Robotiq 2F-85 | [`umegan/urdf2vla-crx3ia-gr00t-n1.7`](https://huggingface.co/umegan/urdf2vla-crx3ia-gr00t-n1.7) | [dataset](https://huggingface.co/datasets/umegan/urdf2vla-crx3ia-pickplace) | **20/20** |
| Franka Panda | [`umegan/urdf2vla-franka-gr00t-n1.7`](https://huggingface.co/umegan/urdf2vla-franka-gr00t-n1.7) | [dataset](https://huggingface.co/datasets/umegan/urdf2vla-franka-pickplace) | **19/20** |

Each was trained from 50 scripted demonstrations in about 2 h 40 min on one NVIDIA L40S. Videos and details:
[Published models and datasets](models.md).

<video autoplay loop muted playsinline width="100%" src="assets/crx3ia_model.mp4"></video>
<p class="caption"><em>A GR00T N1.7 model trained with urdf2vla, running a FANUC CRX-3iA in Isaac Sim (20/20 in evaluation).
Each frame is what the model sees: the wrist camera and the left and right cameras.
<a href="models/">Published models and datasets</a> · <a href="https://huggingface.co/umegan/urdf2vla-crx3ia-gr00t-n1.7">Hugging Face</a></em></p>

## Where it's going

- **Real robots:** run the trained model on the robot's computer (Jetson Thor, an RTX GPU) and close the gap between
  simulation and the real cameras, lighting and objects.
- **More scenes and tasks:** scenes and objects from NVIDIA's SimReady assets, several objects at once, tasks beyond
  pick and place.
- **Two arms working together**, more grippers, and robots described only in USD.
- **More and better data:** demonstrations recorded by people, multiplied with Mimic.

## Current scope

One or two arms with a two-finger gripper, one task (an object into a container), simulation only. Training needs a
GPU with **44 GB or more**; everything else runs on a 16 GB RTX GPU.
