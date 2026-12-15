---
name: urdf2vla
description: ロボットの URDF から Isaac Sim 上に VLA 開発環境（Pick & Place）を作り、teleop・データ収集・GR00T 学習・評価へ進める。ユーザが「自分のロボットで VLA 開発を始めたい」「URDF を Isaac Sim に入れたい」「urdf2vla の次の工程を進めたい」「urdf2vla のエラーを直したい」と言ったときに使う。
---

# urdf2vla オーケストレーション

あなたの役割は **定義済みの urdf2vla Skill（CLI サブコマンド）を正しい順番で実行すること**。
Isaac Sim の設定ファイルや Isaac Lab のコードを自分で書いたり、生成された設定を推測で埋めたりしない。

## 絶対に守ること

1. **ロボットの事実を推測しない。** End Effector・制御関節・グリッパの関節と開く向き・初期姿勢・関節の役割は、
   Skill が `questions` を返したら **候補をそのままユーザに見せて選んでもらう**。自分で選ばない。
   `suggestion` は参考値で、ユーザの同意なしに回答として使わない（`suggestion: null` なら推奨はない）。
2. **`generated/` を手で編集しない。** 変更は `project.yaml` の `overrides:` か `urdf2vla answer` で行う。
3. **Skill の結果 JSON の `status`（と終了コード）に従って動く。**

| status | 終了コード | すること |
|---|---|---|
| `ok` | 0 | `next` の Skill へ進む。`warnings` があればユーザに伝える |
| `needs_input` | 2 | `questions` をユーザに提示 → 回答を `urdf2vla answer` で記録 → `next` の Skill を実行（回答はそこで取り込まれる） |
| `error` | 1 | `urdf2vla diagnose --project P` で原因と対処を確認（下の「自動で直してよい範囲」） |

終了コード 2 は失敗ではない。`set -e` のようにエラー扱いしないこと。`next` には次に実行する Skill 名だけが入る。

## 準備と実行方法

```bash
cd <urdf2vla リポジトリ>
source .venv/bin/activate          # urdf2vla コマンドが使えるようになる（または .venv/bin/urdf2vla を使う）
urdf2vla doctor                    # 最初に実行環境を検査する（GPU ドライバ、Docker、image・コンテナ、ディスク、アセットサーバ）
bash docker/build.sh               # 初回だけ（image urdf2vla/isaaclab_arena:b9e37c5 がなければ）。30〜60 分かかるので事前にユーザに伝える
bash docker/run.sh                 # シミュレーション用コンテナ urdf2vla-sim。何度実行しても安全（止まっていれば起動するだけ）
urdf2vla init projects/<name> --urdf <URDF の絶対パス>
urdf2vla init projects/<name> --from-model <HF のモデル ID>   # 公開したモデルを試すとき（docs/models.md の表。同じロボット・学習の初期姿勢で作り、約 12 GB を取得する）
urdf2vla status --project projects/<name>   # 各工程の状態と next
urdf2vla <skill> --project projects/<name> [オプション]   # Skill の実行（オプションは `urdf2vla <skill> --help`）
urdf2vla skills --json              # Skill 一覧（phase・入出力・前提）
```

`.xacro` は直接読めないので、先に URDF に展開する: `urdf2vla xacro <記述>/robot/<機種>.urdf.xacro -o projects/<name>/robot/<機種>.urdf`
（ROS 不要。`$(find パッケージ)` を記述のリポジトリの `package.xml` から答える。xacro の引数は `name:=value`、別のリポジトリの
パッケージは `--package-path`）。記述のリポジトリは `projects/<name>/robot/` に `git clone` すると、プロジェクトにまとまり、
メッシュ（`package://`）も見つかる。通しの例: `docs/guides/from-scratch.md`。
公開の URDF の例: FANUC CRX は `bash examples/crx3ia/fetch_urdf.sh`、Universal Robots は `bash examples/ur5/fetch_urdf.sh [ur5e など]`
（どちらも ROS 2 不要）で取得し、`urdf2vla init projects/<name> --from examples/<例>/project.yaml` から始める。

## Phase 1 の流れ

