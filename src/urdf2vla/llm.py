"""`urdf2vla diagnose --llm`: ローカルの LLM に、決定的な診断の事実（ID 付き）を渡して原因の仮説を書かせる（V2.1、既定で無効）。

- 使うには runtime.yaml の `llm:`（url・model）か、環境変数 URDF2VLA_LLM_URL・URDF2VLA_LLM_MODEL を設定し、`--llm` を付ける。
- URL がこの PC かプライベートのアドレス（127.0.0.0/8・10/8・172.16/12・192.168/16・::1）でなければ、`allow_remote: true` が無い限り送らない。
- LLM の出力は「LLM の推測（未確認）」として data.llm に入れ、決定的な診断（data.diagnosis）を置き換えない。
  仮説は、根拠にした事実の ID（observed の F…）を引用したものだけを残す。直し方は書かせない（確かめ方だけ）。
- LLM はコマンドを実行せず、ファイルを書かない（この関数は HTTP の要求を 1 回送り、答えを検査して返すだけ）。
- Ollama（/api/generate）と、OpenAI 互換の API（/v1/chat/completions）に対応する。Ollama には keep_alive: 0 を送り、
  答えた後にモデルを GPU から降ろさせる（Isaac Sim・GR00T の GPU メモリを圧迫しない）。
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

LABEL = "LLM の推測（未確認）"
DEFAULTS: dict[str, Any] = {
    "api": "ollama",  # ollama / openai
    "url": None,
    "model": None,
    "allow_remote": False,
    "timeout_s": 300,
    "options": {"temperature": 0.0, "seed": 0, "num_ctx": 16384},
}
PROMPT_VERSION = "v21-2"

SYSTEM = """あなたは urdf2vla（ロボットの URDF から Isaac Sim の Pick & Place 環境を作るツール）の失敗の診断を補助します。
入力の JSON には、失敗した工程、確かめた事実（facts。ID・値・出典付き）、ツールの決定的な診断（deterministic）、関係するドキュメントがあります。

規則:
1. 原因の仮説を、可能性の高い順に最大 3 つ出す。仮説ごとに、根拠にした事実の ID（例: "F3"）を cites に必ず書く。
2. facts に無いことを事実として書かない。推測は cause の中で「〜の可能性」と書く。
3. 設定の変更・ファイルの編集・コマンドの実行を指示しない。直し方は書かない。how_to_check には、どのファイルのどの値・どの画像を
   見れば仮説が正しいか分かるか（見る手順）だけを書く。値を変えて試す・再実行する手順は書かない。
4. facts から原因を 1 つに決められないときは undeterminable を true にする。
5. deterministic の候補と違う仮説を出すときは、その理由になる事実を cites に入れる。
6. 日本語で書く。

