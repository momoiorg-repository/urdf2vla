# urdf2vla でできること

urdf2vla はロボットの URDF から NVIDIA Isaac Sim に Pick & Place 環境を作るツールです。デモを記録し、GR00T で
VLA（Vision-Language-Action）モデルをファインチューニングし、シミュレーションでタスクの成功率を測れます。

## 誰のためのツールか

VLA の研究でよく使われる Franka には、Isaac Lab のタスクや DROID などの公開のデータがあり、すぐに VLA を試せます。
多くのロボットにはそれがありません。たとえば FANUC の協働ロボット CRX には、メーカーが公開しているロボットの記述（xacro）が
ありますが、グリッパは付いておらず、デモを記録する Pick & Place の環境は自分で作ることになります。

urdf2vla は、そうした**自分のロボット**で VLA 開発を始めたいロボット開発者のためのツールです。Isaac Sim や Omniverse、
VLA の学習に先に詳しくならなくても、ロボットの記述からシミュレーションの環境を作り、デモを記録し、VLA を fine-tune して、
どれだけうまく動くかを測れます。

## ドキュメントの構成

| 部 | 内容 |
|---|---|
| **ツール** | [urdf2vla のしくみ](concepts.md)（工程・結果の JSON・質問・`status`・`diagnose`）、セットアップ（[NVIDIA Brev](guides/brev.md)・[手元の Linux](install.md)）、[ブラウザでの確認](guides/view.md)、[エラーの解決](troubleshooting.md)、[リファレンス](reference.md) |
| **事例** | [Franka](tutorial.md)（同梱のロボットで、記録から学習・評価まで）、[FANUC CRX](guides/from-scratch.md)（自分のロボットとして、メーカーの記述からデモと Mimic まで。7 機種）、[公開モデルとデータセット](models.md) |
| **応用** | [自分のロボットに当てはめる](guides/your-robot.md)（記述・グリッパ・質問・物体・カメラ・双腕）、[デモの記録と Mimic](guides/recording.md)、[学習と評価](guides/training.md)、[エージェントと進める](guides/claude-code.md) |

はじめてなら、セットアップ → Franka の事例で全工程を一度通す → FANUC CRX の事例 → 応用で自分のロボット、の順に読みます。

## 進め方

コマンドを自分で実行するほかに、エージェントに任せることも、スクリプトから呼ぶこともできます。

| 進め方 | 最初に読むページ |
|---|---|
| **コマンドを自分で実行する** | 同梱のロボットを使う [Franka の CLI チュートリアル](tutorial.md)へ。URDF の取り込みから学習済みモデルの評価まで、端末で 1 工程ずつ実行します。 |
| **AI エージェントに工程を任せる** | [Codex または Claude Code](guides/claude-code.md) でリポジトリを開き、やりたいことを伝えます。エージェントは同梱の Skill に従って CLI を実行し、ロボット固有の判断が必要なときに質問します。 |
| **シェルスクリプトで自動化する** | 同じ CLI をスクリプトから呼び出し、終了コードと JSON の結果を使って、続行・入力待ち・停止を判断します。[シェルスクリプトでの自動化](reference.md#automation)を参照してください。 |

## できること

- **URDF から Isaac Sim に Pick & Place 環境を作る。** アームの可動範囲をもとに台・物体・箱・カメラを配置します。
  NVIDIA のアセットライブラリからグリッパを取り付けたり、交換したりできます。[自分のロボットに当てはめる](guides/your-robot.md)。
- **ロボットとカメラを確認する。** グリッパ・初期姿勢・カメラの配置を確かめ、設定に必要な質問に答えます。
  [ブラウザで設定を確認する](guides/view.md)。
- **デモを記録する。** ロボットを自動で動かすコントローラかキーボードの遠隔操作で記録し、必要に応じて Isaac Lab Mimic で
  デモを増やせます。[学習用のデモを記録する](guides/recording.md)。
- **NVIDIA Isaac GR00T N1.7 をファインチューニングし、シミュレーションで評価する。** 成功率・失敗理由・各エピソードの動画を
  確認できます。[GR00T をファインチューニングして評価する](guides/training.md)。

```mermaid
flowchart LR
  U[ロボットの URDF] --> S[Isaac Sim の環境<br/>+ 物理の検査] --> R[デモ] --> T[GR00T N1.7<br/>fine-tune] --> E[シミュレーション<br/>での評価]
```

## 結果

| ロボット | モデル | 学習データ | シミュレーションでの成功 |
|---|---|---|---|
| FANUC CRX-3iA + Robotiq 2F-85 | [`umegan/urdf2vla-crx3ia-gr00t-n1.7`](https://huggingface.co/umegan/urdf2vla-crx3ia-gr00t-n1.7) | [データセット](https://huggingface.co/datasets/umegan/urdf2vla-crx3ia-pickplace) | **20/20** |
| Franka Panda | [`umegan/urdf2vla-franka-gr00t-n1.7`](https://huggingface.co/umegan/urdf2vla-franka-gr00t-n1.7) | [データセット](https://huggingface.co/datasets/umegan/urdf2vla-franka-pickplace) | **19/20** |

どちらも scripted のデモ 50 本から、NVIDIA L40S 1 台で約 2 時間 40 分で学習しました。動画と詳細:
[公開モデルとデータセット](models.md)。

<video autoplay loop muted playsinline width="100%" src="../assets/crx3ia_model.mp4"></video>
<p class="caption"><em>urdf2vla で学習した GR00T N1.7 のモデルが、Isaac Sim で FANUC CRX-3iA を動かすところ（評価で 20/20）。
各フレームはモデルが見る画像: 手先カメラと左右のカメラ。
<a href="models/">公開モデルとデータセット</a> · <a href="https://huggingface.co/umegan/urdf2vla-crx3ia-gr00t-n1.7">Hugging Face</a></em></p>

## 今後の発展

- **実機:** 学習したモデルをロボットのコンピュータ（Jetson Thor、RTX GPU）で動かし、シミュレーションと実際のカメラ・
  照明・物体との差を埋める。
- **シーンとタスクを増やす:** NVIDIA の SimReady アセットのシーンと物体、複数の物体を同時に、Pick & Place 以外のタスク。
- **2 本の腕の協調**、グリッパの追加、USD だけで記述されたロボット。
- **データを増やし、質を上げる:** 人が記録したデモを Mimic で増やす。

## いまの範囲

2 本指のグリッパの付いた単腕・双腕、タスクは 1 つ（物体を箱に入れる）、シミュレーションのみ。学習には **44 GB 以上**の
GPU が必要です。それ以外は 16 GB の RTX GPU で動きます。