1. `inspect_robot` — URDF 解析。ここで **End Effector の候補が複数ある・回転関節の指の開く向きが分からない・arm/gripper 以外の可動関節がある**
   と質問が返る。腕や残すグリッパのメッシュが見つからないときは `error` になるので、ROS パッケージの場所を聞いて `project.yaml` の
   `robot.package_paths` に書く（カメラや取付金具など、それ以外の部品のメッシュがないだけなら警告を出して形なしで進む）。
   **腕だけの URDF（グリッパがない）** では `robot.gripper_joints` の質問が出る。手首の関節を答えさせず、
   `project.yaml` の `robot:` に `gripper: {simready: robotiq_2f_85}` を書いてグリッパを付けるかをユーザに聞く
2. `configure_robot` — 未回答の質問が残っていれば同じ質問で `needs_input` になる
3. `configure_task` — 物体の候補と箱を選び（project.yaml の `task.objects` / `task.container`）、台・物体を置く範囲・箱を自動配置
4. `configure_camera` — 既定は URDF にあるカメラ（名前に camera / cam / optical を含む link。手・頭など。`inspect_robot` の `data.cameras` に出る）で、足りない分だけ DROID の配置で補う（手のカメラのない腕に wrist、頭のカメラがなければ左右の外部カメラ）。URDF にカメラがなければ DROID と同じ配置: 手先（wrist）+ ロボットの左右の外部カメラ（left / right）。双腕では `wrist` が腕ごとに展開され 4 台になる。正面（front）・横（side）・URDF のカメラ（urdf）も選べる。ユーザが実機カメラの情報（取付 link・位置姿勢・K 行列）を持っていれば `project.yaml` の `cameras:` に明示指定する。カメラの位置や向きを見ながら決めたいユーザには `urdf2vla view` のカメラの欄を案内する（保存は `answers.yaml` の `cameras` で、`project.yaml` より優先。保存後に configure_camera → launch_sim）。launch_sim で `camera_not_black` に失敗したら、カメラがメッシュの中にある（`clip_near` を大きく、または位置を外へ）
5. `import_robot` — USD 変換と検査（関節名・剛体・発散・初期姿勢追従・関節限界・グリッパ開閉）。
   初期姿勢で手先が下を向いていなければ IK で推奨姿勢を求め、`robot.default_pose` を質問する
   ユーザが初期姿勢を目で見て決めたいときは、`urdf2vla view` の「ロボット」欄でスライダを動かし「この姿勢を初期姿勢として保存」を
   押してもらう（`answers.yaml` の `robot.default_pose`。`project.yaml` より優先）。その後 `configure_robot` → `configure_task` →
   `configure_camera` → `import_robot` → `launch_sim` をやり直す
6. `launch_sim` — 環境を起動し `snapshots/*.png` を保存。**`*_start.png` と `*_end.png` を開いて、ロボット・台・物体・置き場所が写っているか確認し、ユーザにも見せる**
   （画像を開けないときは、そのパスをユーザに伝えて見てもらう）。
   GUI で見たいと言われたら WebRTC で配信する（Ctrl-C で終了。ユーザは Isaac Sim WebRTC Streaming Client で接続する）。
   同じマシンか同じ LAN・VPN から見るなら `urdf2vla launch_sim --project P --livestream`（モード 2）。
   Brev などのクラウドの VM に公開の endpoint 越しに接続するなら `--livestream 1 --public-ip <IPv4>`
   （クライアントが接続する VM の公開 IPv4。ホスト名しかなければ VM で `getent ahostsv4 <ホスト名>`）。
   `--public-ip` を省略すると、VM の外から見える IPv4 を自動で調べて端末に出す（`[urdf2vla] 配信の接続先: …`）。
   49100/TCP と 47998/UDP を接続元の IP に絞って開ける必要がある（手順は docs/guides/brev.ja.md の「Isaac Sim の Kit ビューポートを配信する」）

## Phase 2 の流れ（データ収集）

