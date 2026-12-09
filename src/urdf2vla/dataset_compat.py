"""collect_dataset の追記の前に、既存の HDF5 の属性と今の設定が同じかを調べる（Isaac Sim を使わない）。

既存のデモがあるファイルに、違う設定（vla_interface・カメラ・タスクなど）のデモを足すと、1 つのファイルに設定の違う
デモが混ざり、ファイルの属性は最新の設定だけを示す。比べるのは、両方にある項目だけ（版によって増えた項目は比べない）。
"""

from __future__ import annotations

import json
from collections.abc import Mapping

# HDF5 の形式の版（collect.py が data.attrs["urdf2vla_format"] に書く）と、この版の convert_dataset が読める版。
# 1 = Isaac Lab 2.x 版（四元数 (w, x, y, z)）、2 = Isaac Lab 3.0 版。3 以上は、この版より新しい urdf2vla が書いた形式で、中身の意味を保証できない。
DATASET_FORMAT = 2
SUPPORTED_DATASET_FORMATS = (2,)

# 追記してよいかを決める属性（collect.py が data.attrs に書くもの）
APPEND_KEYS = ("urdf2vla_format", "robot_name", "fps", "render_fix", "state_names", "action_names", "cameras", "task",
               "vla_interface")  # fmt: skip


def _load(v):
    if isinstance(v, bytes):
        v = v.decode()
    if isinstance(v, str):
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return v
    if hasattr(v, "item"):  # numpy のスカラー
        return v.item()
    return v


def _diff(old, new, path: str) -> list[str]:
    """両方にある項目だけを比べ、違う項目の場所を返す。"""
    if isinstance(old, dict) and isinstance(new, dict):
        out = []
        if path.count(".") == 0 and path in ("cameras",) and set(old) != set(new):
            out.append(f"{path}（名前: {sorted(old)} → {sorted(new)}）")
        for k in sorted(set(old) & set(new)):
            out += _diff(old[k], new[k], f"{path}.{k}")
        return out
    if isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            return [path]
        return [d for i, (a, b) in enumerate(zip(old, new)) for d in _diff(a, b, f"{path}[{i}]")]
    if isinstance(old, (int, float)) and isinstance(new, (int, float)) and not isinstance(old, bool):
        return [] if abs(float(old) - float(new)) <= 1e-9 * max(1.0, abs(float(old))) else [path]
    return [] if old == new else [path]


def append_mismatch(existing: Mapping, new: Mapping) -> list[dict]:
    """既存の属性 existing（h5 の data.attrs）と、今の設定から作る属性 new を比べる。
    違う属性ごとに {key, problem: missing|differs, fields} を返す。空なら追記してよい。"""
    out = []
    for k in APPEND_KEYS:
        if k not in new:
            continue
        if k not in existing:
            out.append({"key": k, "problem": "missing", "fields": []})
            continue
        fields = _diff(_load(existing[k]), _load(new[k]), k)
        if fields:
            out.append({"key": k, "problem": "differs", "fields": fields[:10]})
    return out
