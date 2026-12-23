"""Builds the browser demo into _site/: plain files that any https web host can serve.

    python scripts/build_browser_demo.py
    python -m http.server --directory _site 8000
"""

import base64
import hashlib
import io
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "_site"

PYODIDE_URL = "https://registry.npmjs.org/pyodide/-/pyodide-314.0.8.tgz"
PYODIDE_SHA512 = "74Wq1kXOC+CCEzAfxuRAO701nAcCMLjf8NrwvWpu8S41dVMXwXmLQ05dYB+F4e46AdnGo0oq7YHSVUpHsoarLQ=="
PYODIDE_FILES = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "pyodide-lock.json", "python_stdlib.zip")

APP_FILES = ("app.py", ".env.example", "fixtures/*.csv", "templates/*", "static/**/*")


def add_pyodide() -> None:
    with urllib.request.urlopen(PYODIDE_URL) as response:
        package = response.read()
    if base64.b64encode(hashlib.sha512(package).digest()).decode() != PYODIDE_SHA512:
        raise SystemExit("The downloaded Pyodide package is not the expected one.")
    (SITE / "pyodide").mkdir()
    with tarfile.open(fileobj=io.BytesIO(package)) as tar:
        for name in PYODIDE_FILES:
            (SITE / "pyodide" / name).write_bytes(tar.extractfile(f"package/{name}").read())


def add_app() -> None:
    with tempfile.TemporaryDirectory() as temp, zipfile.ZipFile(SITE / "app.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-compile",
             "--target", temp, "-r", str(ROOT / "requirements.txt")],
            check=True,
        )
        for path in sorted(Path(temp).rglob("*")):
            # MarkupSafe's compiled part is for this computer. It has a Python version to fall back on.
            if path.is_file() and path.suffix not in {".so", ".pyd", ".pyc"} and path.parent != Path(temp) / "bin":
                archive.write(path, path.relative_to(temp))
        for pattern in APP_FILES:
            for path in sorted(ROOT.glob(pattern)):
                if path.is_file():
                    archive.write(path, path.relative_to(ROOT))
        for path in sorted((ROOT / "src").rglob("*.py")):
            archive.write(path, path.relative_to(ROOT))
        archive.write(ROOT / "browser" / "browser_server.py", "browser_server.py")


def main() -> None:
    shutil.rmtree(SITE, ignore_errors=True)
    shutil.copytree(ROOT / "browser", SITE, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    shutil.copytree(ROOT / "static", SITE / "static")
    add_pyodide()
    add_app()
    size = sum(path.stat().st_size for path in SITE.rglob("*") if path.is_file())
    print(f"Built {SITE} ({size / 1_000_000:.1f} MB)")


if __name__ == "__main__":
    main()