7. `configure_vla_interface` — state / action / 画像の仕様（`generated/vla_interface.yaml`）
8. `setup_teleoperation` — teleop 設定（`generated/teleop.yaml`）と、手先が指令どおり動くかの検査
9. `collect_dataset --device scripted --num-demos N` — 自動操作で収集（人の操作は不要）。
   人が操作したいと言われたら `--device socket`（ユーザに別の端末で `urdf2vla teleop-keys` を実行してもらう）か
   `--device keyboard --livestream`（WebRTC の画面にフォーカスしてキー操作）。Brev などの公開の endpoint 越しでは
   `launch_sim` と同じく `--livestream 1 --public-ip <IPv4>`。Mimic の元のデモのテレオペは `record_source_demos --device keyboard`
   （同じ配信の引数）で記録し、`generate_mimic`（`--source-device` なし）がそれを使って生成・記録する。生成だけをやり直すときに
   テレオペをやり直させない。`generate_mimic --livestream 1` は生成と記録も配信する（工程ごとに接続し直す）。`generate_mimic --num-demos N` は成功が N 個になるまで生成する（失敗が `--max-failures` 回で止める。`--trials` は試す回数で止める）。`generate_mimic --source-device ...` は 1〜3 を続けて実行する（scripted の確認用）。
   失敗したときは `build/collect_report.yaml` の `episodes`（`object_lift_m` = 物体が持ち上がったか、`object_to_target_m` など）と
   `snapshots/collect_fail_*.png` を見て、把持の失敗か置き場所の失敗かをユーザに説明する。
   把持の高さなどの調整は `project.yaml` の `overrides.teleop`（例: `grasp_height_offset: -0.01`）で行い、何を変えたか報告する。

## Phase 3〜4 の流れ（GR00T）

GR00T の Skill はコンテナ urdf2vla-gr00t で動く（`bash docker/run.sh gr00t`。何度実行しても安全）。

10. `convert_dataset --dataset <名前>` — GR00T 形式に変換。出力先があれば `--force` が必要（上書きしてよいかユーザに確認する）
11. `train_vla --dataset <名前>` — GPU が 44GB 未満なら学習せず `training/<job>.tar.gz` を作る（`status: ok` + warning）。
    ユーザに「大きな GPU のマシンに GR00T の image を用意し、train.sh の先頭に書いた `docker run` で学習する」と伝える。クラウドへのアップロードや HF への push は勝手にしない
12. `evaluate_vla --replay --dataset <名前>` — 学習前の検証（変換データの行動をサーバが返す）。
    学習済みなら `evaluate_vla --model <checkpoint のディレクトリ>`。結果は `build/eval_report.yaml` と `snapshots/eval_*.png`
    `--model` の評価は、初期姿勢がモデルの学習データ（checkpoint の statistics.json）の範囲の外なら始めずに止まる。
    `--ignore-start-pose` を自分で付けて進めない。食い違いをユーザに伝え、学習のときの初期姿勢を聞く（docs/troubleshooting.md#start-pose）

## ユーザへの確認の仕方

- 日本語で、その時点の質問を **1 つのメッセージにまとめて** 出す。各質問に回答キー（例: `arms.0.ee_link`）と候補、`reason` を添える。
- **`inferred`（URDF から一意に決まった値）は、最初に質問を出すとき（質問がなければ `configure_robot` の後）に一緒に見せ、
  `import_robot` の前にユーザの了承を得る**（後の Skill が新しい `inferred` を出したら、それも次の確認で見せる）。
- 補足として URDF の該当箇所（関節の origin など）を読んで事実を添えるのはよい。ロボット製品の知識で答えを誘導しない。
- URDF に問題がありそうだと気づいたら（例: 実機では動く関節が fixed になっている）、指摘だけして修正はユーザに任せる。
- End Effector・指の開く向き・初期姿勢・カメラの位置のように「見れば分かる」質問では、`urdf2vla view --project P` を
  バックグラウンドで起動し（終了しないコマンドなので完了を待たない）、表示された URL をブラウザで開いて 3D で確かめるよう勧める。ブラウザの「回答を保存」は
  `answers.yaml` に書くので、ユーザが保存したと言ったら次の Skill を実行する。view は `.[view]` が入っていないと起動しない。

回答のキーと値:

