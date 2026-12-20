import json

import pytest
from fastapi.testclient import TestClient
from s3dyeh import Block, Page, ParseResult, Table

from realknowledgehub_rag.api import create_app
from realknowledgehub_rag.exports import INVALID


def report():
    cells = [
        ["Item", "2024", "2023", "البيان"],
        ["Electricity", "123", "101", "الكهرباء"],
    ]
    return ParseResult(
        [
            Page(
                0,
                "",
                "extracted",
                [
                    Block(1, "unit", None, "GWh", role="unit"),
                    Table(1, "power", None, "", cells, 1, [], "power.csv"),
                ],
            )
        ],
        document_id="e" * 64,
    ).pre_ingest()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("RKH_VECTOR_STORAGE", raising=False)
    with TestClient(create_app(tmp_path)) as browser:
        browser.headers["x-rag-client"] = "web"
        yield browser


def upload(client, data, name="my.data.json"):
    return client.post("/api/books", files={"files": (name, json.dumps(data))})


@pytest.mark.parametrize(
    "kind",
    [
        "array",
        "wrong",
        "old-schema",
        "bad-version",
        "duplicate",
        "bad-page",
        "wrong-table",
        "not-json",
        "broken",
        "missing",
    ],
)
def test_invalid_selection(client, kind):
    data = report().retrieval_dict()
    if kind == "array":
        data = []
    if kind == "wrong":
        data = {"data": 123}
    if kind == "old-schema":
        data["schema"] = "realsoft.pre_ingestion"
    if kind == "bad-version":
        data["schema_version"] = "2"
    if kind == "duplicate":
        data["passages"] *= 2
    if kind == "bad-page":
        data["passages"][0]["source_page"] = 0
    if kind == "wrong-table":
        data["table_facts"][0]["table_id"] = "bad"
    if kind == "missing":
        data.pop("table_facts")
    r = (
        client.post("/api/books", files={"files": ("invalid.json", b"{")})
        if kind == "broken"
        else upload(client, data, "file.pdf" if kind == "not-json" else "input.json")
    )
    assert r.status_code == 422 and r.json()["detail"] == INVALID


def test_session_and_atomic_replacement(client):
    for data in (report().to_dict(), report().retrieval_dict()):
        assert data["schema"] == "s3dyeh.pre_ingestion"
        response = upload(client, data)
        assert response.status_code == 200
        body = {
            "question": "كم بلغت الكهرباء عام 2024؟",
            "thread": "one",
            "graph": False,
        }
        assert (
            client.post(
                "/api/ask", headers={"x-library": "bogus"}, json=body
            ).status_code
            == 410
        )
        client.headers["x-library"] = response.json()["token"]
        r = client.post("/api/ask", json=body)
        assert r.status_code == 200 and "123" in r.json()["answer"]
        body.update(question="و٢٠٢٣؟")
        assert "101" in client.post("/api/ask", json=body).json()["answer"]
        bad = client.post(
            "/api/books",
            files=[
                ("files", ("file.json", json.dumps(data))),
                ("files", ("oops.json", "{}")),
            ],
        )
        assert bad.status_code == 422
        assert client.post("/api/ask", json=body).status_code == 410


def test_cross_origin_simple_post_rejected(client):
    del client.headers["x-rag-client"]
    assert upload(client, report().to_dict()).status_code == 403


def test_postgres_semantic_hits_without_scores_are_reranked():
    import asyncio
    from types import SimpleNamespace

    import numpy as np

    from realknowledgehub_rag.embeddings import MODEL
    from realknowledgehub_rag.query import interpret
    from realknowledgehub_rag.retrieval import _QueryVectors

    class Embeddings:
        model_name = MODEL

        async def __call__(self, inputs, context):
            return np.array([[2.0, 0.0]] * len(inputs))

    class Postgres:
        async def query(self, text, top_k, query_embedding):
            return [{"id": "one"}, {"id": "two"}, {"id": "removed"}]

        async def get_vectors_by_ids(self, ids):
            assert ids == ["one", "two", "removed"]
            return {"one": [3.0, 4.0], "two": [1.0, 0.0]}

    rag = SimpleNamespace(chunks_vdb=Postgres(), embedding_func=Embeddings())
    result = asyncio.run(
        _QueryVectors(interpret("annual electricity generation")).candidates(rag, 5)
    )
    assert [item["id"] for item in result] == ["two", "one"]
    assert [item["distance"] for item in result] == pytest.approx([1.0, 0.6])
