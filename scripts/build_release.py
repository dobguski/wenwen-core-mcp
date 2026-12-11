#!/usr/bin/env python3
"""构建受控生产发布包（tar.gz + sha256 + RELEASE_MANIFEST.json），取代裸 scp。

用法：
    python scripts/build_release.py
    python scripts/build_release.py --out-dir dist --allow-dirty
"""
import argparse
import hashlib
import io
import json
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]

INCLUDE_PATHS = [
    "src",
    "scripts",
    "deploy",
    "config/.env.example",
    "requirements.txt",
    "pyproject.toml",
    "PRIVACY.md",
    "TERMS.md",
    "LICENSE",
    "NOTICE",
    "README.md",
]

EXCLUDED_PARTS = {"__pycache__", ".pytest_cache", ".venv", ".git", "_过程资产", "data", "dist"}
EXCLUDED_FILES = {".env", "privacy_denylist.txt"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".db", ".sqlite", ".sqlite3", ".sqlite-wal", ".sqlite-shm", ".log"}


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True)


def _git_short_sha(repo: Path) -> str:
    res = _run(["git", "rev-parse", "--short", "HEAD"], repo)
    return res.stdout.strip() if res.returncode == 0 and res.stdout.strip() else "nogit"


def _git_is_dirty(repo: Path) -> bool:
    res = _run(["git", "status", "--porcelain"], repo)
    return res.returncode != 0 or bool(res.stdout.strip())


def _should_exclude(rel_path: Path) -> bool:
    if any(part in EXCLUDED_PARTS for part in rel_path.parts):
        return True
    if rel_path.name in EXCLUDED_FILES:
        return True
    if rel_path.suffix.lower() in EXCLUDED_SUFFIXES:
        return True
    return False


def _collect_files(repo: Path) -> list[Path]:
    files: list[Path] = []
    for item in INCLUDE_PATHS:
        target = repo / item
        if not target.exists():
            continue
        if target.is_file():
            rel = target.relative_to(repo)
            if not _should_exclude(rel):
                files.append(rel)
        elif target.is_dir():
            for child in sorted(target.rglob("*")):
                if child.is_file():
                    rel = child.relative_to(repo)
                    if not _should_exclude(rel):
                        files.append(rel)
    return sorted(set(files))


def _run_preflight(repo: Path, allow_dirty: bool, skip_tests: bool) -> None:
    if not allow_dirty and _git_is_dirty(repo):
        raise SystemExit("FAIL: 工作区存在未提交改动，请先提交后再打包（本地干跑可加 --allow-dirty）。")

    priv = _run([sys.executable, str(repo / "scripts" / "privacy_check.py"), "--repo", str(repo)], repo)
    if priv.returncode != 0:
        raise SystemExit(f"FAIL: 隐私检查未通过:\n{priv.stdout}\n{priv.stderr}")

    if not skip_tests:
        test_res = _run([sys.executable, str(repo / "tests" / "test_commercial_mvp.py")], repo)
        if test_res.returncode != 0:
            raise SystemExit(f"FAIL: 商业闭环单测未通过:\n{test_res.stdout}\n{test_res.stderr}")

    py_files = [str(repo / p) for p in _collect_files(repo) if p.suffix == ".py"]
    comp = _run([sys.executable, "-m", "py_compile", *py_files], repo)
    if comp.returncode != 0:
        raise SystemExit(f"FAIL: py_compile 失败:\n{comp.stderr}")


def build_release(repo: Path, out_dir: Path, allow_dirty: bool = False, skip_tests: bool = False) -> tuple[Path, Path]:
    _run_preflight(repo, allow_dirty=allow_dirty, skip_tests=skip_tests)

    sha = _git_short_sha(repo)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    release_id = f"wenwen-{stamp}-{sha}"
    out_dir.mkdir(parents=True, exist_ok=True)
    tar_path = out_dir / f"{release_id}.tar.gz"
    sha_path = out_dir / f"{release_id}.tar.gz.sha256"

    rel_files = _collect_files(repo)
    file_hashes: dict[str, str] = {}
    for rel in rel_files:
        file_hashes[rel.as_posix()] = hashlib.sha256((repo / rel).read_bytes()).hexdigest()

    manifest = {
        "release_id": release_id,
        "git_sha": sha,
        "dirty_build": _git_is_dirty(repo),
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "file_count": len(rel_files),
        "files_sha256": file_hashes,
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

    with tarfile.open(tar_path, "w:gz") as tf:
        for rel in rel_files:
            tf.add(repo / rel, arcname=rel.as_posix())
        info = tarfile.TarInfo(name="RELEASE_MANIFEST.json")
        info.size = len(manifest_bytes)
        info.mtime = int(datetime.now(timezone.utc).timestamp())
        tf.addfile(info, io.BytesIO(manifest_bytes))

    digest = hashlib.sha256(tar_path.read_bytes()).hexdigest()
    sha_path.write_text(f"{digest}  {tar_path.name}\n", encoding="utf-8")
    return tar_path, sha_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default="dist", help="输出目录（默认 dist，已被 .gitignore 忽略）")
    parser.add_argument("--allow-dirty", action="store_true", help="允许脏工作区本地试打")
    parser.add_argument("--skip-tests", action="store_true", help="跳过单测（仅调试用）")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = ROOT_DIR / out_dir

    tar_path, sha_path = build_release(
        ROOT_DIR,
        out_dir=out_dir,
        allow_dirty=args.allow_dirty,
        skip_tests=args.skip_tests,
    )
    print(f"RELEASE_OK: {tar_path}")
    print(f"SHA256_OK : {sha_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
