"""Run after npm ci and npm run build in web. Package only release assets."""

import tarfile
from hashlib import sha256
from io import BytesIO
from pathlib import Path

deploy = Path(__file__).resolve().parent
root = deploy.parent
pdf = root.parent / "RealKnowledgeHub-PDF"
out = root.parent / "output" / "s3dyeh-rag.tar.gz"
out.parent.mkdir(exist_ok=True)
assert (root / "web/dist/index.html").is_file()
with tarfile.open(out, "w:gz") as archive:

    def add(path, name):
        raw = path.read_bytes()
        if path.suffix in (".sh", ".yaml", ".conf"):
            raw = raw.replace(b"\r\n", b"\n")
        item = tarfile.TarInfo(name)
        item.size = len(raw)
        item.mode = 0o755 if path.suffix == ".sh" else 0o644
        archive.addfile(item, BytesIO(raw))

    for name in (
        "Dockerfile",
        ".dockerignore",
        "compose.yaml",
        "init-db.sh",
        "install.sh",
        "domain.sh",
        "probe.py",
    ):
        add(deploy / name, name)
    for name in ("pyproject.toml", "uv.lock"):
        add(root / name, name)
    add(pdf / "pyproject.toml", "pdf/pyproject.toml")
    for path in (root / "realknowledgehub_rag").glob("*.py"):
        if path.name != "chat.py":
            add(path, "realknowledgehub_rag/" + path.name)
    for path in (pdf / "realsoft_pdf").iterdir():
        if path.is_file() and (
            path.suffix in {".py", ".ttf", ".txt", ".typed", ".css"}
            or path.name == "LICENSE"
        ):
            add(path, "pdf/realsoft_pdf/" + path.name)
    for path in (pdf / "realsoft_pdf/resources").glob("*"):
        if path.suffix in (".json", ".html"):
            add(path, "pdf/realsoft_pdf/resources/" + path.name)
    for path in (root / "web/dist").rglob("*"):
        if path.suffix in {".html", ".css", ".js", ".woff2", ".svg"}:
            add(path, path.relative_to(root).as_posix())
    add(root / "realknowledgehub_rag/ui/Noto-LICENSE.txt", "web/dist/Noto-LICENSE.txt")
print(out, out.stat().st_size, sha256(out.read_bytes()).hexdigest())
