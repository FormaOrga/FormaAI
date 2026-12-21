"""Supplement-information endpoint tests (offline: mock provider)."""

from __future__ import annotations

import asyncio
import json


def test_supplement_info_returns_educational_envelope(client):
    r = client.post(
        "/api/ai/supplements/info",
        json={
            "supplements": ["creatine", "  vitamin d  "],
            "question": "What are these commonly used for?",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["feature"] == "supplement_information"
    assert body["supplements"] == ["creatine", "vitamin d"]
    assert body["summary"]
    assert body["source_record_ids"] == []
    joined = " ".join(body["limitations"]).lower()
    assert "not medical advice" in joined
    assert "no doses" in joined


def test_supplement_info_question_only_is_accepted(client):
    r = client.post(
        "/api/ai/supplements/info",
        json={"question": "What is whey protein used for in general?"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["supplements"] == []
    assert any("no supplement list" in n.lower() for n in body["limitations"])


def test_supplement_info_rejects_empty_and_malformed(client):
    assert client.post("/api/ai/supplements/info", json={}).status_code == 422
    assert (
        client.post("/api/ai/supplements/info", json={"supplements": ["   "]}).status_code
        == 422
    )
    assert (
        client.post(
            "/api/ai/supplements/info",
            json={"supplements": [f"s{i}" for i in range(11)]},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/ai/supplements/info", json={"supplements": ["x" * 121]}
        ).status_code
        == 422
    )


def test_supplement_info_flags_symptom_question(client):
    r = client.post(
        "/api/ai/supplements/info",
        json={
            "supplements": ["creatine"],
            "question": "I have chest tightness, should I take it?",
        },
    )
    assert r.status_code == 200
    limitations = [n.lower() for n in r.json()["limitations"]]
    assert any("symptoms" in n for n in limitations)


def test_supplement_info_prompt_boundaries_and_postprocess():
    from app.orchestrator import Orchestrator
    from app.providers.base import BaseProvider, ProviderResponse

    class Stub(BaseProvider):
        name = "mock"

        def __init__(self, text: str):
            super().__init__(api_key=None)
            self.text = text
            self.requests = []

        async def complete(self, req, *, model, temperature):
            self.requests.append(req)
            return ProviderResponse(
                text=self.text, input_tokens=10, output_tokens=10, latency_ms=1
            )

    stub = Stub(
        json.dumps(
            {
                "summary": "you must take creatine",
                "observations": ["Commonly discussed for strength training."],
                "recommendations": ["Talk with a pharmacist before starting."],
            }
        )
    )
    orch = Orchestrator(provider=stub, model="stub")
    out = asyncio.run(
        orch.supplement_info(["creatine"], question="What does it do?")
    )

    # Overreaching claim downgraded by the deterministic safety layer.
    assert "you must take" not in out.summary.lower()
    assert out.observations == ["Commonly discussed for strength training."]
    assert out.recommendations == ["Talk with a pharmacist before starting."]
    assert out.feature == "supplement_information"

    sent = stub.requests[0].messages[0]["content"]
    assert "- creatine" in sent
    assert "plain text labels" in sent
    assert "Do NOT prescribe" in sent
    assert "doses" in sent
    assert "pharmacist" in sent
    assert '"summary"' in sent and '"observations"' in sent