| key | 値 |
|---|---|
| `robot.gripper_joints` | 指の関節名のリスト（双腕なら両手分。例: `[joint7_R, joint7_L]`）。自動で見つからないときだけ聞かれ、決まるまで End Effector は聞かれない |
| `robot.gripper.simready` | NVIDIA のアセットのグリッパを付ける・付け替える（`robotiq_2f_85`、`ufactory_xarm`）。腕だけの URDF のとき、または URDF のグリッパが Isaac Sim で掴めないとき（`joint_limits_hold` 失敗、指が押し戻される）にユーザに提案する。project.yaml の `robot:` に `gripper: {simready: robotiq_2f_85}` と書く（answer ではない）。取付先は腕の先のフレームから自動で選ぶ（`configure_robot` の警告に出る）。別のフレームにするなら `mount_link`。xArm Gripper はライム以外の物体で失敗しやすいので、まず `robotiq_2f_85` を勧める |
| `task.objects` / `task.container` | project.yaml の `task:` に書く（answer ではない）。物体の候補（`apple` `lime` `pear` `color_cube` `rubiks_cube`、プリミティブは `cube`。既定は rubiks_cube 以外の 4 つ）と容器（`klt_bin`（既定、KLT の部品箱）、`plastic_tray`、平らな円は `disc`）。既定は 4 つの物体と KLT の箱。台の見た目は `overrides.task.table.material`（oak / walnut / plain）。configure_task がグリッパの開きに入らない物体を警告付きで除くので、その警告はユーザに伝える |
| `robot.front_axis` | `+x` / `+y` / `-x` / `-y`（ロボットの正面。+x 以外なら正面が +x を向くように回して置く） |
| `arms.<i>.ee_link` | link 名。候補以外の link も指定できる（`urdf2vla show --project P robot_metadata` の `ee_candidates` が全候補）。存在しない名前は再質問される |
| `grippers.<i>.open_position` | `lower` / `upper` |
| `grippers.<i>.open_close` | `[開, 閉]` の関節角 [rad]（指の関節に可動範囲がない continuous のときだけ聞かれる） |
| `grippers.0.max_opening` | 開き幅 [m]（configure_task が、指の可動量と指の衝突形状からの 2 つの推定が 10 % 以上違い、物体を除くときだけ聞く。実機の仕様・実測の値） |
| `joints.<name>.role` | `fixed_at_reset`（reset 時の姿勢で保持）/ `passive`（駆動しない） |
| `robot.default_pose` | `suggested`（IK の推奨姿勢）/ `keep` / `{関節名: 値, ...}` |

`inspect_robot` の warnings に「トルク上限が仮の値かもしれない」「可動範囲がない」と出たら、ユーザに実機の値を聞く。
トルクは `project.yaml` の `robot.effort_limits`（関節名の正規表現 → N·m）で URDF の値を上書きできる。勝手に値を決めない。

```bash
urdf2vla answer --project P arms.0.ee_link=robotiq_85_base_link grippers.0.open_position=lower
urdf2vla answer --project P 'robot.default_pose={J1: 0.0, J2: 0.3, J3: 0.4, J4: 0.0, J5: -1.7, J6: 0.0}'
urdf2vla answer --project P 'robot.gripper_joints=[joint7_R, joint7_L]' 'grippers.0.open_close=[-0.8, 0.0]'
```

`project.yaml` の `robot:` に `end_effector` / `control_joints` / `gripper_joints` / `gripper_open_position` / `default_pose` を最初から書いておけば質問されない。

補足（ユーザに聞かれたら説明する）:
- 質量のない frame（例: `end_effector`, `tool0`）を End Effector にしても使える。Isaac Sim では剛体の祖先 link に固定オフセット付きで取り付け、IK とカメラはその frame を基準に動く。
- project.yaml の URDF パスはホスト側のパス。シミュレータには `build/robot.urdf`（メッシュをコンテナ側の絶対パスに書き換えたもの）を渡す。
  コンテナから見えない場所のメッシュは `build/meshes/` に自動でコピーされるので、マウントの追加は不要。
- 実行環境は Isaac Lab 3.0 + Isaac Lab Arena（Isaac Sim 6.2）。四元数は `(x, y, z, w)`、設定のキーは `rot_xyzw`
  （旧キー `rot_wxyz` は変換されるが警告が出るので、ユーザに書き換えを勧める）。
