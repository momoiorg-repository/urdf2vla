# セットアップと各工程のエラーを解決する

工程が失敗すると、JSON の結果は `"status": "error"` になり、`errors` に失敗した検査の名前が入ります。役に立つコマンドは 3 つです。

```bash
urdf2vla doctor                                  # マシンを検査する: GPU ドライバ、Docker、image、コンテナ、ディスク
urdf2vla diagnose --project projects/myrobot     # 失敗の記録・前の工程の警告・設定から、原因の候補と根拠、確かめ方を示す
urdf2vla status   --project projects/myrobot     # どの工程が済んだか、次に何を実行するか
```

ロボットではなく環境の問題に見えるとき（コンテナが起動しない、GPU が見つからない）は、まず `urdf2vla doctor` を実行します。

各工程は、検査の元になった測定値を報告ファイルにも書きます: `build/import_report.yaml`、`build/launch_report.yaml`、
`build/teleop_report.yaml`、`build/collect_report.yaml`、`build/convert_report.yaml`、`build/eval_report.yaml`。
ログの全文は `logs/` にあります。

!!! tip "設定の変え方"
    `generated/` のファイルは編集しないでください（次に実行すると書き直されます）。変更は `project.yaml` の `overrides:`
    に（生成されたファイルと同じ構造で）書き、そのファイルを作る工程と、その後の工程を実行し直します。
    `urdf2vla status` が手がかりになります。`overrides` の値が入っていない生成物は `stale` に（各工程の `warnings` にも）、
    最後に実行した後に `project.yaml`・`answers.yaml` が変わった工程は `inputs_changed_after` に出ます。どの工程からやり直すかは
    変えた値によります。その値を使う工程からやり直してください（回答なら、質問した工程の結果の `next` の工程）。

## 診断（`diagnose`）の読み方 {#diagnose}

`urdf2vla diagnose` は、失敗した工程の記録だけでなく、前の工程の警告、`project.yaml`・`answers.yaml` の設定、
生成されたファイル、報告ファイルを集め、原因の候補ごとに支持する事実・反する事実を示します。何も変更しません。
結果の `data.diagnosis` には次の項目があります。

| 項目 | 意味 |
|---|---|
| `status` | `identified`（事実が 1 つの原因だけを支持する）/ `needs_check`（確かめることがある）/ `unknown`（記録から候補を出せない） |
| `stage` | 失敗した工程と検査 |
| `observed` | 確かめた事実。ID と出典（ファイルとキー）付き。`computed` は記録から計算した値（物体の重さと指の力の比、手先が届くかなど） |
| `candidates` | 原因の候補。`support` は supported / unknown / not_supported。直し方（`fix`）は supported の候補にだけ書かれます |
| `unknown` | 記録からは分からないこと |
| `checks` | 候補ごとの確かめ方 |
| `recommended_fix` | 区別する事実で支持された候補が 1 つだけのときの直し方。それ以外は `null`（設定は変えずに、`checks` で確かめる）。データを記録し直す直し方（`rerun_from` が `collect_dataset`・`generate_mimic`）では、`requires_user_confirmation` はいつも `true` |
| `artifacts` | 直した後にやり直す工程、作り直すファイル、記録済みのデータの扱い |
| `next_safe_action` | 次に安全な操作 |

設定の変更が生成物に入っていない（`generated_config_stale`）ときは、`status` は `needs_check` で、`recommended_fix` は
書かれた工程からの作り直しだけです（設定は変えない）。作り直した後に、もう一度 `diagnose` を実行してください。
`recommended_fix` が `null` のときは、どの候補の直し方も試さずに、まず `checks` で確かめてください。
確かめた結果をもとに直した後、もう一度 `diagnose` を実行すると、候補の支持が変わります。

`identified` は、`diagnose` が知っている原因のうち 1 つを記録が支持するという意味で、原因が確実という意味ではありません。
見たことのない故障では、その原因が誤っていることがあります。
`recommended_fix` を当てる前に、それが引く事実を確かめてください。データを記録し直す直し方なら、先に記録済みのデータを直せないかを確かめてください。

## 症状から探す

### 腕が台と反対を向く・物体が床まで落ちる {#base}

見分け方:

