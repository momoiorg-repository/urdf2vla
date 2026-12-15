# ロボットの記述からゼロで作る（通しの例）

メーカーが公開しているロボットの記述（ROS のパッケージ）を `git clone` するところから、Isaac Sim でデモを記録し、
Isaac Lab Mimic で増やすところまでを、1 つのロボットで通します。例は **FANUC CRX-5iA** ですが、手順はどのロボットでも同じです。
各節の「自分のロボットでは」に、ロボットによって変わる所を書きました。

例の出力は、2026-12-15 にこの手順を RTX 5080 のマシンで実行したときのものです。時間もそのときの値です。
セットアップ（`urdf2vla doctor` が `ok`）は済んでいるものとします（[Brev](brev.md)・[ローカルの Linux](../install.md)）。
同梱の Franka で全工程を先に試すなら [Franka のチュートリアル](../tutorial.md)、グリッパの付け替えや双腕は
[自分のロボットを URDF からシミュレーションする](your-robot.md) を見てください。

## 0. フォルダの置き方 {#layout}

urdf2vla のリポジトリの中の `projects/` に、ロボットごとのプロジェクトを作ります。ロボットの記述もプロジェクトの中
（`robot/`）に置くと、1 つのフォルダにまとまり、Isaac Sim のコンテナからもそのまま読めます（コンテナはリポジトリ全体を
読めるようにしてあります）。`projects/` は git の管理の外です。

```text
urdf2vla/                        ← git clone した urdf2vla（ここでコマンドを実行する）
├── projects/
│   └── my_crx/                  ← プロジェクト（名前は自由。urdf2vla init が project.yaml を作る）
│       ├── project.yaml         ← 人が編集するのはこのファイルだけ
│       ├── answers.yaml         ← 質問への回答（urdf2vla answer が書く）
│       ├── robot/               ← ロボットの記述（自分で置く）
│       │   ├── fanuc_description/   ← git clone したメーカーの記述（xacro とメッシュ）
│       │   └── crx5ia.urdf      ← urdf2vla xacro で展開した URDF
│       ├── generated/           ← 工程が生成した設定（編集しない。変えるなら project.yaml の overrides）
│       ├── build/               ← Isaac Sim 用のロボット（USD）と検査の報告（*_report.yaml）
│       ├── snapshots/           ← launch_sim のカメラの画像
│       ├── datasets/            ← 記録したデモ（*.hdf5）
│       ├── logs/                ← 工程ごとのログと、最後の結果（latest_<工程>.json）
│       └── state.json           ← 工程の状態（urdf2vla status が読む）
└── examples/ src/ docs/ …
```

## 1. ロボットの記述を取得する {#description}

```bash
cd ~/urdf2vla && source .venv/bin/activate
mkdir -p projects/my_crx/robot
git clone https://github.com/FANUC-CORPORATION/fanuc_description projects/my_crx/robot/fanuc_description
```

FANUC のリポジトリには、CRX（`fanuc_crx_description`）のほか、LR Mate や M-20 などの記述も入っています（約 630 MB、6 秒）。
CRX の機種ごとのファイルは `fanuc_crx_description/robot/<機種>.urdf.xacro` です（`crx3ia`・`crx5ia`・`crx10ia`・`crx10ia_l`・
`crx10ia_lp`・`crx20ia_l`・`crx30ia`）。

!!! note "自分のロボットでは"
    ロボットの記述は、たいてい `<名前>_description` という ROS のパッケージ（`package.xml` のあるフォルダ）で、`urdf/` か
    `robot/` に xacro（`*.urdf.xacro`）、`meshes/` に形状のファイルがあります。展開するのは、`<robot name="…">` で始まる
    いちばん外側の xacro です（中で `xacro:include` するマクロのファイルではありません）。URDF そのもの（`*.urdf`）が
    公開されていれば、次の節は飛ばして、その URDF を `robot/` に置きます。
    記述は `robot/` の中に clone かコピーします。別の場所へのシンボリックリンクにすると、メッシュを探すときにたどらず、
    シミュレーションのコンテナ（プロジェクトのあるリポジトリだけを読む）からも読めません。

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

!!! note "自分のロボットでは"
    - xacro に引数があれば、後ろに `name:=value` で渡します（例: UR は `ur_type:=ur5 name:=ur5`）。
    - パッケージが別のリポジトリにあれば（`パッケージ … が見つかりません`）、`--package-path <そのフォルダ>` を足します。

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

