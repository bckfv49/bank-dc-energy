"""Собрать Windows x64 ZIP из исходников, CPython Embedded и зафиксированных колёс PyPI."""

import hashlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
BUILD = REPO / "build"
CACHE = BUILD / "downloads"
PYTHON = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
DIGEST = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
WIN32 = {
    "win32/win32security.pyd",
    "win32/win32api.pyd",
    "win32/lib/pywintypes.py",
    "win32/_win32sysloader.pyd",
    "pywin32_system32/pywintypes312.dll",
    "win32/lib/win32con.py",
    "win32/lib/ntsecuritycon.py",
}


def runtime(dest):
    CACHE.mkdir(parents=True, exist_ok=True)
    embed = CACHE / "runtime.zip"
    if not embed.exists():
        with urllib.request.urlopen(PYTHON, timeout=60) as response:
            payload = response.read()
        if hashlib.sha256(payload).hexdigest() != DIGEST:
            raise ValueError("Неверная контрольная сумма загрузки CPython")
        embed.write_bytes(payload)
    if hashlib.sha256(embed.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("Проверьте build/downloads/runtime.zip")
    with ZipFile(embed) as archive:
        archive.extractall(dest)
    (dest / "python312._pth").write_text(
        "python312.zip\n.\n../project\npackages\n", encoding="ascii"
    )
    lock = HERE / "requirements.lock"
    hashes = {
        line.split("sha256:")[1] for line in lock.read_text().splitlines() if line
    }
    wheels = CACHE / "wheels"

    def known():
        return {
            hashlib.sha256(w.read_bytes()).hexdigest(): w for w in wheels.glob("*.whl")
        }

    if not hashes.issubset(known()):
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "download",
                "--only-binary=:all:",
                "--platform",
                "win_amd64",
                "--python-version",
                "3.12",
                "--abi",
                "cp312",
                "--implementation",
                "cp",
                "--no-deps",
                "--require-hashes",
                "-r",
                str(lock),
                "-d",
                str(wheels),
            ],
            check=True,
        )
    local = known()
    for digest in sorted(hashes):
        wheel = local[digest]
        with ZipFile(wheel) as archive:
            for name in archive.namelist():
                if name.endswith("/"):
                    continue
                if wheel.name.startswith("pywin32-") and "dist-info/" not in name:
                    if name in WIN32:
                        (dest / Path(name).name).write_bytes(archive.read(name))
                elif (
                    ".data/" not in name
                    and "/tests/" not in name
                    and "/test/" not in name
                ):
                    archive.extract(name, dest / "packages")


def package(root):
    project = root / "project"
    project.mkdir(parents=True)
    runtime(root / "runtime")
    for filename in [
        "app.py",
        "analytics.py",
        "backups.py",
        "demo.py",
        "domain.py",
        "inventory.py",
        "recover.py",
        "reports.py",
        "storage.py",
        "README.md",
        "requirements.txt",
        "pytest.ini",
        "start.bat",
    ]:
        shutil.copyfile(REPO / filename, project / filename)
    for folder in ("examples", "templates", "static", "tests"):
        shutil.copytree(
            REPO / folder,
            project / folder,
            ignore=shutil.ignore_patterns(
                "__pycache__",
                "*.pyc",
                ".pytest_cache",
                ".env",
                "*.sqlite*",
                "*.key",
                "*.bak",
            ),
        )
    for name in ("NORMAL.bat", "START.bat", "launch.py"):
        shutil.copyfile(HERE / name, root / name)
    shutil.copyfile(REPO / "web/Energy-Demo.html", root / "Energy-Demo.html")
    (root / "README.txt").write_text(
        (HERE / "README.txt").read_text(encoding="utf-8"),
        encoding="utf-8-sig",
        newline="\r\n",
    )
    output = BUILD / "Energy-Windows-x64.zip"
    with ZipFile(output, "w", ZIP_DEFLATED, compresslevel=7) as z:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                z.write(path, path.relative_to(root.parent))
    with ZipFile(output) as z:
        if z.testzip() is not None:
            raise ValueError("Ошибка проверки ZIP")
    print(output)


if __name__ == "__main__":
    BUILD.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        package(Path(tmp) / "Energy")
