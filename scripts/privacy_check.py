#!/usr/bin/env python3
"""公开仓库隐私红线检查。

用法：
    python scripts/privacy_check.py
    python scripts/privacy_check.py --history
    python scripts/privacy_check.py --repo /path/to/repo

检查：
1. `config/privacy_denylist.txt` 中的字面量（该文件已被 .gitignore 排除）；
2. 形如 `ww_live_` / `ww_web_` + 16 位以上十六进制的真实密钥/口令；
3. 被 Git 跟踪的数据库文件（*.db / *.sqlite / *.sqlite3）；
4. 可选：`--history` 用 `git log -S` 扫描 Git 历史。

退出码：0 干净；1 有命中；2 检查未能完成（fail-closed）。
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

GENERIC_PATTERNS = [
    ("live_api_key", re.compile(r"ww_live_[0-9a-fA-F]{16,}")),
    ("web_unlock_code", re.compile(r"ww_web_[0-9a-fA-F]{16,}")),
]
DB_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".sqlite-wal", ".sqlite-shm"}


def git_candidate_files(repo: Path) -> list[str]:
    """返回已跟踪 + 未跟踪但未被忽略的文件（NUL 分隔，兼容中文路径）。"""
    cmd = [
        "git", "-C", str(repo), "-c", "core.quotePath=false",
        "ls-files", "--cached", "--others", "--exclude-standard", "-z",
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(f"无法读取 Git 文件列表: {exc}") from exc
    return [p for p in out.decode("utf-8", "replace").split("\0") if p]


def load_denylist(repo: Path) -> list[str]:
    path = repo / "config" / "privacy_denylist.txt"
    if not path.exists():
        return []
    entries: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        value = line.strip()
        if value and not value.startswith("#"):
            entries.append(value)
    return entries


def scan(repo: Path, deny: list[str]) -> list[tuple[str, int, str]]:
    findings: list[tuple[str, int, str]] = []

    for rel in git_candidate_files(repo):
        if Path(rel).suffix.lower() in DB_SUFFIXES:
            findings.append((rel, 0, "数据库文件被 Git 跟踪"))
            continue

        path = repo / rel
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:4096]:
            continue  # 二进制文件

        text = data.decode("utf-8", "ignore")
        for lineno, line in enumerate(text.splitlines(), 1):
            for entry in deny:
                if entry in line:
                    masked = entry[:4] + "***" if len(entry) > 4 else "***"
                    findings.append((rel, lineno, f"命中 deny-list: {masked}"))
            for label, pattern in GENERIC_PATTERNS:
                if pattern.search(line):
                    findings.append((rel, lineno, f"命中通用规则: {label}"))
    return findings


def scan_history(repo: Path, deny: list[str]) -> list[tuple[str, int, str]]:
    findings: list[tuple[str, int, str]] = []
    for entry in deny:
        cmd = [
            "git", "-C", str(repo), "-c", "core.quotePath=false",
            "log", "--all", "--oneline", "-S", entry,
        ]
        try:
            out = subprocess.run(cmd, capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError) as exc:
            raise RuntimeError(f"无法扫描 Git 历史: {exc}") from exc
        if out.decode("utf-8", "replace").strip():
            masked = entry[:4] + "***" if len(entry) > 4 else "***"
            findings.append(("GIT_HISTORY", 0, f"历史命中: {masked}"))

    # 通用规则也扫历史，避免只依赖本地 denylist
    for label, pattern in GENERIC_PATTERNS:
        cmd = [
            "git", "-C", str(repo), "-c", "core.quotePath=false",
            "log", "--all", "--oneline", "-G", pattern.pattern,
        ]
        try:
            out = subprocess.run(cmd, capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError) as exc:
            raise RuntimeError(f"无法扫描 Git 历史（{label}）: {exc}") from exc
        if out.decode("utf-8", "replace").strip():
            findings.append(("GIT_HISTORY", 0, f"历史命中通用规则: {label}"))
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", help="仓库根目录，默认当前目录")
    parser.add_argument("--history", action="store_true", help="同时扫描 Git 历史（-S）")
    args = parser.parse_args()

    repo = Path(args.repo).resolve()
    deny = load_denylist(repo)
    if not deny:
        print("WARN: 未找到 config/privacy_denylist.txt，仅执行通用规则。", file=sys.stderr)

    try:
        findings = scan(repo, deny)
        if args.history:
            findings += scan_history(repo, deny)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        print("FAIL: 隐私检查未能完成，按失败处理（fail-closed）。")
        return 2

    if findings:
        for rel, lineno, message in findings:
            print(f"{rel}:{lineno}: {message}")
        print(f"\nFAIL: 共 {len(findings)} 处命中，禁止提交或公开。")
        return 1
    print("CLEAN: 未发现隐私红线命中。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