- 双腕ロボットでは、VLA の state / action に両腕の関節と両グリッパを含める。`configure_camera` の `wrist` は腕ごとに
  展開されるため、既定のカメラは 4 台（左右の手先 + 左右の外部カメラ）。台は左右の肩の中央に置かれる。
  scripted 収集は物体に近い方の腕を使い、もう一方は初期姿勢のままグリッパを開いて保持する（既定の配置では毎回同じ腕）。
  双腕では scripted 収集は設定の確認用。データは、ユーザが teleop で数個のデモを記録し（`record_source_demos --device socket`、
  別の端末で `urdf2vla teleop-keys`。N で腕を切替）、Mimic で増やす。Mimic は元のデモで掴んだ腕が作業し、もう一方は止まったまま
  （元のデモはすべて同じ腕で。混ざるとエラー）。scripted がうまくいかないロボット（OpenArm・Dual Scorpion など）で scripted の
  成功率を上げようとしない。`evaluate_vla --droid` は単腕だけ。2 本の腕をつなぐ root link に質量がないと
  import_robot が `Expected 1 prims at '/World/Robot', found 2` で止まる → URDF の root link に inertial を書くようユーザに伝える。
- グリッパが前腕の延長上にあるロボット（例: OpenArm）は手首の曲げが 90° までなので手先が真下を向くのは前腕が水平か下向きのときだけで、自動配置の台では
  IK の推奨姿勢が上腕を肩より上に回す。その姿勢を採用せず、`overrides.task` で台を下げ、容器・物体を届く範囲に置き、肘を下げた
  `robot.default_pose` を書く（`examples/openarm/project.yaml` が実例）。回転する指が物体をはじく・落とすときは
  `robot.effort_limits` で指のトルクを下げる。
- 双腕のグリッパ関節が自動検出されないときは `robot.gripper_joints` に両手分を書く。連続回転の指なら
  `robot.gripper_open_close` に `[[開, 閉], [開, 閉]]` を書く（例は `examples/dual_scorpion/project.yaml`）。
- Isaac Lab 2.x 版で記録したデータ（HDF5 の urdf2vla_format 1）は convert_dataset が拒否する。ユーザに伝え、記録し直すかを聞く。
  /data に形式の版の属性が無いファイルは、古い版の記録か属性が消えたかが分からないので、別の文で拒否される。記録し直す前に、記録した版とデモが残っているかをユーザと確かめる。

## 自動で直してよい範囲 / ユーザに聞く範囲

自動で直してよい（直したら何を変えたかユーザに報告する）:
- 環境の問題に見える（コンテナが起動しない、GPU が見えない、`nvidia-container-cli` のエラー）→ まず `urdf2vla doctor` を実行し、
  その `errors` の対処をユーザに伝える。sudo が要る対処（ドライバの更新・再起動、docker グループへの追加）は自分で実行せず、ユーザに頼む
- コンテナが止まっている → `bash docker/run.sh`
- タイムアウト（初回はシェーダのコンパイルで時間がかかる）→ `--timeout` を延ばして再実行
- GLXBadFBConfig → `runtime.yaml` の `env` に `__NV_PRIME_RENDER_OFFLOAD: "1"`, `__GLX_VENDOR_LIBRARY_NAME: nvidia`
- ユーザが画角・台や物体の配置を変えたいとき → `project.yaml` の `overrides.cameras` / `overrides.task`（検査の失敗を直すためには使わない。下の規則）
- scripted 収集の把持の高さ・速度 → `overrides.teleop`
- 検査の失敗（`camera_alive`・`grasp_hold`・`grasp_opening`・`ik_direction` など）→ まず `urdf2vla diagnose` を実行する。
  `data.diagnosis.recommended_fix` があっても自分では直さない（`requires_user_confirmation` が false でも同じ。見たことのない故障では
  identified の診断でも原因が誤ることがある）。事実・候補・`recommended_fix`・`checks` をユーザに示し、ユーザが同意したら `change` のとおりに直して
  `rerun_from` からやり直す（例: カメラ画像が止まり、描画の更新が原因と支持されたとき `overrides.task.render_fix: true`。制御周期が変わることを伝える）。
  データを記録し直す直し方（collect_dataset・generate_mimic）は、記録済みのデータを直せないかを先にユーザと確かめる。
  `recommended_fix` が null（`status` が needs_check / unknown）なら設定を変えない。`checks` の確かめ方をユーザに示す。
  solver の反復回数（`overrides.robot.asset.solver_position_iterations`）は、診断がそれを推奨したとき（ユーザが既定より下げていたとき）以外は変えない