出力は次の形の JSON だけ:
{"hypotheses": [{"cause": "…", "cites": ["F1"], "how_to_check": "…", "confidence": "low|medium|high"}], "undeterminable": false, "summary": "…"}"""

SCHEMA = {
    "type": "object",
    "properties": {
        "hypotheses": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "cause": {"type": "string"},
                    "cites": {"type": "array", "items": {"type": "string"}},
                    "how_to_check": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                },
                "required": ["cause", "cites", "how_to_check", "confidence"],
            },
        },
        "undeterminable": {"type": "boolean"},
        "summary": {"type": "string"},
    },
    "required": ["hypotheses", "undeterminable", "summary"],
}


def llm_config(runtime_path: str | Path | None = None) -> dict:
    """runtime.yaml の `llm:` と環境変数（URDF2VLA_LLM_URL・URDF2VLA_LLM_MODEL が優先）。"""
    import yaml

    from urdf2vla.runtime.config import URDF2VLA_ROOT

    cfg = {**DEFAULTS, "options": dict(DEFAULTS["options"])}
    path = Path(runtime_path or os.environ.get("URDF2VLA_RUNTIME", URDF2VLA_ROOT / "runtime.yaml"))
    raw = (yaml.safe_load(path.read_text()) or {}) if path.exists() else {}
    sec = raw.get("llm") or {}
    cfg.update({k: v for k, v in sec.items() if k != "options"})
    cfg["options"].update(sec.get("options") or {})
    cfg["url"] = os.environ.get("URDF2VLA_LLM_URL") or cfg["url"]
    cfg["model"] = os.environ.get("URDF2VLA_LLM_MODEL") or cfg["model"]
    return cfg


def is_local(url: str) -> bool:
    """URL の行き先がこの PC かプライベートのアドレスか（ホスト名は名前解決したすべてのアドレスで判断する）。"""
    host = urlparse(url).hostname
    if not host:
        return False
    try:
        addrs = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            addrs = [ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(host, None)]
        except OSError:
            return False
    return bool(addrs) and all(a.is_loopback or a.is_private for a in addrs)


def _docs_excerpt(checks: list[str], skill: str, limit: int = 40) -> list[str]:
    """docs/troubleshooting.ja.md から、失敗した検査・工程の名前を含む行（表の行）。リポジトリの外に入れたときは無し。"""
    p = Path(__file__).resolve().parents[2] / "docs" / "troubleshooting.ja.md"
    if not p.exists():
        return []
    names = [c.split(":")[0] for c in checks] or [skill]
    out = [ln.strip() for ln in p.read_text().splitlines() if ln.startswith("|") and any(f"`{n}" in ln for n in names)]
    return out[:limit]


def build_prompt(diagnosis: dict) -> dict:
    """LLM に渡す入力（同じ診断なら同じ文字列）。"""
    stage = diagnosis.get("stage") or {}
    facts = [{"id": o["id"], "fact": o["fact"], "value": o["value"], "source": o["source"]} for o in diagnosis.get("observed") or []]
    det = {
        "status": diagnosis.get("status"),
        "candidates": [{"id": c["id"], "cause": c["cause"], "support": c["support"], "supported_by": c["supported_by"], "against": c["against"]}
                       for c in diagnosis.get("candidates") or []],
        "unknown": diagnosis.get("unknown") or [],
    }
    body = {"failed_step": stage, "facts": facts, "deterministic": det,
            "docs": _docs_excerpt(stage.get("failed_checks") or [], stage.get("skill") or "")}
    user = json.dumps(body, ensure_ascii=False, sort_keys=True, default=str)
    return {"system": SYSTEM, "user": user, "version": PROMPT_VERSION}


def _post(url: str, payload: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - URL は is_local で確かめたもの（または allow_remote）
        return json.loads(r.read().decode())


def _digest(cfg: dict) -> str | None:
    if cfg["api"] != "ollama":
        return None
    try:
        with urllib.request.urlopen(cfg["url"].rstrip("/") + "/api/tags", timeout=10) as r:  # noqa: S310
            tags = json.loads(r.read().decode()).get("models") or []
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return next((m.get("digest") for m in tags if m.get("name") == cfg["model"] or m.get("model") == cfg["model"]), None)


def validate(raw: Any, fact_ids: set[str]) -> tuple[list[dict], list[dict], bool | None, str]:
    """引用した事実の ID が observed に 1 つも無い仮説を捨てる（引用の ID のうち無いものも除く）。"""
    if not isinstance(raw, dict):
        return [], [{"reason": "JSON の object ではない"}], None, ""
    kept, dropped = [], []
    for h in raw.get("hypotheses") or []:
        if not isinstance(h, dict):
            dropped.append({"reason": "形が違う"})
            continue
        cites = [c for c in h.get("cites") or [] if isinstance(c, str) and c in fact_ids]
        bad = [c for c in h.get("cites") or [] if c not in cites]
        cause = str(h.get("cause") or "").strip()
        if not cause or not cites:
            dropped.append({"cause": cause[:200], "reason": "根拠の事実の ID が無い" if cause else "原因が空", "invalid_cites": bad})
            continue
        conf = h.get("confidence") if h.get("confidence") in ("low", "medium", "high") else "low"
        kept.append({"cause": cause[:600], "cites": cites, "how_to_check": str(h.get("how_to_check") or "")[:600], "confidence": conf,
                     **({"invalid_cites": bad} if bad else {})})
    und = raw.get("undeterminable") if isinstance(raw.get("undeterminable"), bool) else None
    return kept[:3], dropped, und, str(raw.get("summary") or "")[:600]


def run_llm(diagnosis: dict, cfg: dict) -> dict:
    """決定的な診断を LLM に渡し、検査した仮説を返す（data.llm に入れる）。失敗しても例外は出さない。"""
    out: dict[str, Any] = {"label": LABEL, "api": cfg.get("api"), "model": cfg.get("model"), "options": cfg.get("options"), "prompt_version": PROMPT_VERSION}
    if not cfg.get("url") or not cfg.get("model"):
        return {**out, "status": "not_configured",
                "message": "LLM が設定されていません。runtime.yaml の llm: に url と model を書くか、URDF2VLA_LLM_URL・URDF2VLA_LLM_MODEL を設定してください。"}
    host = urlparse(cfg["url"]).hostname
    out["url_host"] = host
    if not is_local(cfg["url"]) and not cfg.get("allow_remote"):
        return {**out, "status": "refused_remote",
                "message": f"{host} はこの PC・プライベートのアドレスではないので、診断の内容を送りません（送るなら runtime.yaml の llm: に allow_remote: true）。"}
    prompt = build_prompt(diagnosis)
    out["prompt"] = prompt
    out["prompt_sha256"] = hashlib.sha256((prompt["system"] + "\n" + prompt["user"]).encode()).hexdigest()
    out["model_digest"] = _digest(cfg)
    opts = cfg.get("options") or {}
    t0 = time.monotonic()
    try:
        if cfg["api"] == "openai":
            payload = {"model": cfg["model"], "messages": [{"role": "system", "content": prompt["system"]}, {"role": "user", "content": prompt["user"]}],
                       "temperature": opts.get("temperature", 0.0), "seed": opts.get("seed", 0), "response_format": {"type": "json_object"}}
            resp = _post(cfg["url"].rstrip("/") + "/v1/chat/completions", payload, cfg["timeout_s"])
            text = resp["choices"][0]["message"]["content"]
        else:
            payload = {"model": cfg["model"], "system": prompt["system"], "prompt": prompt["user"], "format": SCHEMA, "stream": False,
                       "options": opts, "keep_alive": 0, "think": False}
            resp = _post(cfg["url"].rstrip("/") + "/api/generate", payload, cfg["timeout_s"])
            text = resp.get("response") or ""
            out["eval_count"] = resp.get("eval_count")
            out["prompt_eval_count"] = resp.get("prompt_eval_count")
    except (urllib.error.URLError, OSError, ValueError, KeyError, TimeoutError) as e:
        return {**out, "status": "error", "message": f"LLM に問い合わせられませんでした: {type(e).__name__}: {e}", "elapsed_s": round(time.monotonic() - t0, 2)}
    out["elapsed_s"] = round(time.monotonic() - t0, 2)
    out["response_sha256"] = hashlib.sha256(text.encode()).hexdigest()
    out["response_raw"] = text[:20000]
    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        return {**out, "status": "error", "message": "LLM の答えが JSON ではありませんでした。"}
    ids = {o["id"] for o in diagnosis.get("observed") or []}
    kept, dropped, und, summary = validate(raw, ids)
    return {**out, "status": "ok", "hypotheses": kept, "dropped": dropped, "undeterminable": und, "summary": summary}
