"""Exercise the Bash updater with real local Git repositories and a fake Docker CLI."""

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


def test_deploy_tracks_pdf_main_and_preserves_rollback(tmp_path):
    bash = shutil.which("bash")
    if os.name == "nt":
        bash = shutil.which(
            "bash.exe", path=os.path.join(os.environ["ProgramFiles"], "Git", "bin")
        )
    if not bash:
        pytest.skip("Deployment requires Bash")

    app, pdf = tmp_path / "rag", tmp_path / "pdf"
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
    (pdf / "s3dyeh").mkdir(parents=True)
    (pdf / "pyproject.toml").touch()
    marker = pdf / "s3dyeh/version.py"
    marker.write_text("first")
    first = commit(pdf, "first PDF")

    script = (Path(__file__).parents[1] / "deploy/update.sh").read_text()
    script = script.replace("/opt/s3dyeh-rag-runtime", '"$repo/runtime"')
    assert "/opt/" not in script
    (app / "deploy/update.sh").write_text(
        """flock() { true; }
docker() {
    echo "$RAG_TAG $*" >> "$runtime/docker.log"
    if [[ $1 == build ]]; then
        cat "${!#}/pdf/s3dyeh/version.py" > "$runtime/built"
    fi
}
"""
        + script,
        newline="\n",
    )
    rag = commit(app, "RAG")

    def run(*, fail=False, offline=False):
        remote = tmp_path / "offline" if offline else pdf
        env = dict(
            os.environ,
            GIT_ALLOW_PROTOCOL="file",
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0=f"url.{remote.as_uri()}.insteadOf",
            GIT_CONFIG_VALUE_0="https://github.com/s3dyeh/PDF.git",
            FAIL_PROBE="1" if fail else "",
        )
        result = subprocess.run(
            [bash, "deploy/update.sh"], cwd=app, env=env, capture_output=True, text=True
        )
        assert (result.returncode != 0) == (fail or offline), (
            result.stdout + result.stderr
        )
        if fail:
            assert "Restoring previous RAG image" in result.stdout, (
                result.stdout + result.stderr
            )
        return (runtime / "active").read_text().strip()

    log = runtime / "docker.log"
    (runtime / "active").write_text(rag)
    assert run(fail=True) == rag
    assert f"{rag} compose up" in log.read_text()
    previous = run()
    assert previous == f"{rag}-{first}"
    assert (runtime / "built").read_text() == "first"

    marker.write_text("second")
    second = commit(pdf, "PDF only")
    assert run(fail=True) == previous
    assert f"{previous} compose up" in log.read_text()
    current = run()
    assert current == f"{rag}-{second}"
    assert (runtime / "built").read_text() == "second"
    builds = log.read_text()
    assert (
        f"pdf.revision={second}" in builds and f"--tag s3dyeh-rag:{current}" in builds
    )

    assert run(offline=True) == current
    assert log.read_text() == builds