- `grasp_hold` の `fix` が「台の下まで落ちた」と言うとき（物体が台の外へ落ちた）は solver ではない。
  snapshots で腕が台の上にあるか・手首カメラに指が写るかを見て、ユーザにも見せる。腕が台と反対を向く・ロボットごと回るなら、
  `generated/robot_metadata.yaml` の `articulation_root` が質量のある最初の link か確かめる（docs/troubleshooting.md の
  「The arm faces away from the table」）。手首カメラがロボットの内側を写すなら、グリッパが内向きに付いている
  （`generated/robot_config.yaml` の `arms` の `approach_axis`）。`mount_link` を変えても向きは変わらないので、自分で直さず、
  URDF を添えて報告するようユーザに伝える
- `first_frame_fresh` 失敗（エピソードの最初の画像が reset 前の場面）→ そのデータセットは使わないことをユーザに伝え、同意を得てから
  collect_dataset を別の `--dataset` 名で記録し直す。それでも続くならユーザに報告する（環境を作った直後の描画の立ち上がりの問題）

失敗したときの共通の手順:
- `urdf2vla diagnose --project P` の `data.diagnosis` を読む。
  - `status`: identified（原因が 1 つに決まった）/ needs_check（確かめることがある）/ unknown（記録から候補を出せない）
  - `observed` はログ・報告・設定・前の工程の警告から集めた事実（ID と出典つき。computed は記録から計算した値）
  - `candidates` は原因の候補（support: supported / unknown / not_supported と、支持する・しない事実の ID）。
    直し方（`fix`）は supported の候補にだけ書かれる
  - `checks` は候補ごとの確かめ方、`unknown` は記録からは分からないこと
  - `recommended_fix` は、区別する事実で支持された候補が 1 つだけのときの直し方（それ以外は null）
  - `artifacts` は直した後に作り直すファイルと、記録済みのデータの扱い。`next_safe_action` は次に安全な操作
- ユーザには事実と候補を分けて伝える。`recommended_fix` が null のときは、どれかの候補の直し方を勧めず、確かめ方を示す。
  直し方は、`requires_user_confirmation`（候補では `fix_requires_user`）の値に関わらず、ユーザが同意してから当てる
  （データを記録し直す直し方では、この値はいつも true）。
- `status` の結果や各工程の `warnings` に「project.yaml の overrides.… が generated/… に入っていません」とあれば、
  設定を変えた後に、その設定を使う工程を再実行していない。書かれた工程から再実行する（設定は変えない）。
  このとき `diagnose` の `status` は needs_check で、`recommended_fix` はその作り直しだけ。作り直した後に、もう一度 diagnose する。
- `status` の `inputs_changed_after` は、最後に実行した後に project.yaml・answers.yaml が変わった工程。変えた値を使う工程からやり直す
  （回答なら、`urdf2vla answer` の結果の `next`）。
- 原因を確かめずに同じ工程をそのまま繰り返さない。収集（collect_dataset）をやり直すときは別の `--dataset` 名を使う
  （同じ名前だと既存の HDF5 に追記される）。

必ずユーザに聞く:
- End Effector・制御関節・グリッパ関節・開閉の向き・初期姿勢・関節の役割
- 関節ゲイン（`overrides.robot.actuators`）を大きく変えること、URDF 自体の修正、マウントの追加
- `joint_limits_hold` 失敗（グリッパの関節が可動範囲の外まで回る）→ グリッパを SimReady のものに付け替えるか
  （`robot.gripper.simready`）。URDF を直すかどうかもユーザが決める
- 診断で原因が特定できないとき（`log_tail` を要約して見せる）

## 生成物の場所

- `generated/robot_metadata.yaml` URDF 解析結果（`urdf2vla show --project P robot_metadata`）
- `generated/robot_config.yaml` ロボット設定（各値の出所は `provenance`: urdf / user / inferred / default）
- `generated/task.yaml`, `generated/cameras.yaml`
- `build/import_report.yaml`, `build/launch_report.yaml` 検査結果
- `logs/` 各 Skill のログと結果 JSON
