"""No external calls. Exercise the production upload API with a controlled embedding provider."""

import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from realsoft_pdf import Block, Page, ParseResult

from realknowledgehub_rag import api, embeddings, provider


class SDK:
    def __init__(self):
        self.embeddings = self
        self.calls = []
        self.fail_at = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def create(self, *, model, input, encoding_format):
        assert model == embeddings.MODEL
        assert all("[PDF " not in text for text in input)
        if len(self.calls) == self.fail_at:
            raise embeddings.EmbeddingError(429)
        self.calls.append(input)
        return SimpleNamespace(
            data=[
                SimpleNamespace(index=i, embedding=[1.0] + [0.0] * (embeddings.DIMENSIONS - 1))
                for i in reversed(range(len(input)))
            ],
            model=model,
            usage=SimpleNamespace(total_tokens=17),
        )


def sample(size):
    pages = [
        Page(
            i,
            "",
            "extracted",
            [Block(i + 1, "body", None, f"Electricity production in region {i}")],
        )
        for i in range(size)
    ]
    return json.dumps(ParseResult(pages, document_id="a" * 64).pre_ingest().retrieval_dict())


@pytest.fixture
def setup(tmp_path, monkeypatch):
    sdk = SDK()
    monkeypatch.setattr(provider, "client", lambda _: sdk)
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    # Enable the upload policy, then use temporary file stores in offline tests.
    monkeypatch.setenv("RKH_VECTOR_STORAGE", "PGVectorStorage")
    app = api.create_app(tmp_path)
    monkeypatch.delenv("RKH_VECTOR_STORAGE")
    with TestClient(app, headers={"X-Rag-Client": "web"}) as client:
        yield client, sdk


def send(client, *files):
    result = client.post("/api/books", files=[("files", file) for file in files])
    assert result.status_code == 202
    data = result.json()
    client.headers["x-library"] = data["token"]
    return data


def finish(client):
    for _ in range(500):
        res = client.get("/api/index")
        assert res.status_code == 200
        stats = res.json()
        assert "cache" not in stats
        assert 0 <= stats["existing"] <= stats["stored"] <= stats["total"]
        if stats["phase"] in ("ready", "failed"):
            return stats
        assert stats["percent"] < 100
        time.sleep(0.02)
    pytest.fail("Indexing timed out")


def test_duplicate_renamed_and_query_tokens_are_separate(setup):
    client, sdk = setup
    raw = sample(4)
    result = send(client, ("a.json", raw), ("b.json", raw))
    assert len(result["books"]) == 1
    stats = finish(client)
    assert stats["phase"] == "ready" and stats["percent"] == 100
    assert stats["tokens"] == 17 and stats["written"] == stats["inputs"] == 4
    send(client, ("renamed.json", raw))
    stats = finish(client)
    assert stats["existing"] == stats["stored"] == 4
    assert stats["tokens"] == stats["written"] == stats["inputs"] == 0
    assert len(sdk.calls) == 1
    r = client.post(
        "/api/ask", json={"question": "energy production", "thread": "a", "graph": False}
    )
    assert r.json()["details"]["embedding"] == embeddings.MODEL
    assert len(sdk.calls) == 2 and finish(client) == stats
    assert client.get("/api/index", headers={"x-library": "bogus"}).status_code == 410


def test_resume_verified_batches_only(setup):
    client, sdk = setup
    sdk.fail_at = 1
    size = embeddings.UPLOAD_BATCH + 3
    raw = sample(size)
    send(client, ("a.json", raw))
    failed = finish(client)
    assert failed["phase"] == "failed" and failed["percent"] < 100
    assert failed["stored"] == embeddings.UPLOAD_BATCH and failed["tokens"] == 17
    assert (
        client.post("/api/ask", json={"thread": "anon", "question": "energy"}).status_code == 409
    )
    sdk.fail_at = None
    send(client, ("a.json", raw))
    stats = finish(client)
    assert stats["phase"] == "ready" and stats["tokens"] == 17
    assert stats["existing"] == embeddings.UPLOAD_BATCH and stats["inputs"] == 3
    assert stats["stored"] == size and not set(sdk.calls[0]).intersection(sdk.calls[1])


def test_batch_reuse_preserves_positions_and_counts_real_usage(setup):
    _, sdk = setup
    job = embeddings.IndexProgress(3)
    job.cache["known"] = [0.0, 1.0] + [0.0] * (embeddings.DIMENSIONS - 2)
    embed = embeddings.openai_embeddings(progress=job, client=sdk)
    matrix = asyncio.run(embed(["new\n[PDF 1]", "known", "new\n[PDF 2]"]))
    assert sdk.calls == [["new"]]
    assert list(matrix[:, 0]) == [1, 0, 1] and job.inputs == 1 and job.tokens == 17
    job.record(SimpleNamespace(), 1)
    assert job.report()["tokens"] is None


def test_invalid_selection_does_not_bill(setup):
    client, sdk = setup
    bad = client.post(
        "/api/books",
        files=[("files", ("valid.json", sample(3))), ("files", ("broken.json", "{}"))],
    )
    assert bad.status_code == 422
    assert not sdk.calls