!!! note "自分のロボットでは"
    URDF にグリッパがあれば、この質問は出ません。出る質問と答え方は[質問される可能性のあること](your-robot.md#run)にまとめました。
    質問には、`project.yaml` に書く（`robot:` の下）か、`urdf2vla answer --project … key=value` で答えます。
    [`urdf2vla view`](view.md) なら、ロボットを 3D で見ながら答えられます。

## 4. 設定を作り、Isaac Sim に取り込む {#configure}

```bash
urdf2vla inspect_robot    --project projects/my_crx   # 1 秒かからない
urdf2vla configure_robot  --project projects/my_crx   # 腕・グリッパ・関節
urdf2vla configure_task   --project projects/my_crx   # 台・物体・箱の配置
urdf2vla configure_camera --project projects/my_crx   # 手先と左右のカメラ
urdf2vla import_robot     --project projects/my_crx   # Isaac Sim に取り込む（30〜60 秒。初回はもっとかかる）
```

各コマンドは結果を JSON で出します。見る所は 3 つです。

| キー | 意味 |
|---|---|
| `status` | `ok`（終わった）・`needs_input`（質問に答える）・`error`（止まった。`urdf2vla diagnose` へ） |
| `next` | 次に実行する工程 |
| `warnings` | 止まるほどではないが、知っておくこと（例: 「Robotiq 2F-85 を 'fanuc_flange' に…取り付けます」） |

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

## 6. 設定を変えたら `status` を見る {#status}

設定を変えたら、どの工程からやり直すかを `urdf2vla status` が示します。たとえば物体をライムに変えると、こうなります。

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

- `stale`: 変えた値が、生成された設定にまだ入っていない。`next` はそれを作り直す工程になります。
- `inputs_changed_after`: `project.yaml`・`answers.yaml` を変える前に実行した工程の一覧です。どの値を変えたかまでは
  分からないので、`stale` が空なら、変えた値を使う工程からやり直します（分からなければ `inspect_robot` から。
  ホストの工程は 1 秒かかりません）。

`next` の工程から順に、`setup_teleoperation` まで実行し直します。**記録の前の設定を変えたら、記録したデモは混ぜずに
別の `--dataset` の名前で記録し直します**（同じ名前に追記しようとすると、`collect_dataset` が設定の違いを見つけて止まります）。

## 7. テレオペで元のデモを記録し、Mimic で増やす {#record}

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

## 8. 工程が止まったら `diagnose` {#diagnose}

`"status": "error"` で止まったら、同じ工程を繰り返す前に `urdf2vla diagnose` を実行します。例として、物体を 4 つ（既定）の
まま `record_source_demos` を実行したときです。

```text
"errors": ["Mimic は物体 1 つと容器のタスクで使います。project.yaml の task.objects を 1 つ（例: [color_cube]。
           いまは 4 つ）にし、configure_task からやり直してください。"]
```

```bash
urdf2vla diagnose --project projects/my_crx
```

```text
"status": "identified"
"observed": [{"id": "F1", "fact": "工程のエラー", …},
             {"id": "F2", "fact": "生成されたタスクの物体", "value": ["apple", "lime", "pear", "color_cube"]},
             {"id": "F3", "fact": "置き場所と、それが容器（アセットのあるもの）か", "value": {"key": "klt_bin", "container": true}}]
"recommended_fix": {"change": "project.yaml の task.objects を 1 つ（例: [color_cube]）にする（どの物体にするかはユーザが決める）。",
                    "requires_user_confirmation": true, "rerun_from": "configure_task"}
```

読む順は次のとおりです。

1. **止まった工程と事実**（`stage`・`observed`）: ファイルから読んだ事実で、どれも出どころ（`source`）が付いています。
2. **原因の候補**（`candidates`）: 事実が支持する候補（`supported`）と、確かめていない候補（`unknown`）。`status` が
   `identified` でも候補は候補です。見たことのない失敗では外れることがあります。
3. **確かめ方**（`checks`）と**直し方**（`recommended_fix`）: 確かめてから直します。`requires_user_confirmation` が
   `true` の直し方（物体を選ぶ、記録し直すなど）は、人が決めます。

[diagnose の読み方](../troubleshooting.md#diagnose)にほかの例があります。

## 9. エージェントと進めるとき {#agent}

Codex や Claude Code に任せるときも同じ工程を実行します（[Codex または Claude Code で進める](claude-code.md)）。
エージェントは、`recommended_fix` を含むどの直し方も、適用する前にあなたに確認します。記録したデモを記録し直す直し方も
同じです。確認されたら、`diagnose` の事実と確かめ方を見てから答えてください。

## 確かめた機種 {#verified}

この手順（1〜7。元のデモは `--device scripted` の 2 つ、Mimic は `--num-demos 10`）を、RTX 5080 のマシンで CRX の 7 機種に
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
