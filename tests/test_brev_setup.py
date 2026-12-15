"""docker/brev_setup.sh（NVIDIA Brev の準備）。root も GPU も要らない部分だけ: 構文、--help、--status の表示。
ドライバ・Docker・systemd の段階は、偽の nvidia-smi / docker / apt を置いた Ubuntu 22.04 のコンテナで確かめる（DEVELOPMENT.md）。"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "docker" / "brev_setup.sh"
LAUNCHABLE = SCRIPT.with_name("brev_launchable.sh")
pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="bash がない")


def run(*args: str, state: Path | None = None) -> subprocess.CompletedProcess:
    env = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"}
    if state is not None:
        env["URDF2VLA_SETUP_STATE"] = str(state)
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=30)


def test_syntax():
    assert subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True).returncode == 0


def test_help_prints_the_header():
    r = run("--help")
    assert r.returncode == 0
    assert "NVIDIA Brev" in r.stdout and "HF_TOKEN" in r.stdout
    assert "set -euo" not in r.stdout


def test_unknown_argument_fails():
    assert run("--bogus").returncode == 2


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (None, "まだ始まっていません"),
        ("running: images", "セットアップ中（images）"),
        ("rebooting: driver", "再起動します（1 分以内）"),
        ("reboot needed: driver", "sudo reboot"),
        ("failed: cdi", "「cdi」で止まりました"),
        ("done", "セットアップ済み（/data/urdf2vla）"),
    ],
)
def test_status(tmp_path: Path, status: str | None, expected: str):
    if status is not None:
        (tmp_path / "status").write_text(status + "\n")
        (tmp_path / "env").write_text("TARGET_USER=ubuntu\nUSER_HOME=/home/ubuntu\nREPO=/data/urdf2vla\n")
    r = run("--status", state=tmp_path)
    assert r.returncode == 0
    assert expected in r.stdout


def test_status_done_shows_doctor_errors(tmp_path: Path):
    (tmp_path / "status").write_text("done\n")
    (tmp_path / "doctor.json").write_text('{"skill": "doctor", "status": "error", "errors": ["cdi_spec: GPU の CDI の定義がありません"]}')
    r = run("--status", state=tmp_path)
    assert "cdi_spec: GPU の CDI の定義がありません" in r.stdout


@pytest.mark.parametrize("download_exit", [0, 22])
def test_launchable_uses_the_selected_ref_and_requires_a_successful_download(tmp_path: Path, download_exit: int):
    curl = tmp_path / "curl"
    curl.write_text(
        """#!/bin/bash
