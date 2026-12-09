"""diagnose --llm（V2.1）: 既定で無効、外のアドレスに送らない、根拠を引用しない仮説を捨てる。HTTP は送らない（偽のサーバ）。"""

import json

from urdf2vla import llm


def _diag():
    return {"stage": {"skill": "launch_sim", "failed_checks": ["grasp_hold:g"]},
            "observed": [{"id": "F1", "fact": "x", "value": 1, "source": "build/launch_report.yaml"}],
            "candidates": [], "unknown": [], "status": "needs_check"}


def test_not_configured_sends_nothing(monkeypatch):
    monkeypatch.setattr(llm, "_post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent")))
    out = llm.run_llm(_diag(), {**llm.DEFAULTS, "url": None, "model": None})
    assert out["status"] == "not_configured"


def test_remote_url_is_refused(monkeypatch):
    monkeypatch.setattr(llm, "_post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent")))
    out = llm.run_llm(_diag(), {**llm.DEFAULTS, "url": "http://8.8.8.8:11434", "model": "m"})
    assert out["status"] == "refused_remote"


def test_is_local():
    assert llm.is_local("http://127.0.0.1:11434") and llm.is_local("http://172.21.0.2:11434") and llm.is_local("http://[::1]:8000")
    assert not llm.is_local("http://8.8.8.8") and not llm.is_local("https://api.example.invalid")


def test_uncited_hypotheses_are_dropped(monkeypatch):
    answer = {"hypotheses": [{"cause": "A", "cites": ["F1", "F9"], "how_to_check": "見る", "confidence": "high"},
                             {"cause": "B", "cites": [], "how_to_check": "", "confidence": "low"},
                             {"cause": "C", "cites": ["F7"], "how_to_check": "", "confidence": "low"}],
              "undeterminable": False, "summary": "s"}
    monkeypatch.setattr(llm, "_post", lambda url, payload, timeout: {"response": json.dumps(answer)})
    monkeypatch.setattr(llm, "_digest", lambda cfg: "sha256:x")
    out = llm.run_llm(_diag(), {**llm.DEFAULTS, "url": "http://127.0.0.1:11434", "model": "m"})
    assert out["status"] == "ok" and out["label"] == llm.LABEL
    assert [h["cause"] for h in out["hypotheses"]] == ["A"] and out["hypotheses"][0]["cites"] == ["F1"]
    assert len(out["dropped"]) == 2


def test_ollama_request_unloads_the_model(monkeypatch):
    seen = {}

    def post(url, payload, timeout):
        seen.update(payload)
        return {"response": json.dumps({"hypotheses": [], "undeterminable": True, "summary": ""})}

    monkeypatch.setattr(llm, "_post", post)
    monkeypatch.setattr(llm, "_digest", lambda cfg: None)
    llm.run_llm(_diag(), {**llm.DEFAULTS, "url": "http://127.0.0.1:11434", "model": "m"})
    assert seen["keep_alive"] == 0 and seen["stream"] is False and seen["options"]["temperature"] == 0.0


def test_prompt_is_deterministic():
    assert llm.build_prompt(_diag()) == llm.build_prompt(_diag())
