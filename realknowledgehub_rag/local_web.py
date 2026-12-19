"""Run the web API against an independent, persistent, loopback PostgreSQL service."""

import os
import secrets
import subprocess
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def start_database():
    private = ROOT / ".runtime"
    private.mkdir(mode=0o700, exist_ok=True)
    env_file = private / "postgres.env"
    if not env_file.exists():
        with env_file.open("x", encoding="utf-8") as file:
            env_file.chmod(0o600)
            for name in ("DB_ADMIN", "DB_PASS"):
                file.write(f"{name}={secrets.token_hex(32)}\n")
    credentials = dotenv_values(env_file, interpolate=False)
    if not all(credentials.get(name) for name in ("DB_ADMIN", "DB_PASS")):
        raise SystemExit("Missing local database credentials in .runtime/postgres.env")
    port = str(int(os.getenv("RKH_LOCAL_PG_PORT", "15491")))
    env = {**os.environ, **credentials, "RKH_LOCAL_PG_PORT": port, "OPENAI_API_KEY": ""}
    subprocess.run(
        [
            "docker",
            "compose",
            "-p",
            "s3dyeh-rag-local",
            "--env-file",
            str(env_file),
            "-f",
            "deploy/compose.yaml",
            "-f",
            "deploy/local.yaml",
            "up",
            "-d",
            "--no-build",
            "--wait",
            "--wait-timeout",
            "150",
            "vector",
        ],
        cwd=ROOT,
        env=env,
        check=True,
    )
    os.environ.update(
        RKH_VECTOR_STORAGE="PGVectorStorage",
        POSTGRES_HOST="127.0.0.1",
        POSTGRES_PORT=port,
        POSTGRES_DATABASE="rag",
        POSTGRES_USER="rag_app",
        POSTGRES_PASSWORD=credentials["DB_PASS"],
        POSTGRES_MAX_CONNECTIONS="5",
        RKH_INDEX=str(private / "index"),
        PYTHON_DOTENV_DISABLED="1",
    )
    os.environ.pop("POSTGRES_WORKSPACE", None)


if __name__ == "__main__":
    import uvicorn

    start_database()
    uvicorn.run(
        "realknowledgehub_rag.api:create_app",
        factory=True,
        host="127.0.0.1",
        port=8792,
        access_log=False,
    )