set -eu
previous=
for arg; do
    if [[ "$arg" == https://* ]]; then printf '%s\\n' "$arg" > "$TEST_DIR/url"; fi
    if [[ "$previous" == --output ]]; then
        printf '%s\\n' "$arg" > "$TEST_DIR/download"
        printf '%s\\n' 'printf "%s\\n" "$URDF2VLA_REF"' > "$arg"
    fi
    previous="$arg"
done
exit "$DOWNLOAD_EXIT"
"""
    )
    curl.chmod(0o755)
    env = {
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "TEST_DIR": str(tmp_path),
        "URDF2VLA_REF": "v1.2.3",
        "DOWNLOAD_EXIT": str(download_exit),
    }
    result = subprocess.run(["bash", str(LAUNCHABLE)], capture_output=True, text=True, env=env, timeout=30)

    assert result.returncode == download_exit
    assert result.stdout == ("v1.2.3\n" if download_exit == 0 else "")
    assert (tmp_path / "url").read_text().strip().endswith("/v1.2.3/docker/brev_setup.sh")
    assert not Path((tmp_path / "download").read_text().strip()).exists()



STUBS = {
    # modinfo: この kernel 用の module の版（MODINFO_VERSION）
    "modinfo": 'echo "${MODINFO_VERSION:-580.196.11}"',
    # $T/sys/<module>/holders/<使う側>: /sys/module の代わり。使う側が残っている module は外せない（本物の rmmod と同じ）
    "lsmod": 'echo "Module Size Used"; ls "$T/sys"',
    "rmmod": 'echo "rmmod $1" >> "$T/calls"; [[ "$1" != "${RMMOD_FAIL:-}" ]] || exit 1; '
    '[[ -z "$(ls -A "$T/sys/$1/holders")" ]] || { echo "rmmod: ERROR: Module $1 is in use by: $(ls "$T/sys/$1/holders")"; exit 1; }; '
    'rm -rf "$T/sys/$1"; rm -f "$T"/sys/*/holders/"$1"',
    "modprobe": 'echo "modprobe $1" >> "$T/calls"; mkdir -p "$T/sys/$1/holders"; [[ "$1" != nvidia ]] || echo new > "$T/kernel"',
    # nvidia-smi: 新しい module が読み込まれたら 580、それまでは userspace と合わずに失敗する
    "nvidia-smi": '[[ "$(cat "$T/kernel")" == new ]] && echo 580.196.11 || exit 9',
    "systemctl": 'echo "systemctl $*" >> "$T/calls"; [[ "$1" != is-active ]] || [[ "$3" == nvidia-persistenced ]]',
    "nvidia-modprobe": "true",
    "fuser": 'echo "/dev/nvidia0: 1234"',
}


def reload(tmp_path: Path, holders: dict[str, list[str]] | None = None, **env: str) -> tuple[int, list[str], str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in STUBS.items():
        (bin_dir / name).write_text("#!/bin/bash\n" + body + "\n")
        (bin_dir / name).chmod(0o755)
    if holders is None:  # Brev の L40S: gdrdrv（GDRCopy）が nvidia を使っている
        holders = {"nvidia_uvm": [], "nvidia_drm": [], "nvidia_modeset": ["nvidia_drm"], "nvidia": ["nvidia_uvm", "nvidia_modeset", "gdrdrv"], "gdrdrv": []}
    for module, users in holders.items():
        (tmp_path / "sys" / module / "holders").mkdir(parents=True)
        for user in users:
            (tmp_path / "sys" / module / "holders" / user).touch()
    (tmp_path / "kernel").write_text("old\n")
    (tmp_path / "calls").write_text("")
    script = f"URDF2VLA_SETUP_SOURCE_ONLY=1 source {SCRIPT}; set +e; reload_driver; echo rc=$?"
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=False,
                       env={"PATH": f"{bin_dir}:/usr/bin:/bin", "T": str(tmp_path), "URDF2VLA_SYS_MODULE": str(tmp_path / "sys"), **env})  # fmt: skip
    rc = int(r.stdout.strip().splitlines()[-1].removeprefix("rc="))
    return rc, (tmp_path / "calls").read_text().splitlines(), r.stdout + r.stderr


def test_reload_driver_swaps_the_kernel_module_without_a_reboot(tmp_path: Path):
    rc, calls, out = reload(tmp_path)
    assert rc == 0, out
    removed = [c.split()[1] for c in calls if c.startswith("rmmod")]
    assert removed == ["nvidia_uvm", "nvidia_drm", "nvidia_modeset", "gdrdrv", "nvidia"]  # 使う側から外す
    assert calls.index("systemctl stop nvidia-persistenced") < calls.index("rmmod nvidia_uvm")
    assert calls.index("modprobe nvidia") < calls.index("modprobe gdrdrv") < calls.index("systemctl start nvidia-persistenced")
    assert "一緒に外した module: gdrdrv" in out


def test_reload_driver_without_extra_modules(tmp_path: Path):
    rc, calls, out = reload(tmp_path, holders={"nvidia_uvm": [], "nvidia": ["nvidia_uvm"]})
    assert rc == 0, out
    assert [c for c in calls if c.startswith("rmmod")] == ["rmmod nvidia_uvm", "rmmod nvidia"]
    assert "一緒に外した" not in out


def test_reload_driver_gives_up_and_restarts_services_when_a_module_is_busy(tmp_path: Path):
    rc, calls, out = reload(tmp_path, RMMOD_FAIL="gdrdrv")
    assert rc == 1
    assert not any(c.startswith("modprobe nvidia") for c in calls)
    assert calls[-1] == "systemctl start nvidia-persistenced"
    assert "GPU を使っているもの" in out


def test_reload_driver_needs_the_new_module_for_this_kernel(tmp_path: Path):
    rc, calls, _ = reload(tmp_path, MODINFO_VERSION="570.172.08")
    assert rc == 1
    assert calls == []  # サービスも module も触らない
