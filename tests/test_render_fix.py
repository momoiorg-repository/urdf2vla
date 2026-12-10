"""render_fix の RTX センサの判定（Isaac Lab 3.0 の API の形）。env.sim.has_rtx_sensors() は無い（呼ぶと AttributeError）。"""

from types import SimpleNamespace

from urdf2vla.sim.render import rtx_sensors_active


class Sim30:
    """Isaac Lab 3.0 の SimulationContext の形: has_rtx_sensors() が無く、設定で読む。"""

    def __init__(self, value):
        self.value = value

    def get_setting(self, key):
        assert key == "/isaaclab/render/rtx_sensors"
        return self.value


def test_isaaclab30_env_attribute():
    assert rtx_sensors_active(SimpleNamespace(has_rtx_sensors=True, sim=Sim30(False))) is True
    assert rtx_sensors_active(SimpleNamespace(has_rtx_sensors=False, sim=Sim30(True))) is False


def test_isaaclab30_without_env_attribute_reads_setting():
    assert rtx_sensors_active(SimpleNamespace(sim=Sim30(True))) is True
    assert rtx_sensors_active(SimpleNamespace(sim=Sim30(False))) is False
    assert not hasattr(Sim30(True), "has_rtx_sensors")  # has_rtx_sensors() を呼ぶとこの形で AttributeError になる


def test_older_api_method():
    sim = SimpleNamespace(has_rtx_sensors=lambda: True)
    assert rtx_sensors_active(SimpleNamespace(sim=sim)) is True


def test_unknown_api_renders():
    assert rtx_sensors_active(SimpleNamespace(sim=SimpleNamespace())) is True


def test_render_fix_calls_no_removed_api():
    # lab.py は torch を import するのでホストでは読み込まず、ソースに古い呼び方が残っていないことを確かめる
    from pathlib import Path

    src = (Path(__file__).parents[1] / "src/urdf2vla/sim/lab.py").read_text()
    assert "sim.has_rtx_sensors()" not in src
    assert "rtx_sensors_active(env)" in src
