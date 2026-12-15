# FANUC CRX: メーカーの記述からゼロで作る

**自分のロボット**の事例として、FANUC の協働ロボット **CRX** を、メーカーが公開している記述（ROS のパッケージ）の
`git clone` から Isaac Sim に入れ、デモを記録して Isaac Lab Mimic で増やすところまでを通します。

同梱の [Franka](../tutorial.md) は、URDF にグリッパがあり、urdf2vla の設定も例に入っています。VLA の研究でもよく使われ、
Isaac Lab のタスクや DROID などの公開のデータもあります。CRX にあるのは、メーカーが公開している記述（xacro）です。
グリッパは付いておらず、デモを記録する Pick & Place の環境は自分で作ることになります。多くのロボットは、この CRX の
立場にあります。

例は **CRX-5iA** です。手順はどのロボットでも同じで、ロボットによって変わる所は
[自分のロボットに当てはめる](your-robot.md)に、ツールの決まり（JSON・質問・`status`・`diagnose`）は
[urdf2vla のしくみ](../concepts.md)にまとめました。例の出力は、2026-12-15 にこの手順を RTX 5080 のマシンで実行したときの
ものです。時間もそのときの値です。セットアップ（`urdf2vla doctor` が `ok`）は済んでいるものとします
（[Brev](brev.md)・[ローカルの Linux](../install.md)）。

