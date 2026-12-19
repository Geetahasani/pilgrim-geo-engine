from geo.llm import build_client
from geo.llm.gemini import GeminiClient
from geo.llm.base import LLMError


def test_missing_key_is_skipped(monkeypatch):
    monkeypatch.delenv("NOPE_KEY", raising=False)
    assert build_client({"id": "x", "provider": "groq", "model": "m", "api_key_env": "NOPE_KEY"}) is None


def test_unknown_provider_is_skipped():
    assert build_client({"id": "x", "provider": "nope", "model": "m"}) is None


def test_gemini_parses_grounding_citations():
    client = GeminiClient({"id": "g", "model": "gemini-x"}, "k")
    data = {
        "candidates": [{
            "content": {"parts": [{"text": "Try "}, {"text": "Pilgrim."}]},
            "groundingMetadata": {
                "webSearchQueries": ["best shampoo hair fall india"],
                "groundingChunks": [{"web": {"uri": "https://vertexaisearch.cloud.google.com/r/abc", "title": "mamaearth.in"}}],
            },
        }]
    }
    resp = client._parse(data, grounded=True)
    assert resp.text == "Try Pilgrim."
    assert resp.grounded is True
    assert resp.citations[0]["domain"] == "mamaearth.in"


def test_gemini_falls_back_to_ungrounded(monkeypatch):
    client = GeminiClient({"id": "g", "model": "gemini-x"}, "k", {"min_seconds_between_calls": 0})
    calls = []

    def fake_post(url, payload, headers, timeout=90):
        calls.append("tools" in payload)
        if "tools" in payload:
            raise LLMError("quota", 429, "RESOURCE_EXHAUSTED")
        return {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}

    monkeypatch.setattr(client, "_post", fake_post)
    resp = client.generate("q", grounding=True)
    assert calls == [True, False]
    assert resp.grounded is False and "grounding_error" in resp.raw
    # later calls skip grounding instead of retrying it every time
    resp2 = client.generate("q2", grounding=True)
    assert calls == [True, False, False]
    assert resp2.grounded is False and "grounding_error" in resp2.raw


def test_parse_json_shapes():
    from geo.llm import parse_json

    assert parse_json('{"groups": [1]}', "groups") == {"groups": [1]}
    assert parse_json('```json\n{"groups": [1]}\n```', "groups") == {"groups": [1]}
    assert parse_json('[{"groups": [1]}]', "groups") == {"groups": [1]}
    assert parse_json('[{"groups": [1]}, {"groups": [2]}]', "groups") == {"groups": [1, 2]}
    assert parse_json('[{"i": 0, "g": "G1"}]', "assign") == {"assign": [{"i": 0, "g": "G1"}]}
    assert parse_json('Sure! {"labels": []}') == {"labels": []}
    assert parse_json('{"groups": [1]}\n{"groups": [2]}', "groups") == {"groups": [1, 2]}


def test_exa_answer_parses_citations(monkeypatch):
    from geo.llm.exa import ExaAnswerClient

    client = ExaAnswerClient({"id": "exa-answer", "model": "exa-answer"}, "k", {"min_seconds_between_calls": 0})
    monkeypatch.setattr(client, "_post", lambda *a, **k: {
        "answer": "Try Pilgrim serum [1][2]. See a dermatologist [2].",
        "citations": [{"url": "https://www.vogue.in/x", "title": "Vogue"}, {"url": "https://discoverpilgrim.com/p"}],
        "costDollars": {"total": 0.005},
    })
    resp = client.generate("q")
    assert resp.text == "Try Pilgrim serum. See a dermatologist."
    assert [c["domain"] for c in resp.citations] == ["vogue.in", "discoverpilgrim.com"]
    assert resp.grounded and resp.raw["cost"] == 0.005
