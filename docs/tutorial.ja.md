# Franka のチュートリアルを CLI で進める

同梱の Franka Panda を使って、コマンドを 1 つずつ自分で実行します。URDF を取り込み、デモを 50 件記録し、GR00T N1.7 を
ファインチューニングしてシミュレーションで評価します。ロボットの設定はサンプルに含まれているため、手順 3 までで
シミュレーションが起動することを確認できます。コマンドの実行を任せたい場合は
[Codex または Claude Code で進める](guides/claude-code.md)を参照してください。

Franka は URDF にグリッパがあり、設定も例に入っているので、ツールの全工程を最初に通す事例に向いています。
自分のロボットを記述から入れる事例は [FANUC CRX](guides/from-scratch.md) です。

[NVIDIA Brev](guides/brev.md) または [手元の Linux](install.md) でセットアップを済ませ、2 つのコンテナを起動します。
学習やモデルの評価に進む前に [Hugging Face へのアクセス](install.md#huggingface)を設定します。所要時間は NVIDIA L40S での
実測値です。手順 1〜5 と 7 は 16 GB の RTX GPU でも実行できます。

コマンドはホスト側の端末（Brev なら SSH 接続先）で実行します。`urdf2vla` ディレクトリで、まず
`source .venv/bin/activate` を実行してください。

| 工程 | コマンド | 時間 |
|---|---|---|
| [1. プロジェクトを作る](#create) | `init` | すぐ |
| [2. 設定する](#configure) | `inspect_robot` 〜 `configure_camera` | 約 1 秒 |
| [3. Isaac Sim に取り込む](#import) | `import_robot`, `launch_sim` | 約 2.5 分（初回はもう少し） |
| [4. 記録する](#record) | `configure_vla_interface`, `setup_teleoperation`, `collect_dataset` | デモ 50 個で約 31 分 |
| [5. 変換する](#convert) | `convert_dataset` | 約 1 分 |
| [6. 学習する](#train) | `train_vla` | 2 時間 42 分（44 GB の GPU が必要） |
| [7. 評価する](#evaluate) | `evaluate_vla` | 20 エピソードで約 8 分 |

## 1. プロジェクトを作る {#create}

```bash
urdf2vla init projects/tutorial_franka --from examples/franka/project.yaml
```

プロジェクトは 1 つのフォルダです。編集するのはその中の `project.yaml` だけです。

## 2. ロボット・台・カメラを設定する {#configure}

```bash
urdf2vla inspect_robot    --project projects/tutorial_franka
urdf2vla configure_robot  --project projects/tutorial_franka
urdf2vla configure_task   --project projects/tutorial_franka
urdf2vla configure_camera --project projects/tutorial_franka
```

`inspect_robot` は URDF から腕・グリッパ・手先を見つけ、`configure_task` は届く範囲に台と箱を置いて物体（りんご、ライム、
洋梨、色付きの立方体）を選び、`configure_camera` は [DROID](https://droid-dataset.github.io/) のデータセットと同じように
手先カメラと 2 台の外部カメラを置きます。

各コマンドは結果を JSON で出します。`status` と `next` で、うまくいったかと次に何を実行するかが分かります。この時点の
配置は [`urdf2vla view`](guides/view.md) で見られます。

## 3. Isaac Sim に取り込む {#import}

```bash
urdf2vla import_robot --project projects/tutorial_franka
urdf2vla launch_sim   --project projects/tutorial_franka
```

`import_robot` は URDF を USD に変換し、ロボットの物理の検査を 10 個実行します（関節が目標に追従し可動範囲に収まる、
グリッパが開閉して限界で止まる）。`launch_sim` は Pick & Place の環境を作り、カメラ・物体と、各物体を掴んで保持できるかを
検査します。各カメラの画像は `snapshots/` に保存されます。

<figure markdown="span">
  ![手先・左・右のカメラの画像](assets/tutorial_cameras.png)
  <figcaption>手先カメラと左右のカメラ。各 256×256 で、VLA が見る画像そのものです。</figcaption>
</figure>

## 4. デモを記録する {#record}

```bash
urdf2vla configure_vla_interface --project projects/tutorial_franka
urdf2vla setup_teleoperation     --project projects/tutorial_franka
urdf2vla collect_dataset         --project projects/tutorial_franka --device scripted --num-demos 50
```

VLA は 3 枚の画像、7 つの関節角、グリッパを受け取り、関節の目標とグリッパの指令を出します。
`collect_dataset --device scripted` はスクリプトの制御で毎回ランダムな物体・位置の作業を行い、成功したエピソードだけを
残します: 63 回中 50 回、30 分。自分で操作するには [デモを記録する](guides/recording.md) を見てください。この実行の 50 個のデモは Hugging Face の
[`umegan/urdf2vla-franka-pickplace`](https://huggingface.co/datasets/umegan/urdf2vla-franka-pickplace) にあります。

## 5. 変換する {#convert}

```bash
urdf2vla convert_dataset --project projects/tutorial_franka
```

GR00T N1.7 が読む形式に変換し、GR00T 自身のローダで読み直して、動画が記録と一致すること、グリッパを開くタイミングを
モデルが学べること（`gripper_timing`）を検査します。

## 6. 学習する {#train}

```bash
urdf2vla train_vla --project projects/tutorial_franka --dataset demos
```

44 GB 以上の GPU なら、`nvidia/GR00T-N1.7-DROID` から GR00T N1.7 を 10,000 step fine-tune し（L40S で 2 時間 42 分、41.6 GB）、
学習したモデルがデモと同じところでグリッパを開くかを検査します（`release_check`: 10/10）。それより小さい GPU では、
他のマシンで学習するための一式を作ります（[GR00T のファインチューニングと評価](guides/training.md#another-machine)）。

## 7. 評価する {#evaluate}

```bash
urdf2vla evaluate_vla --project projects/tutorial_franka \
  --model training/franka_demos/checkpoints/checkpoint-10000 --episodes 20 --video
```

GR00T のコンテナでモデルを起動し、Isaac Sim でロボットを動かします。毎回ランダムな物体・位置です。結果は
**20 回中 19 回成功**でした（失敗の 1 回は、洋梨を掴んだが持ち上げられなかった）。`--video` を付けると、各エピソードを
モデルが見る画像のまま `build/eval_videos/` に保存します。

<video controls muted playsinline width="100%" src="../../assets/franka_model.mp4"></video>

`build/eval_report.yaml` には全エピソードと、失敗ごとの名前（`never_closed`、`missed_grasp`、`never_released`、
`released_off_target`）があります。このモデルは Hugging Face の
[`umegan/urdf2vla-franka-gr00t-n1.7`](https://huggingface.co/umegan/urdf2vla-franka-gr00t-n1.7) にあります。

!!! tip "学習したモデルがないとき"
    `evaluate_vla --replay --dataset demos --episodes 3` は、モデルの代わりに変換したデータセットを同じサーバと
    シミュレータで再生します。物体が箱に入れば、データの形式・行動・接続はすべて動いています。何時間も学習する前の
    簡単な確認です。

## 工程が失敗したとき {#if-a-step-fails}

どのコマンドも JSON の結果を出力します。`"status": "error"` はその工程で止まったこと、`needs_input` は質問があることを示します
（`urdf2vla answer` で答え、`next` にある工程を実行します）。次の 2 つのコマンドが手がかりになります。どちらも何も変更しません。

```bash
urdf2vla status --project projects/tutorial_franka     # 失敗した工程、実行する diagnose のコマンド、次の工程
urdf2vla diagnose --project projects/tutorial_franka   # 観察した事実、原因の候補、確かめ方
```

`status` は、`project.yaml` を書き換えた後に古くなった生成物も示します（`stale`、`inputs_changed_after`）。`diagnose` は
それまでのすべての工程の記録を読み、事実ごとの出典、原因の候補と各候補を支持する・否定する事実、分からないこと、
設定を変えずに確かめる方法を示します。`recommended_fix` は、記録が原因を 1 つだけ支持するときにだけ出ます。それ以外のときは、
設定を変える前に確かめ方を実行してください。詳しくは[診断の読み方](troubleshooting.md#diagnose)を見てください。

同じ流れを自分のロボットで進めるなら、[FANUC CRX の事例](guides/from-scratch.md)（グリッパも用意された環境もないロボットを、
メーカーの記述から作る）と[自分のロボットに当てはめる](guides/your-robot.md)を見てください。