- `launch_sim` の snapshot で、腕が台の上ではなくロボットの横や後ろにあり、手首カメラが床を写している。このとき検査は
  すべて合格することがあります（把持の検査は、腕がどこにあっても物体を宙で持てるかを見るため）。snapshot を見てください。
- 土台も固定されていないと、`launch_sim` の間にロボットごと回り、`grasp_hold` が失敗して物体が TCP から遠く離れる
  （台を越えて床まで落ちると 1 m 近く）。

URDF の根元に、質量も形もない空の link が 2 つ以上続き、その間で向きが回っているときに起きます。
Universal Robots の公式の URDF がこの作りです（`world` → `base_link` → 180° 回った `base_link_inertia`）。Isaac Sim は空の
link を剛体にしません。そのような link がロボットの土台のままだと、土台が固定されず、間の回転も抜け落ちます。urdf2vla は
いまは空の link の連なりをまとめて飛ばし、間の回転を `base_pose` に入れます。

1. urdf2vla を更新します（`git pull`）。`generated/robot_metadata.yaml` の `articulation_root` が、質量のある最初の link
   （UR なら `base_link_inertia`）になっていることを確かめます。
2. 作成済みのプロジェクトでは、`project.yaml` に足した回避策（`robot.base_pose`・`robot.front_axis`・
   `robot.gripper.mount_link`）と、`answers.yaml` の `robot.default_pose` を消します。
3. `inspect_robot` からやり直します（`import_robot` は `--force` を付けて実行）。

### 初期姿勢が台に当たる {#start-pose}

