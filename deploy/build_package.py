"""Build a zip of the site to upload to Namecheap (cPanel) shared hosting.

    python deploy/build_package.py               # code only
    python deploy/build_package.py --with-media  # also the uploaded photos in media/

The zip holds one folder, wanzam/, with env-template.txt (fresh SECRET_KEY). On the first install,
rename it to .env and fill in the CHANGE values; updates never touch your .env.
Your local .env, database, virtualenv and test outputs are never included.
"""
import argparse
import secrets
import string
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOP = "wanzam"
SKIP_DIRS = {".venv", "venv", ".git", "__pycache__", "staticfiles", "sent_emails", "sent_sms", "dist", "logs",
             ".claude", ".vscode", ".idea", "node_modules", ".pytest_cache", "media"}
SKIP_FILES = {".env", "db.sqlite3", "db.sqlite3-journal", ".DS_Store"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".log", ".sqlite3"}


def secret_key():
    chars = string.ascii_letters + string.digits + "!@#%^&*(-_=+)"
    return "".join(secrets.choice(chars) for _ in range(60))


def project_files(with_media):
    for path in sorted(ROOT.rglob("*")):
        rel = path.relative_to(ROOT)
        parts = rel.parts
        if path.is_dir():
            continue
        if parts[0] == "media":
            if with_media and "__pycache__" not in parts:
                yield path, rel
            continue
        if any(p in SKIP_DIRS for p in parts[:-1]) or path.name in SKIP_FILES or path.suffix in SKIP_SUFFIXES:
            continue
        yield path, rel


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--with-media", action="store_true", help="include uploaded photos from media/")
    args = parser.parse_args()

    out_dir = ROOT / "dist"
    out_dir.mkdir(exist_ok=True)
    out = out_dir / f"wanzam-namecheap-{datetime.now():%Y%m%d-%H%M}.zip"
    env = (ROOT / "deploy" / "env.namecheap").read_text(encoding="utf-8").replace("__SECRET_KEY__", secret_key())
    env = env.replace("\r\n", "\n")

    count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, rel in project_files(args.with_media):
            if path.suffix == ".sh":  # Linux line endings, or bash on the server can't run it
                zf.writestr(f"{TOP}/{rel.as_posix()}", path.read_bytes().replace(b"\r\n", b"\n"))
            else:
                zf.write(path, f"{TOP}/{rel.as_posix()}")
            count += 1
        zf.writestr(f"{TOP}/env-template.txt", env)  # becomes .env on the first install only
        for folder in ("media", "logs"):
            zf.writestr(f"{TOP}/{folder}/.keep", "")

    size = out.stat().st_size / 1024 / 1024
    print(f"Built {out} ({count} files, {size:.1f} MB)")
    print("Next: follow DEPLOY-NAMECHEAP.md (upload, extract in your home folder, first time: rename env-template.txt to .env and fill it in).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
