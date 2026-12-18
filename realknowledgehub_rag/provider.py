"""Shared OpenAI configuration for the optional statistical features."""

import os
from pathlib import Path

from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


def setting(name: str, default: str = "") -> str:
    return (
        os.getenv(name) or dotenv_values(ENV_FILE, interpolate=False).get(name) or ""
    ).strip() or default


def api_key() -> str:
    key = setting("OPENAI_API_KEY")
    if not key:
        raise ValueError(
            "Set OPENAI_API_KEY in RealKnowledgeHub-RAG/.env before enabling OpenAI."
        )
    return key


def client(key: str):
    from openai import AsyncOpenAI

    return AsyncOpenAI(
        api_key=key, base_url="https://api.openai.com/v1", timeout=45, max_retries=2
    )