プロジェクトは `projects/my_crx`、ロボットの記述はその中の `robot/` に置きます（[フォルダの置き方](../concepts.md#layout)）。

## 1. ロボットの記述を取得する {#description}

```bash
cd ~/urdf2vla && source .venv/bin/activate
mkdir -p projects/my_crx/robot
git clone https://github.com/FANUC-CORPORATION/fanuc_description projects/my_crx/robot/fanuc_description
```

FANUC のリポジトリには、CRX（`fanuc_crx_description`）のほか、LR Mate や M-20 などの記述も入っています（約 630 MB、6 秒）。
CRX の機種ごとのファイルは `fanuc_crx_description/robot/<機種>.urdf.xacro` です（`crx3ia`・`crx5ia`・`crx10ia`・`crx10ia_l`・
`crx10ia_lp`・`crx20ia_l`・`crx30ia`）。

自分のロボットの記述の見つけ方と、どの xacro を展開するかは[自分のロボットに当てはめる](your-robot.md#description)にあります。

## 2. xacro を URDF に展開する {#xacro}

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

ロボットの xacro は、`$(find fanuc_crx_description)` のように ROS にパッケージの場所を問い合わせてほかのファイルを読みます。
ROS のないマシン（クラウドの GPU など）でふつうの `xacro` を実行すると、そこで止まります
（`No module named 'ament_index_python'`）。`urdf2vla xacro` は、記述のリポジトリの中の `package.xml` からパッケージを探して
答えます（`data.packages` が見つけた場所）。ROS 2 を読み込んでいれば、ふつうの `xacro` でも同じ URDF になります。

FANUC の xacro の多く（CRX-5iA など）は、ロボットの土台を床から 0.75 m 持ち上げます（`world` の下の `base_joint`。CRX-3iA と
CRX-10iA/LP は 0 m）。urdf2vla はその高さを使い、土台が持ち上がっていればシミュレーションでは土台の下に灰色の台座を置きます。
台の高さも土台に合わせます。

## 3. プロジェクトを作り、最初の質問に答える {#init}

```bash
urdf2vla init projects/my_crx --urdf projects/my_crx/robot/crx5ia.urdf
urdf2vla inspect_robot --project projects/my_crx
```

`init` は `projects/my_crx/project.yaml` を作ります（`robot.urdf: robot/crx5ia.urdf`）。`inspect_robot` は URDF を読み、
分からないことがあれば `"status": "needs_input"` と `questions` で聞きます。CRX の URDF にはグリッパがないので、こう聞かれます。

```text
"status": "needs_input"
"key": "robot.gripper_joints"
"prompt": "グリッパ（指）の関節が見つかりませんでした。各 arm の最後の関節（J6）は半回転より広く回るので、指ではなく
手首の回転です。この URDF にはグリッパがないと考えられます。腕だけの URDF でグリッパがないなら、質問に答える代わりに
project.yaml の robot に `gripper: {simready: robotiq_2f_85}` を書くと、NVIDIA のアセットのグリッパを腕の先に取り付けます
（取付先は腕の先のフレーム J6_link, flange, fanuc_flange, ee_link から自動で選び、mount_link で変えられます）。…"
```

質問の案内のとおり、`project.yaml` の `robot:` に 1 行足します。この回は Mimic を使うので、物体と置き場所も決めておきます
（Mimic は「物体 1 つと容器」のタスクで使います）。

```yaml title="projects/my_crx/project.yaml（変えた所）"
robot:
  urdf: robot/crx5ia.urdf
  gripper: {simready: robotiq_2f_85}   # 腕の先に Robotiq 2F-85 を付ける

overrides:
  task: {episode_length_s: 60}         # キーボードの操作は時間がかかるので、1 回を 60 秒に

task:
  objects: [color_cube]                # 物体 1 つ
  container: klt_bin                   # 置き場所は箱
```

URDF にグリッパがあれば、この質問は出ません。質問への答え方（`project.yaml`・`urdf2vla answer`・`urdf2vla view`）は
[質問に答える](../concepts.md#answer)、出る質問の一覧は[自分のロボットに当てはめる](your-robot.md#run)にあります。

## 4. 設定を作り、Isaac Sim に取り込む {#configure}

```bash
urdf2vla inspect_robot    --project projects/my_crx   # 1 秒かからない
urdf2vla configure_robot  --project projects/my_crx   # 腕・グリッパ・関節
urdf2vla configure_task   --project projects/my_crx   # 台・物体・箱の配置
urdf2vla configure_camera --project projects/my_crx   # 手先と左右のカメラ
urdf2vla import_robot     --project projects/my_crx   # Isaac Sim に取り込む（30〜60 秒。初回はもっとかかる）
```

各コマンドは結果を JSON で出します。見るのは `status`・`next`・`warnings` です（[結果の JSON](../concepts.md#json)）。
`configure_robot` の `warnings` には「Robotiq 2F-85 を 'fanuc_flange' に…取り付けます」と出ます。

`import_robot` は、腕を初期姿勢に置いて検査します。CRX の URDF の初期姿勢（関節がすべて 0）は手先が下を向かないので、
上から掴める姿勢を提案して聞きます。

```text
"status": "needs_input"
"key": "robot.default_pose"
"prompt": "現在の初期姿勢では手先が下を向いていません（上から掴む Pick & Place に不向き）。作業の構えの位置（台の上 21 cm、
configure_task が決めたもの）で手先が真下を向く姿勢を IK で求めました。この推奨姿勢を初期姿勢にしますか？"
"suggestion": {"J1": 0.2144, "J2": 0.4347, "J3": 0.2724, "J4": -0.0, "J5": -1.4085, "J6": -0.2144}
"next": ["configure_robot"]
```

`warnings` に「初期姿勢が特異姿勢に近い arm があります」と出ることがあります。これはいまの姿勢（関節がすべて 0、腕がまっすぐ
上に伸びた姿勢）のことで、提案を使えば消えます。提案を使うと答え、`next` の工程からやり直します。

```bash
urdf2vla answer --project projects/my_crx robot.default_pose=suggested
urdf2vla configure_robot  --project projects/my_crx
urdf2vla configure_task   --project projects/my_crx
urdf2vla configure_camera --project projects/my_crx
urdf2vla import_robot     --project projects/my_crx   # 今度は "status": "ok"
```

姿勢を確かめてから答えたいときは、`urdf2vla view --project projects/my_crx` の「質問」の欄の **提案の姿勢を見る** を使います。

## 5. シミュレーションを検査する {#launch}

```bash
urdf2vla launch_sim --project projects/my_crx   # 40〜130 秒
```

`launch_sim` は場面を作り、カメラ・物体・把持を検査します（`build/launch_report.yaml`）。CRX-5iA では、カメラが動いて
写っているか、物体が台の上にあるか、物体を掴んで持ち上げられるか（`grasp_hold`）がすべて `OK` でした。
各カメラの最初・途中・最後の画像が `snapshots/` に入ります。ここで場面を目で確かめます。

<figure markdown="span">
  ![CRX-5iA の launch_sim の画像（左・右・手先のカメラ）](../assets/scratch_crx5ia_snapshots.jpg){ width="900" }
  <figcaption>FANUC の記述から作った CRX-5iA（<code>snapshots/</code> の左・右・手先のカメラ）。土台の下の灰色の台座は、
  CRX-5iA の記述では土台が 0.75 m の高さにあるので、urdf2vla が置いた見た目だけのものです。</figcaption>
</figure>

!!! note "手先のカメラの向き"
    手先のカメラの画像で、どちらが上になるかはロボットとグリッパの取り付けで変わります（CRX-5iA ではロボットの右手側が上）。
    上下が逆なら `cameras` の `wrist` に `flip: true` を書くと 180° 回ります。テレオペでは、全体の画面を見て操作すると迷いません。

## 6. テレオペで元のデモを記録し、Mimic で増やす {#record}

```bash
urdf2vla configure_vla_interface --project projects/my_crx   # モデルの入出力（状態・行動・カメラ）
urdf2vla setup_teleoperation     --project projects/my_crx   # キー操作の検査（約 45 秒）
urdf2vla record_source_demos     --project projects/my_crx --device keyboard --num-demos 3 --dataset demo
urdf2vla generate_mimic          --project projects/my_crx --num-demos 10 --dataset demo
```

`record_source_demos` は、キーボードで操作する元のデモを記録します（キーは[デモを記録する](recording.md)、クラウドの
GPU から操作するときは `--livestream 1` を足して配信を見ながら）。`generate_mimic` は、元のデモを物体の新しい位置に合わせて
変換して実行し、成功したものを `datasets/demo.hdf5` に記録します。`--num-demos 10` は成功の数の目標で、失敗が
既定で 20 回になると止まります。

手元では、元のデモ 2 つ（キーボードの代わりに `--device scripted`、70 秒）から、Mimic が 10 回中 10 回成功し、10 個の
デモを記録しました（502 秒、538 MB）。

## 7. 設定を変えたとき・止まったとき {#status}

設定を変えたら `urdf2vla status` が、どの工程からやり直すかを示します。工程が `"status": "error"` で止まったら、
繰り返す前に `urdf2vla diagnose` を実行します。このプロジェクトで物体をライムに変えたときの `status` と、物体を 4 つの
まま記録したときの `diagnose` の出力を、[urdf2vla のしくみ](../concepts.md#status)に載せました。

## 確かめた機種 {#verified}

この手順（1〜6。元のデモは `--device scripted` の 2 つ、Mimic は `--num-demos 10`）を、RTX 5080 のマシンで CRX の 7 機種に
通しました（2026-12-15）。どの機種も、質問は同じ 2 つ（グリッパ、初期姿勢）で、手順の違いは機種の名前だけです。

| 機種 | 土台の高さ（xacro） | 台の中心（ロボットの前） | 提案の初期姿勢 J1〜J6 [rad] | `launch_sim` | Mimic（成功 / 試行） |
|---|---|---|---|---|---|
| CRX-3iA | 0 m | 0.35 m | 0.32, 0.20, 0.31, 0, −1.68, −0.32 | ok | 10 / 10 |
| CRX-5iA | 0.75 m | 0.61 m | 0.21, 0.43, 0.27, 0, −1.41, −0.21 | ok | 10 / 10 |
| CRX-10iA | 0.75 m | 0.74 m | 0.20, 0.45, 0.01, 0, −1.13, −0.20 | ok | 10 / 10 |
| CRX-10iA/L | 0.75 m | 0.83 m | 0.18, 0.58, −0.09, 0, −0.90, −0.18 | ok | 10 / 10 |
| CRX-10iA/LP | 0 m | 0.74 m | 0.20, 0.63, −0.34, 0, −0.61, −0.20 | ok | 10 / 10 |
| CRX-20iA/L | 0.75 m | 0.83 m | 0.18, 0.58, −0.09, 0, −0.90, −0.18 | ok | 10 / 10 |
| CRX-30iA | 0.75 m | 1.05 m | 0.18, 0.63, −0.25, 0, −0.69, −0.18 | ok | 10 / 10 |

台の位置は、腕の長さから `configure_task` が決めます。Mimic の数は、この条件（スクリプトの元のデモ 2 つ、物体はキューブ）での
1 回の結果で、学習したモデルの成功率ではありません。

## 公開モデルの CRX-3iA を作る {#crx3ia}

[公開した FANUC のモデル](../models.md#crx3ia)は CRX-3iA で学習しました。同じ設定は、同梱の例から作れます。例のスクリプトが
[FANUC-CORPORATION/fanuc_description](https://github.com/FANUC-CORPORATION/fanuc_description)（Apache-2.0）を版を固定して
ダウンロードし、CRX-3iA を URDF に展開します。`xacro` が必要です。ROS がなければ（クラウドの GPU など）urdf2vla の環境に
入れます。ROS 2 の xacro と同じ URDF になります。

```bash
uv pip install xacro                  # ROS 2 があれば: source /opt/ros/jazzy/setup.bash
bash examples/crx3ia/fetch_urdf.sh    # → examples/crx3ia/fanuc_description/crx3ia.urdf
urdf2vla init projects/crx3ia --from examples/crx3ia/project.yaml
```

```yaml title="projects/crx3ia/project.yaml"
name: crx3ia

robot:
  urdf: ../../examples/crx3ia/fanuc_description/crx3ia.urdf
  gripper: {simready: robotiq_2f_85, mount_link: fanuc_flange}   # グリッパを取り付ける

cameras:          # DROID の配置: 手先 + 左右
  - preset: wrist
  - preset: left
  - preset: right

overrides:        # generated/ を編集せずに、生成された値を変える
  robot: {}
  task: {}
  cameras: {}
```

ほかの CRX も同じスクリプトで展開できます: `bash examples/crx3ia/fetch_urdf.sh crx10ia_l`（ほかに `crx5ia`、`crx10ia`、
`crx10ia_lp`、`crx20ia_l`、`crx30ia`）。この例のファイル（`examples/crx3ia/`）で確かめているのは CRX-3iA です。

工程は上と同じです。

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

CRX-3iA では次のようになります。

- **`configure_robot`** — 「Robotiq 2F-85 を `fanuc_flange` に取り付けます」。手先の link や指の開く向きの質問は
  出ません。グリッパの形はアセットから分かるからです。
- **`configure_task`** — 「台を 10 cm 手前に寄せました」。CRX-3iA は小さく、グリッパを真下に向けるとその長さの分だけ
  手首が高くなります。urdf2vla は、手先を真下に向けたまま作業域の全体に届くかを逆運動学（IK）で確かめ、届くまで台を手前に寄せます。
- **`import_robot`** — `needs_input`。FANUC の URDF のゼロ姿勢は手先が台の方を向かないので、IK で求めた初期姿勢を提案し、
  `robot.default_pose` を質問します。提案は、公開したモデルの学習の初期姿勢です。
- **`launch_sim`** — 21 の検査がすべて通り、りんご・ライム・洋梨・キューブの `grasp_hold` も通ります。

<figure markdown="span">
  ![CRX-3iA の手先・左・右のカメラ（エピソードの開始時）](../assets/crx3ia_cameras.png){ width="900" }
  <figcaption>NVIDIA のアセットライブラリの Robotiq 2F-85 を付けた FANUC CRX-3iA を、手先・左・右のカメラで見たところ。
  腕は FANUC の URDF から、グリッパは urdf2vla が取り付けたものです。</figcaption>
</figure>

公開したモデルのデータ（50 本）は、スクリプトの操作（`--device scripted`）で記録しました。流れを確かめるなら 10 本で:

```bash
urdf2vla configure_vla_interface --project projects/crx3ia
urdf2vla setup_teleoperation     --project projects/crx3ia
urdf2vla collect_dataset         --project projects/crx3ia --device scripted --num-demos 10
```

手元では、スクリプトが 12 回の試行で 10 個のデモを記録し、変換したデータセットからの再生は 4 回すべて成功しました
（`convert_dataset` の後に `evaluate_vla --replay --episodes 4`）。学習と評価の結果は[公開モデルとデータセット](../models.md#crx3ia)にあります。

<figure markdown="span">
  ![記録した CRX-3iA のエピソードの再生](../assets/crx3ia_replay.gif){ width="900" }
  <figcaption>スクリプトで記録した CRX-3iA のデモを、変換したデータセットから再生したところ（<code>evaluate_vla --replay</code>）。</figcaption>
</figure>

同じ CRX-3iA のグリッパを UFactory xArm Gripper に付け替えた例は、[グリッパを取り付ける・付け替える](your-robot.md#simready)にあります。