`import_robot` が初期姿勢を提案したら、`suggested` と答えます。提案の姿勢は、肘から先を台の上面から 8 cm 以上離します。
`keep` は今の姿勢のままにします。初期姿勢を一度も指定していなければ、各関節の可動範囲の中央です。UR では、腕が台の上面の
高さで水平に伸びた姿勢になります。姿勢を自分で決めるときは、`urdf2vla view` のスライダで決めて保存し
（[初期姿勢を保存する](guides/view.md#default-pose)）、`configure_robot` からやり直します。

### グリッパは閉じるが、物体が滑り落ちる・落ちる

| 失敗した検査 | 工程 | 意味 | 対処 |
|---|---|---|---|
| `joint_limits_hold` | `import_robot` | 指の関節が押されて可動範囲を越えた。シミュレータで可動範囲が効いていない。簡略化された URDF のグリッパでよく起きる | グリッパを SimReady のアセットに付け替える: `robot.gripper.simready`（[ガイド](guides/your-robot.md#simready)）。`configure_robot` からやり直す |
| `grasp_hold` | `launch_sim` | 指の間に置いた物体が、離した後に離れていった | `urdf2vla diagnose` を実行する。原因の候補（開閉の向きが逆・指の力の上限を下げた・指の link に衝突形状が無い・物体が指の力に対して重すぎる・solver の反復が既定（32、SimReady は 64）より少ない）を、支持する・しない事実とともに示す。`recommended_fix` があればそれを直し、無ければ `checks` で確かめる。物体が台の外へ落ちた（`object_offset_from_tcp_m` が 1 m 近い）なら、最初から指の間になかった: [腕が台と反対を向く](#base)を見て、手首カメラの snapshot でグリッパが腕の外を向いているかも確かめる |
| `grasp_opening` | `launch_sim` | 直動の指が物体の幅で止まらなかった（めり込んだ、またはそこまで開かなかった） | `urdf2vla diagnose` を実行する（候補は `grasp_hold` と同じ）。`overrides.robot.asset.solver_position_iterations` を増やすのは、診断が支持するときだけ |
| `object_on_table:<object>` | `launch_sim` | 物体が、大きさから決まる高さで台の上に落ち着かない | たいていはアセットの問題（剛体や衝突形状が見た目と合わない）。`task.objects` から外し、`build/launch_report.yaml`（`object_frames`）を付けて報告してください |
| `asset_size:<object>` | `launch_sim` | 生成した物体の大きさがカタログと 15 % 以上違う（アセットの縮尺や単位の誤り） | `task.objects` から外して報告してください |

物体が複数あると、把持の検査は物体ごとに出ます（`grasp_hold:<gripper>:<object>`）。失敗した物体だけ `task.objects` から
外せば、ほかの物体はそのまま使えます。グリッパの開きより幅の広い物体は、`configure_task` が警告を出して除いています。
すべての物体が除かれると `configure_task` は失敗します。開き幅は URDF の指の可動範囲から求めた値なので、`diagnose` の確かめ方で
グリッパの仕様の開き幅と比べてください（URDF の記述が実物と違うのか、物体が大きいのかは、記録からは区別できません）。

### ロボットが姿勢を保てない・震える・吹き飛ぶ

| 失敗した検査 | 意味 | 対処 |
|---|---|---|
| `no_nan` | シミュレーションが発散した | 関節のゲインを下げる（下記）、URDF に質量や慣性のない link がないか確かめる、自己衝突を有効にしていたら無効にする（`overrides.robot.asset.self_collision`） |
| `default_pose_tracking` | 初期姿勢に届かない関節がある | その関節のトルク上限（URDF が仮の値なら `robot.effort_limits`）と初期姿勢を確かめ、剛性を上げる（下記） |
| `within_limits` | 初期姿勢が関節の可動範囲の外 | `robot.default_pose` を直す |
| `gripper_motion` | グリッパが開・閉の位置に届かない | 開く向き（`grippers.0.open_position`）と、指の関節のトルク・速度の上限を確かめる |

**関節ゲインの変え方:** `actuators` はリストで、`overrides` に書いたリストは生成されたものを丸ごと置き換えます。
`generated/robot_config.yaml` の `actuators:` のリスト全体を `project.yaml` の `overrides.robot.actuators` に写し、
`stiffness` / `damping` を変えて、`configure_robot` からやり直します。

### 手先が違う向きに動く

| 失敗した検査 | 工程 | 対処 |
|---|---|---|
| `ik_direction:<arm>:+x` / `+z` / `-y` | `setup_teleoperation` | ある軸の方向に動かす指令で、別の方向に動いた、または動き切れなかった。`urdf2vla diagnose` が軸ごとの動き方を分ける: 逆向き・別の向きに十分動いたなら向きの設定（`robot.front_axis`、`arms.0.ee_link`）、どの向きにも動き切れないなら初期姿勢の手先が届く範囲の端（初期姿勢の手先から指令の先に届くかを計算する） |
| `action_label` | `setup_teleoperation` | 制御器が出す関節の目標がロボットと合わない。たいていは上の問題のどれかが原因 |

### カメラに何も写らない・違うものが写る

| 失敗した検査 | 意味 | 対処 |
|---|---|---|
| `camera_not_black` | 画像が（ほぼ）真っ黒。たいていはカメラがロボットの形状の中にある | 動かす: `project.yaml` の `cameras:`。手先カメラなら `offset`（`- {preset: wrist, offset: 0.12}`）。`configure_camera` からやり直す。手先カメラがロボットの内側を写しているなら、グリッパが腕の内側を向いているかもしれない: urdf2vla がフランジの向きを読み違えている（`generated/robot_config.yaml` の `arms` の `approach_axis`）。`mount_link` を変えても向きは変わらないので、URDF を添えて報告する |
| `camera_alive`, `camera_frames_updated` | 2 つの step の間で画像が変わらなかった。止まったカメラは学習データを台無しにする | `urdf2vla diagnose` を実行する。描画の更新が原因と支持されたら（カメラは `launch_sim` で画像を作れていて、`render_fix` が無効）、`overrides.task.render_fix: true` を書き、`configure_task` からやり直す（制御 step ごとに描画が 1 回増えます）。一部のカメラだけ止まるなら、カメラの取り付けの問題 |
| `camera_mount` | 手先カメラが設定した位置にない | `build/launch_report.yaml` を付けて不具合として報告してください |
| `first_frame_fresh` | エピソードの最初の画像に前のエピソードが写っている | そのデータセットは使わず、新しい `--dataset` の名前で記録し直す |

画像を見てください: `launch_sim` の `snapshots/<カメラ>_start.png` と `_end.png`、または全カメラの視野を描く
[`urdf2vla view`](guides/view.md)。

### 記録が失敗する・成功が少ない

`build/collect_report.yaml` に全試行が載っています（`object_lift_m`: 物体が持ち上がったか、`object_to_target_m`:
置き場所からどれだけ離れて終わったか）。`snapshots/collect_fail_*.png` は失敗した試行の最後の画像です。

- **物体が持ち上がらない** — 掴む問題: 上のグリッパの項を見るか、掴む高さを調整する（`overrides.teleop.grasp_height_offset`）。
- **持ち上がるが置けない** — 置き場所に届きにくい。
- **成功が 0** — `urdf2vla diagnose` が、試行の止まった段階と、物体の範囲・置き場所に手先が真下向きで届くか（ホストの IK）を示す。
- **`label_replay` が失敗する** — 記録した行動を再生しても同じ動きにならない（ラベルがロボットの動きを表していない）。
  先に `ik_direction` とグリッパの検査を確かめる。

### 変換・学習が失敗する

`convert_dataset` は、書き出す前に HDF5 を検査し、問題があれば何も書かずに止まります（HDF5 は読むだけ）。
問題の一覧は結果の `data.dataset_problems` にあります。

| 失敗した検査 | 対処 |
|---|---|
| `non_finite` | 状態・行動に NaN・Inf がある（データの破損・編集、または記録中の発散）。そのデータセットは使わず、別の `--dataset` 名で記録し直す |
| `image_format` | 画像の形・型が違う（H×W×3 の uint8 でない）。記録し直す |
| `empty` | フレームが 0 のデモがある。記録し直す |
| `missing_key`, `frame_count`, 次元の違い | HDF5 の中身が今の設定（`vla_interface`・カメラ）と合わない。記録したときの設定に戻すか、記録し直す |
| 形式の版（`urdf2vla_format`） | この版が読めない形式（古い版・新しい版の urdf2vla で記録）。記録した版で変換するか、記録し直す |
| 形式の版の属性が無い | `/data` に `urdf2vla_format` が無い。古い版の urdf2vla で記録したか、記録の後に属性が消えた（編集・コピーの誤り）。ファイルだけではどちらか分からないので、変換せず、`diagnose` は直し方ではなく確かめ方を出す。記録し直す前に、どの版で記録したかと、デモ（`obs`・`actions`）が残っているかを確かめる |
| 追記の拒否（`collect_dataset` の `append_mismatch`） | 同じ `--dataset` 名の HDF5 に、別の設定（タスク・カメラ・VLA の入出力・制御周期）で記録したデモがある。シミュレータを起動する前に止まり、ファイルは変えない。別の名前で記録する |
| `gr00t_loader` | GR00T が変換したデータセットを読めなかった。`convert_dataset --force` をやり直し、続くなら `build/convert_report.yaml` を付けて報告してください |
| `video_matches:<カメラ>` | エンコードした動画が記録した画像と違う。`convert_dataset --force` をやり直す |
| `finetune_args_valid` | GR00T が学習の引数を受け付けなかった。`train_vla` に渡した値を確かめる |
| `gripper_timing` | グリッパの切り替えが、どの学習サンプルでも実行できない位置にあり、モデルがそれを学べない。`convert_dataset --force` をやり直す（これを直すフレームを足します） |
| `release_check` | 学習したモデルが、デモでグリッパを開く場所で開かない。評価では物体を運んだまま放さない。`--force` で変換し直し、`gripper_timing` を確かめてから学習し直す |
| `401 … Cannot access gated repo` | 学習と評価には `nvidia/Cosmos-Reason2-2B` が必要。ライセンスに同意してログインする（[Hugging Face の設定](install.md#huggingface)） |
| 「この GPU では GR00T N1.7 を学習できません」の警告 | エラーではありません。44 GB 以上のマシンで学習します（[GR00T のファインチューニングと評価](guides/training.md#another-machine)） |

### 学習したモデルが評価で失敗する

`evaluate_vla` は失敗したエピソードごとに `build/eval_report.yaml` に原因（`failure`）を書き、いちばん多いものを
`warnings` に出します。そのエピソードの動画を `--video` で見てください。

| `failure` | 起きたこと | 対処 |
|---|---|---|
| `never_closed` | グリッパが一度も閉じなかった | モデルが物体まで届いていない。デモを増やすか、カメラに物体が写っているか確かめる |
| `missed_grasp` | 閉じたが物体が持ち上がらなかった | 把持がずれている。デモを増やすか、物体の位置のばらつきを減らす |
| `never_released` | 物体を持ち上げたまま開かなかった | 上の `gripper_timing` と `release_check` を見る |
| `released_off_target` | 放したが容器の中ではなかった | どこへ行くかを学べていない。デモか学習ステップを増やす |

### 評価が止まる: 初期姿勢がモデルと合わない {#start-pose}

`evaluate_vla --model` は、ロボットの初期姿勢（`robot.default_pose`）を、モデルの学習データの関節の範囲（checkpoint の
`statistics.json`）と比べます。学習データのエピソードはどれも初期姿勢から始まるので、範囲の外の関節があれば、モデルが
見たことのない姿勢から始めることになり、ほとんど成功しません。FANUC CRX-3iA のモデルは、手首が 90° 回った姿勢
（J6 = −0.3208 ではなく 1.25）から始めると 20 回中 3 回でした（手先カメラの画像も回る）。

- **公開したモデル:** `urdf2vla init <dir> --from-model <モデル>` でプロジェクトを作ります（[モデルを使う](models.md#use-a-model)）。
  学習のときの初期姿勢を書きます。
- **自分のモデル:** `robot.default_pose`（`answers.yaml` か `project.yaml`）をデモを記録したときの初期姿勢にして、
  `configure_robot` からやり直します。
- **わざと**（別の姿勢からモデルを試す）: `--ignore-start-pose` を付けます。食い違いは警告になります。

この確認で分かるのは、学習の範囲の外にある関節です。範囲の中でも、学習の初期姿勢と違うことはあります。

## 環境の問題

まず `urdf2vla doctor` を実行します。ここにあるものをまとめて調べ、それぞれの直し方を示します。

| メッセージ・症状 | 原因 | 対処 |
|---|---|---|
| `nvidia-smi` が失敗する、`nvidia-container-cli: … driver not loaded` | GPU ドライバが読み込まれていない。カーネルが自動更新され、新しいカーネル用のドライバのモジュールが入っていないことが多い | `urdf2vla doctor` が、ドライバとカーネル用のモジュールを一緒に更新する `apt install` のコマンド（その後に再起動）か、代わりに起動できる古いカーネルを示す |
| Docker のソケットで `permission denied` | ユーザが `docker` グループに入っていない | `sudo usermod -aG docker $USER` の後、ログインし直す |
| 「コンテナ … が起動していません」/ `No such container` | コンテナが動いていない | `bash docker/run.sh`（変換・学習・評価は `bash docker/run.sh gr00t` も） |
| 「…秒以内に終わりませんでした」 | Isaac Sim の最初の起動はシェーダのコンパイルで数分かかることがある | `--timeout` を大きくしてもう一度実行する |
| `GLXBadFBConfig` | OpenGL の設定が GPU と合わない（GPU が 2 つあるノート PC で起きやすい） | `runtime.yaml` の `env:` に `__NV_PRIME_RENDER_OFFLOAD: "1"` と `__GLX_VENDOR_LIBRARY_NAME: nvidia` を足す |
| メッシュのファイルを開けない | URDF が参照するメッシュがコンテナから見えない | `urdf2vla show --project … robot_metadata` の meshes を確かめ、フォルダを `robot.package_paths` に足す |
| `CUDA out of memory` | 他のプロセスが GPU を使っている | `nvidia-smi` で確かめ、他の学習ジョブやコンテナを止める。学習と評価は 46 GB の GPU 1 枚に同時には収まらない |
| `The NVIDIA driver on your system is too old (found version 12070)` | ドライバが 580 より古い。イメージは CUDA 13 が必要 | ドライバを 580 以上に上げる（[Brev のガイド](guides/brev.md#driver)） |
| `unresolvable CDI devices nvidia.com/gpu=all` | Docker 用の GPU の記述（CDI）がないか、古いドライバのもの | `sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml`（[詳細](guides/brev.md#cdi)） |
| checkpoint の保存中に学習が止まる | ディスクがいっぱい。checkpoint は 1 つ 24 GB | 空きを作るか `train_vla --save-total-limit` を下げる。`train_vla` は最後の checkpoint から再開する |
| `urdf2vla view` が「追加のパッケージが必要」と言う | 画面用のパッケージが入っていない | `uv pip install -e '.[view]'` |

## 助けを求める

実行したコマンド、その JSON の出力、その工程の報告ファイル（`build/*_report.yaml`）、`logs/` のログの末尾を付けて
[issue](https://github.com/momoiorg-repository/urdf2vla/issues) を作ってください。`urdf2vla diagnose` がログの関係する部分を表示します。
