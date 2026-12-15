# 公開モデルとデータセット

urdf2vla で、ロボットの URDF から GR00T N1.7 の checkpoint まで通して学習し、Isaac Sim で評価したモデルです。
どれも、urdf2vla で動かすのに要るファイルと一緒に Hugging Face にあります。

| ロボット | モデル | 学習データ | シミュレーションでの成功 | 元のモデル |
|---|---|---|---|---|
| FANUC CRX-3iA + Robotiq 2F-85 | [`umegan/urdf2vla-crx3ia-gr00t-n1.7`](https://huggingface.co/umegan/urdf2vla-crx3ia-gr00t-n1.7) | [`umegan/urdf2vla-crx3ia-pickplace`](https://huggingface.co/datasets/umegan/urdf2vla-crx3ia-pickplace) | **20/20** | `nvidia/GR00T-N1.7-DROID`、スクリプトのデモ 50 個 |
| Franka Panda（自前のハンド） | [`umegan/urdf2vla-franka-gr00t-n1.7`](https://huggingface.co/umegan/urdf2vla-franka-gr00t-n1.7) | [`umegan/urdf2vla-franka-pickplace`](https://huggingface.co/datasets/umegan/urdf2vla-franka-pickplace) | **19/20** | `nvidia/GR00T-N1.7-DROID`、スクリプトのデモ 50 個 |

どれも NVIDIA L40S 1 枚で学習・評価しました。各工程の実測は [NVIDIA Brev で動かす](guides/brev.md) にあります。
シミュレーションだけの結果です: 場面は 1 つ、物体は 1 回に 1 つ、照明は固定。

## FANUC CRX-3iA {#crx3ia}

<video controls muted playsinline width="100%" src="../../assets/crx3ia_model.mp4"></video>
<p class="caption"><em>学習したモデルが、りんご・立方体・ライム・洋梨を箱に入れるところ（評価の 4 エピソード、物体ごとに 1 つ）。
各フレームはモデルが見る画像: 手先カメラ、左のカメラ、右のカメラ。</em></p>

![1 エピソードの 4 場面: 始め、掴んだ、箱の上、置いた](assets/crx3ia_model_steps.png)

| | |
|---|---|
| Hugging Face | [`umegan/urdf2vla-crx3ia-gr00t-n1.7`](https://huggingface.co/umegan/urdf2vla-crx3ia-gr00t-n1.7)（NVIDIA Open Model License） |
| ロボット | FANUC CRX-3iA（6 関節）と NVIDIA の SimReady の Robotiq 2F-85（[事例](guides/from-scratch.md#crx3ia)） |
| カメラ | 手先 + 左 + 右、各 256×256 |
| 状態 / 行動 | 関節 6 + グリッパ。1 回の推論で 16 step、20 Hz |
| 学習データ | スクリプトのデモ 50 個（59 回中 50 回成功、33 分）: [`umegan/urdf2vla-crx3ia-pickplace`](https://huggingface.co/datasets/umegan/urdf2vla-crx3ia-pickplace) |
| 学習 | 10,000 step、batch 32、L40S で約 2 時間 40 分（41.9 GB） |
| 評価 | **20/20**（りんご 5/5、立方体 7/7、ライム 3/3、洋梨 5/5）。中央値 174 step（8.7 秒）、目標から 15 mm |
| release_check | 10/10 |

同じデモを GR00T の DROID の並び（手先 + 外部カメラ 1 台）で学習すると 19/20 でした（洋梨を 1 回離さなかった）。

## Franka Panda {#franka}

<video controls muted playsinline width="100%" src="../../assets/franka_model.mp4"></video>
<p class="caption"><em>学習したモデルが、りんご・立方体・ライム・洋梨を箱に入れるところ（評価の 4 エピソード、物体ごとに 1 つ）:
手先カメラ、左のカメラ、右のカメラ。</em></p>

![1 エピソードの 4 場面: 始め、持ち上げ、箱の上、置いた](assets/franka_model_steps.png)

| | |
|---|---|
| Hugging Face | [`umegan/urdf2vla-franka-gr00t-n1.7`](https://huggingface.co/umegan/urdf2vla-franka-gr00t-n1.7)（NVIDIA Open Model License） |
| ロボット | Franka Emika Panda（7 関節）と URDF の Franka Hand（[Franka の CLI チュートリアル](tutorial.md)） |
| カメラ | 手先 + 左 + 右、各 256×256 |
| 状態 / 行動 | 関節 7 + グリッパ。1 回の推論で 16 step、20 Hz |
| 学習データ | スクリプトのデモ 50 個（63 回中 50 回成功、30 分）: [`umegan/urdf2vla-franka-pickplace`](https://huggingface.co/datasets/umegan/urdf2vla-franka-pickplace) |
| 学習 | 10,000 step、batch 32、L40S で 2 時間 42 分（41.6 GB） |
| 評価 | **19/20**（りんご 5/5、立方体 7/7、ライム 3/3、洋梨 4/5）。中央値 194 step（9.7 秒）、目標から 18 mm |
| release_check | 10/10 |

失敗した 1 回は、洋梨を掴んだが持ち上げられなかった（`missed_grasp`）。

## モデルを使う {#use-a-model}

1 つのコマンドで、同じロボット・学習のときの初期姿勢のプロジェクトを作り、その中にモデル（約 12 GB）をダウンロードします。

```bash
bash examples/crx3ia/fetch_urdf.sh      # FANUC だけ: URDF は同梱していない（Franka は同梱）
urdf2vla init projects/crx3ia --from-model umegan/urdf2vla-crx3ia-gr00t-n1.7
```

続けて [チュートリアル](tutorial.md) の準備の工程（`inspect_robot` から `setup_teleoperation` まで。JSON の結果の
`steps_before_evaluate` に並ぶ）を実行し、評価します。

```bash
urdf2vla evaluate_vla --project projects/crx3ia --model training/hf_crx3ia --episodes 20 --video
```

`init --from-model` は、モデルの modality config を `datasets/demos_gr00t/` にもコピーします（`evaluate_vla` はそこから
モデルの embodiment を登録する）。入力・出力・学習の詳細は Hugging Face のモデルカードにあります。

!!! note "学習のときの初期姿勢から始める"
    モデルは、学習したときの初期姿勢から始めないと動きません。FANUC のモデルは、手首が 90° 回った姿勢から始めると
    20 回中 3 回しか成功しません。`evaluate_vla` は初期姿勢をモデルの `statistics.json` の関節の範囲と比べ、範囲の外の
    関節があれば評価を始めずに止めます（[トラブルシューティング](troubleshooting.md#start-pose)）。

学習し直す・自分の変種を学習するには、データセットをプロジェクトにダウンロードして `train_vla` を実行します。

```bash
hf download umegan/urdf2vla-franka-pickplace --repo-type dataset --exclude "raw/*" --local-dir projects/franka/datasets/demos_gr00t
urdf2vla train_vla --project projects/franka --dataset demos
```

各データセットには、変換し直すための元の記録（`raw/demos.hdf5`）もあります（例: `--layout droid` で変換する）。
