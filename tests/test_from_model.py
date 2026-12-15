"""urdf2vla init --from-model: 公開モデルと同じロボット・初期姿勢のプロジェクトを作り、モデルを training/ に置く（ネットワークなし）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from urdf2vla import models
from urdf2vla.cli import main

ROOT = Path(__file__).resolve().parents[1]
CRX_URDF = ROOT / "examples/crx3ia/fanuc_description/crx3ia.urdf"
CRX_MODEL = "umegan/urdf2vla-crx3ia-gr00t-n1.7"
FRANKA_MODEL = "umegan/urdf2vla-franka-gr00t-n1.7"


def run(capsys, *argv) -> dict:
    main(list(argv))
    return json.loads(capsys.readouterr().out)


@pytest.fixture
def fake_hub(monkeypatch):
    """Hugging Face から取得する代わりに、モデルの repo と同じファイル（modality 定義と statistics.json）を置く。"""
    calls = []

    def download(model_id: str, dest: Path) -> Path:
        calls.append(model_id)
        dest.mkdir(parents=True, exist_ok=True)
        name = models.PUBLISHED[model_id]["example"]
        (dest / f"urdf2vla_modality_{name}.py").write_text("# modality\n")
        (dest / "statistics.json").write_text("{}")
        return dest

    monkeypatch.setattr(models, "download", download)
    return calls


def test_franka_model(tmp_path, capsys, fake_hub):
    proj = tmp_path / "franka"
    r = run(capsys, "init", str(proj), "--from-model", FRANKA_MODEL)
    assert r["status"] == "ok", r
    assert fake_hub == [FRANKA_MODEL]
    cfg = yaml.safe_load((proj / "project.yaml").read_text())
    assert cfg["robot"]["default_pose"]["panda_joint4"] == -2.3562  # 例の初期姿勢をそのまま使う
    assert (proj / "training/hf_franka/statistics.json").exists()
    assert (proj / "datasets/demos_gr00t/urdf2vla_modality_franka.py").exists()
    assert r["data"]["evaluate"].endswith("--model training/hf_franka --episodes 20 --video")
    assert r["data"]["steps_before_evaluate"][0] == "inspect_robot"
    assert r["data"]["steps_before_evaluate"][-1] == "setup_teleoperation"


@pytest.mark.skipif(not CRX_URDF.exists(), reason="run examples/crx3ia/fetch_urdf.sh to get the FANUC URDF")
def test_crx3ia_model_pins_training_start_pose(tmp_path, capsys, fake_hub):
    proj = tmp_path / "crx3ia"
    r = run(capsys, "init", str(proj), "--from-model", CRX_MODEL)
    assert r["status"] == "ok", r
    text = (proj / "project.yaml").read_text()
    cfg = yaml.safe_load(text)
    assert cfg["robot"]["default_pose"] == models.PUBLISHED[CRX_MODEL]["default_pose"]
    assert cfg["robot"]["gripper"]["simready"] == "robotiq_2f_85"  # 例のほかの設定は残る
    assert "# urdf2vla の例" in text  # コメントも残る
    assert (proj / "datasets/demos_gr00t/urdf2vla_modality_crx3ia.py").exists()


def test_no_download(tmp_path, capsys, fake_hub):
    proj = tmp_path / "franka"
    r = run(capsys, "init", str(proj), "--from-model", FRANKA_MODEL, "--no-download")
    assert r["status"] == "ok", r
    assert fake_hub == []
    assert not (proj / "training").exists()
    assert any("hf download" in w for w in r["warnings"])


def test_unknown_model(tmp_path, capsys, fake_hub):
    r = run(capsys, "init", str(tmp_path / "x"), "--from-model", "someone/other-model")
    assert r["status"] == "error"
    assert CRX_MODEL in r["errors"][0]


def test_missing_urdf_points_to_fetch_script(tmp_path, capsys, fake_hub, monkeypatch):
    # FANUC の URDF は同梱していない: 取得のスクリプトを案内する
    example = tmp_path / "examples/crx3ia"
    example.mkdir(parents=True)
    (example / "project.yaml").write_text((ROOT / "examples/crx3ia/project.yaml").read_text())
    (example / "fetch_urdf.sh").write_text("#!/bin/sh\n")
    monkeypatch.setattr(models, "URDF2VLA_ROOT", tmp_path)
    r = run(capsys, "init", str(tmp_path / "p"), "--from-model", CRX_MODEL)
    assert r["status"] == "error"
    assert "fetch_urdf.sh" in r["errors"][0]


def test_pin_default_pose_keeps_an_existing_pose():
    text = "name: x\nrobot:\n  urdf: a.urdf\n  default_pose: {J1: 1.0}\n"
    assert models.pin_default_pose(text, CRX_MODEL) == text
    pinned = yaml.safe_load(models.pin_default_pose("name: x\nrobot:\n  urdf: a.urdf\n  gripper: {simready: g}\n", CRX_MODEL))
    assert pinned["robot"]["default_pose"]["J6"] == -0.3208
    assert pinned["robot"]["gripper"] == {"simready": "g"}
