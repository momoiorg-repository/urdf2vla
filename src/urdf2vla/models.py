"""公開した学習済みモデル（Hugging Face）から、同じロボットのプロジェクトを作る（urdf2vla init --from-model）。

モデルの repo には重みと urdf2vla の modality 定義・vla_interface・cameras があるが、URDF・台・初期姿勢はない。
それらは学習に使った例（examples/<例>/project.yaml。初期姿勢は学習のときの値に固定してある）から作る。
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from urdf2vla.runtime.config import URDF2VLA_ROOT

# Hugging Face のモデル ID → 学習に使った例（docs/models.md の表と同じ）と、学習データの最初の姿勢
# （例の project.yaml に初期姿勢がないもの。CRX-3iA の例は IK の推奨姿勢を質問する。その答えと同じ値）
PUBLISHED: dict[str, dict] = {
    "umegan/urdf2vla-crx3ia-gr00t-n1.7": {
        "example": "crx3ia",
        "dataset": "umegan/urdf2vla-crx3ia-pickplace",
        # データセットの各エピソードの frame 0 の observation.state
        "default_pose": {"J1": 0.3208, "J2": 0.2001, "J3": 0.3074, "J4": 0.0, "J5": -1.6781, "J6": -0.3208},
    },
    "umegan/urdf2vla-franka-gr00t-n1.7": {"example": "franka", "dataset": "umegan/urdf2vla-franka-pickplace"},
}


def example_for(model_id: str) -> Path | None:
    """モデルの学習に使った例の project.yaml（知らないモデルなら None）。"""
    entry = PUBLISHED.get(model_id.strip().rstrip("/"))
    return None if entry is None else URDF2VLA_ROOT / "examples" / entry["example"] / "project.yaml"


def pin_default_pose(text: str, model_id: str) -> str:
    """project.yaml の文面（コメントを残す）の robot: に、モデルの学習の初期姿勢を書く（例に初期姿勢がなければ）。"""
    pose = PUBLISHED[model_id].get("default_pose")
    if not pose or re.search(r"(?m)^\s+default_pose:", text):
        return text
    flow = ", ".join(f"{j}: {v}" for j, v in pose.items())
    line = f"  # {model_id} の学習データの最初の姿勢（init --from-model）。モデルはこの姿勢から始めないと動かない\n  default_pose: {{{flow}}}\n"
    return re.sub(r"(?m)^(robot:\n(?:\s+.*\n)*?\s+urdf:.*\n)", lambda m: m.group(1) + line, text, count=1)


def model_dir(project_root: Path, model_id: str) -> Path:
    """モデルを置く場所: training/hf_<例>（docs の「Use a model」と同じ）。"""
    return project_root / "training" / f"hf_{PUBLISHED[model_id]['example']}"


def download(model_id: str, dest: Path) -> Path:
    from huggingface_hub import snapshot_download

    dest.mkdir(parents=True, exist_ok=True)
    return Path(snapshot_download(repo_id=model_id, local_dir=str(dest)))


def install_modality(model: Path, project_root: Path, dataset: str = "demos") -> Path | None:
    """モデルの modality 定義を datasets/<dataset>_gr00t/ に置く（evaluate_vla はそこから embodiment を登録する）。"""
    mods = sorted(model.glob("urdf2vla_modality_*.py"))
    if not mods:
        return None
    ds = project_root / "datasets" / f"{dataset}_gr00t"
    ds.mkdir(parents=True, exist_ok=True)
    return Path(shutil.copy2(mods[0], ds / mods[0].name))
