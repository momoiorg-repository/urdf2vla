"""xacro を URDF に展開する（ROS がなくても `$(find pkg)` を解決する）。

ロボットの記述の多くは ROS のパッケージ（package.xml のあるフォルダ）で、xacro の中で `$(find pkg)` を使ってほかの
ファイルを読む。ROS 2 の xacro はパッケージの場所を ament_index_python に問い合わせるが、ROS のない環境（クラウドの GPU
など）ではそこで止まる。ここでは、記述のリポジトリの中の package.xml を探してパッケージの場所を答える。
ROS 2 を読み込んでいれば、見つからないパッケージは ROS 2 に問い合わせる。
"""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from pathlib import Path

SKIP_DIRS = {"node_modules", "__pycache__", "build", "install", "log"}


def find_packages(roots: list[Path], max_depth: int = 4) -> dict[str, Path]:
    """roots の下（深さ max_depth まで）の package.xml を探し、パッケージ名 → フォルダを返す。先に見つかったものを使う。"""
    found: dict[str, Path] = {}
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            depth = len(Path(dirpath).relative_to(root).parts)
            if depth >= max_depth:
                dirnames[:] = []
            else:
                dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
            if "package.xml" in filenames:
                try:
                    name = (ET.parse(Path(dirpath) / "package.xml").getroot().findtext("name") or "").strip()
                except ET.ParseError:
                    continue
                if name:
                    found.setdefault(name, Path(dirpath))
    return found


def repo_root(path: Path) -> Path:
    """path を含む git のリポジトリの最上位（.git のあるフォルダ）。なければ path の親の親。"""
    path = path.resolve()
    for d in [path.parent, *path.parent.parents]:
        if (d / ".git").exists():
            return d
    return path.parent.parent if path.parent.parent != path.parent else path.parent


def expand(xacro_file: Path, output: Path, mappings: dict[str, str], package_paths: list[Path]) -> dict:
    """xacro_file を展開して output に書く。使ったパッケージの場所を返す。"""
    try:
        import xacro
        import xacro.substitution_args as subst
    except ImportError as e:
        raise RuntimeError("xacro がありません: uv pip install xacro（urdf2vla の環境に入れる）") from e

    xacro_file = xacro_file.resolve()
    roots = [*[Path(p).resolve() for p in package_paths], repo_root(xacro_file)]
    packages = find_packages(roots)
    used: dict[str, str] = {}

    def ros_find(name: str) -> str:
        from ament_index_python.packages import (
            get_package_share_directory,  # ROS 2 を読み込んでいるときだけある
        )

        return get_package_share_directory(name)

    def eval_find(name: str) -> str:
        if name in packages:
            used[name] = str(packages[name])
            return str(packages[name])
        try:
            used[name] = ros_find(name)
            return used[name]
        except Exception:  # noqa: BLE001, S110 - ROS 2 がない・パッケージがない（下でまとめて伝える）
            pass
        searched = ", ".join(str(r) for r in roots)
        raise LookupError(
            f"パッケージ {name} が見つかりません（package.xml の name が {name} のフォルダを {searched} の下から探しました）。"
            f"別の場所にあれば --package-path でそのフォルダを指定してください"
        )

    original = subst._eval_find
    subst._eval_find = eval_find
    cwd = Path.cwd()
    try:
        os.chdir(xacro_file.parent)  # xacro の相対パスの include はファイルの場所から読む
        doc = xacro.process_file(str(xacro_file), mappings=mappings)
    finally:
        subst._eval_find = original
        os.chdir(cwd)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(doc.toprettyxml(indent="  "))
    return used
