# urdf2vla

**ロボットの URDF から、NVIDIA Isaac Sim で学習・評価した VLA（Vision-Language-Action）モデルまで。**

[English](README.md) · 📖 **[ドキュメント](https://momoiorg-repository.github.io/urdf2vla/ja/)**

![urdf2vla で学習した GR00T N1.7 のモデルが Isaac Sim で FANUC CRX-3iA を動かすところ: 手先・左・右のカメラ](docs/assets/crx3ia_model.gif)

*urdf2vla で最初から最後まで学習したモデル（FANUC CRX-3iA、シミュレーションで 20/20）:
[`umegan/urdf2vla-crx3ia-gr00t-n1.7`](https://huggingface.co/umegan/urdf2vla-crx3ia-gr00t-n1.7)。*

Isaac Sim や Omniverse、VLA の学習に先に詳しくならなくても、自分の腕で VLA 開発を始めたいロボット開発者のための
ツールです。urdf2vla は URDF を検査済みの Pick & Place の環境として Isaac Sim に取り込み、デモを記録し、
NVIDIA Isaac GR00T N1.7 を fine-tune して、シミュレーションでモデルを評価します。工程ごとに 1 つのコマンドで、
各コマンドは自分の結果を検査し、URDF から分からないことだけを質問します。工程が失敗したときは、`urdf2vla diagnose` が観察した事実・原因の候補・
設定を変える前の確かめ方を示します。

## クイックスタート

クラウド GPU を使う場合は、[NVIDIA Brev のセットアップと Launchable のガイド](docs/guides/brev.ja.md)を参照してください。

Linux、NVIDIA の RTX GPU とドライバ 580 以降、NVIDIA Container Toolkit 付きの Docker、空きディスク 150 GB 程度、
[uv](https://docs.astral.sh/uv/) が必要です。学習には 44 GB 以上の GPU が必要です（別のマシンやクラウドの GPU でもかまいません）。

```bash
git clone https://github.com/momoiorg-repository/urdf2vla.git && cd urdf2vla
uv venv .venv && uv pip install -e '.[view]' && source .venv/bin/activate
bash docker/build.sh                # 初回だけ。数十 GB をダウンロード（L40S で 13 + 4 分）
bash docker/run.sh && bash docker/run.sh gr00t
urdf2vla doctor                     # マシンを検査し、問題ごとに直し方を示す
```

セットアップ後は、ワークフローの進め方を選びます。

- **コマンドを自分で実行する。** 同梱のロボットで全工程を試します。[Franka の CLI チュートリアル](https://momoiorg-repository.github.io/urdf2vla/ja/tutorial/)
- **エージェントに工程を任せる。** Codex または Claude Code でリポジトリを開き、やりたいことを伝えます。[AI エージェントのガイド](https://momoiorg-repository.github.io/urdf2vla/ja/guides/claude-code/)
- **自分のロボットで進める。** [FANUC CRX の事例](https://momoiorg-repository.github.io/urdf2vla/ja/guides/from-scratch/): グリッパも用意された環境もない腕を、メーカーの記述からデモと Mimic まで。
- **自分のスクリプトで自動化する。** CLI を呼び出し、終了コードと JSON の結果を確認します。[シェルスクリプトでの自動化](https://momoiorg-repository.github.io/urdf2vla/ja/reference/#automation)

## いまの状態

2 本指のグリッパの付いた単腕・双腕のロボット、タスクは 1 つ（物体を箱に入れる）、シミュレーションのみ。
URDF から評価済みの GR00T N1.7 のモデルまで、FANUC CRX-3iA（20/20）と Franka Panda（19/20）で NVIDIA L40S 上で一通り検証済みです。
[学習済みモデル](https://momoiorg-repository.github.io/urdf2vla/ja/models/)を参照してください。コマンドの出力は日本語です。

設計の考え方と検証の詳細: [DEVELOPMENT.md](DEVELOPMENT.md)
