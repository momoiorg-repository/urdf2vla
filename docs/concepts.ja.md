# urdf2vla のしくみ

urdf2vla は、ロボットの URDF から VLA の学習と評価までを、**工程**（Skill）に分けて 1 つずつ進めるコマンドです。
各工程は自分の結果を検査し、URDF から分からないことだけを質問します。このページは、どのロボットでも同じツールの決まりです。
実際の流れは事例（[Franka](tutorial.md)、[FANUC CRX](guides/from-scratch.md)）で見られます。

## 工程 {#steps}

| 段階 | 工程 | 実行する場所 | すること |
|---|---|---|---|
| 設定を作る | `inspect_robot` → `configure_robot` → `configure_task` → `configure_camera` | 手元（1 秒かからない） | URDF を読み、ロボット・台と物体・カメラの設定を `generated/` に書く |
| 取り込みと検査 | `import_robot` → `launch_sim` | シミュレーションのコンテナ | ロボットを Isaac Sim の USD に変換し、物理・カメラ・把持を検査する |
| 記録 | `configure_vla_interface` → `setup_teleoperation` → `collect_dataset`（または `record_source_demos` → `generate_mimic`） | 主にシミュレーションのコンテナ | モデルの入出力を決め、デモを記録する（[記録のガイド](guides/recording.md)） |
| 学習と評価 | `convert_dataset` → `train_vla` → `evaluate_vla` | GR00T のコンテナ（評価はシミュレーションのコンテナも） | 記録を変換し、GR00T N1.7 を fine-tune し、シミュレーションで成功率を測る（[学習のガイド](guides/training.md)） |

前の工程が済んでいないと、次の工程は始まりません。各工程の前提・読むもの・書くもの・オプションは
[リファレンス](reference.md)にあります。

## プロジェクトのフォルダ {#layout}

urdf2vla のリポジトリの中の `projects/` に、ロボットごとのプロジェクトを作ります。ロボットの記述もプロジェクトの中
（`robot/`）に置くと、1 つのフォルダにまとまり、Isaac Sim のコンテナからもそのまま読めます（コンテナはリポジトリ全体を
読めるようにしてあります）。`projects/` は git の管理の外です。

```text
urdf2vla/                        ← git clone した urdf2vla（ここでコマンドを実行する）
├── projects/
│   └── my_robot/                ← プロジェクト（名前は自由。urdf2vla init が project.yaml を作る）
│       ├── project.yaml         ← 人が編集するのはこのファイルだけ
│       ├── answers.yaml         ← 質問への回答（urdf2vla answer が書く）
│       ├── robot/               ← ロボットの記述（自分で置く）
│       │   ├── <名前>_description/  ← git clone したメーカーの記述（xacro とメッシュ）
│       │   └── <機種>.urdf      ← urdf2vla xacro で展開した URDF
│       ├── generated/           ← 工程が生成した設定（編集しない。変えるなら project.yaml の overrides）
│       ├── build/               ← Isaac Sim 用のロボット（USD）と検査の報告（*_report.yaml）
│       ├── snapshots/           ← launch_sim のカメラの画像
│       ├── datasets/            ← 記録したデモ（*.hdf5）
│       ├── logs/                ← 工程ごとのログと、最後の結果（latest_<工程>.json）
│       └── state.json           ← 工程の状態（urdf2vla status が読む）
└── examples/ src/ docs/ …
```

記述は `robot/` の中に clone かコピーします。別の場所へのシンボリックリンクにすると、メッシュを探すときにたどらず、
シミュレーションのコンテナ（プロジェクトのあるリポジトリだけを読む）からも読めません。

## 結果の JSON {#json}

各コマンドは結果を JSON で出し、`logs/latest_<工程>.json` にも保存します。見る所は 3 つです。

| キー | 意味 |
|---|---|
| `status` | `ok`（終わった。終了コード 0）・`needs_input`（質問に答える。2）・`error`（止まった。1。`urdf2vla diagnose` へ） |
| `next` | 次に実行する工程 |
| `warnings` | 止まるほどではないが、知っておくこと（例: 「Robotiq 2F-85 を 'fanuc_flange' に…取り付けます」） |

`error` のときは `errors` が理由です。ほかの項目（`questions`・`outputs`・`data` など）は[リファレンス](reference.md)にあります。
終了コードを使えば、シェルスクリプトから続行・入力待ち・停止を判断できます（[自動化](reference.md#automation)）。

## 質問に答える {#answer}

`needs_input` のとき、`questions` の各項目に、聞いていること（`key`・`prompt`）と、候補（`candidates`）や提案
（`suggestion`）が入っています。答え方は 3 つです。

- `project.yaml` の `robot:` の下に書く。分かっていることを先に書いておけば、質問されません。
- `urdf2vla answer --project … key=value` で答える（`answers.yaml` に入ります）。初期姿勢の提案を使うなら
  `robot.default_pose=suggested`。
- [`urdf2vla view`](guides/view.md) で、ロボットを 3D で見ながら答える（同じ `answers.yaml` に保存します）。

答えたら、結果の `next` の工程から実行し直します。出る質問の一覧は
[自分のロボットに当てはめる](guides/your-robot.md#run)にあります。

<figure markdown="span">
  ![CRX-3iA の urdf2vla view の質問の欄](assets/view_questions_crx3ia.png){ width="900" }
  <figcaption><code>urdf2vla view</code> での CRX-3iA の初期姿勢の質問。<b>提案の姿勢を見る</b> で、<code>suggested</code>
  と答える前にその姿勢を確かめられます。灰色の箱は取り付けたグリッパの代わりの表示です（view はグリッパのアセットを読みません）。</figcaption>
</figure>

## 設定を変えたら `status` を見る {#status}

`generated/` のファイルは編集しません（次に実行すると書き直されます）。変えるのは `project.yaml` で、生成された値を
変えるときは `overrides:` に書きます。設定を変えたら、どの工程からやり直すかを `urdf2vla status` が示します。
たとえば [FANUC CRX の事例](guides/from-scratch.md)のプロジェクトで、物体をライムに変えると、こうなります。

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

## 工程が止まったら `diagnose` {#diagnose}

`"status": "error"` で止まったら、同じ工程を繰り返す前に `urdf2vla diagnose` を実行します。何も変更しません。
例として、同じプロジェクトで、物体を 4 つ（既定）のまま `record_source_demos` を実行したときです。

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

各項目の意味とほかの例は[診断の読み方](troubleshooting.md#diagnose)にあります。マシンの問題（コンテナが起動しない、
GPU が見つからない）は `urdf2vla doctor` で調べます。

## 人とエージェント {#agent}

Codex や Claude Code に任せるときも、エージェントは同じ工程を実行します（[Codex または Claude Code で進める](guides/claude-code.md)）。
エージェントは、`recommended_fix` を含むどの直し方も、適用する前にあなたに確認します。記録したデモを記録し直す直し方も
同じです。確認されたら、`diagnose` の事実と確かめ方を見てから答えてください。
