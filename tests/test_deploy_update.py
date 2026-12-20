"""Exercise the Bash updater with a local Git repository and a fake Docker CLI."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest


def commit(repo, text):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    if not (repo / ".git").exists():
        git("init", "-q", "-b", "main")
    git("add", ".")
    git(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "commit",
        "-qm",
        text,
    )
    return git("rev-parse", "HEAD")


def test_deploy_uses_committed_dependencies_and_preserves_rollback(tmp_path):
    bash = shutil.which("bash")
    if os.name == "nt":
        bash = shutil.which(
            "bash.exe", path=os.path.join(os.environ["ProgramFiles"], "Git", "bin")
        )
    if not bash:
        pytest.skip("Deployment requires Bash")

    app = tmp_path / "rag"
    runtime = app / "runtime"
    runtime.mkdir(parents=True)
    for path in (
        "web/index.html",
        "realknowledgehub_rag/api.py",
        "pyproject.toml",
        "uv.lock",
        "deploy/Dockerfile",
        "deploy/.dockerignore",
        "deploy/compose.yaml",
        "deploy/domain.sh",
        "deploy/probe.py",
        "deploy/init-db.sh",
    ):
        (app / path).parent.mkdir(exist_ok=True)
        (app / path).touch()
    (app / "deploy/install.sh").write_text('test -z "$FAIL_PROBE"\n')
    lock = app / "uv.lock"
    lock.write_text('name = "s3dyeh"\nversion = "1.5.0"\n')

    script = (Path(__file__).parents[1] / "deploy/update.sh").read_text()
    script = script.replace("/opt/s3dyeh-rag-runtime", '"$repo/runtime"')
    assert "/opt/" not in script
    (app / "deploy/update.sh").write_text(
        """flock() { true; }
docker() {
    echo "$RAG_TAG $*" >> "$runtime/docker.log"
    if [[ $1 == build ]]; then
        [[ ! -e "${!#}/pdf" ]]
        [[ -z "$FAIL_BUILD" ]] || return 1
        cat "${!#}/uv.lock" > "$runtime/built"
    fi
}
"""
        + script,
        newline="\n",
    )
    rag = commit(app, "RAG")

    def run(*, fail=False, fail_build=False):
        env = dict(
            os.environ,
            GIT_ALLOW_PROTOCOL="none",
            FAIL_PROBE="1" if fail else "",
            FAIL_BUILD="1" if fail_build else "",
        )
        result = subprocess.run(
            [bash, "deploy/update.sh"], cwd=app, env=env, capture_output=True, text=True
        )
        assert (result.returncode != 0) == (fail or fail_build), (
            result.stdout + result.stderr
        )
        if fail:
            assert "Restoring previous RAG image" in result.stdout, (
                result.stdout + result.stderr
            )
        return (runtime / "active").read_text().strip()

    log = runtime / "docker.log"
    legacy = f"{rag}-{'a' * 40}"
    (runtime / "active").write_text(legacy)
    assert run(fail=True) == legacy
    assert f"{legacy} compose up" in log.read_text()
    previous = run()
    assert previous == rag
    assert 'version = "1.5.0"' in (runtime / "built").read_text()

    lock.write_text('name = "s3dyeh"\nversion = "1.5.1"\n')
    second = commit(app, "Update S3dyeh dependency")
    assert run(fail_build=True) == previous
    assert run(fail=True) == previous
    assert f"{previous} compose up" in log.read_text()
    current = run()
    assert current == second
    assert 'version = "1.5.1"' in (runtime / "built").read_text()
    builds = log.read_text()
    assert (
        f"org.opencontainers.image.revision={second}" in builds
        and f"--tag s3dyeh-rag:{current}" in builds
    )
    assert "pdf.revision=" not in builds
