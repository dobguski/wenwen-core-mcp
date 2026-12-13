#!/usr/bin/env python3
"""Stage 3 数据反哺脚本：基于脱敏审计日志与回归/未命中事件生成周度治理工单与回归用例草稿。

隐私红线：
- 绝不读取或存储用户提交的完整正文；
- 仅聚合 mcp_audit_log 中的工具分布/错误/回补统计，以及脱敏后的短引文未命中记录（<=40 字符）。

用法：
    python scripts/export_not_found_ledger.py --quota-db data/quota.db --out-dir reports/governance
    python scripts/export_not_found_ledger.py --quota-db data/quota.db --events-jsonl data/anonymized_misses.jsonl --days 7
"""
import argparse
import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

MAX_SNIPPET_LEN = 40


def _sanitize_snippet(text: str) -> str:
    cleaned = " ".join((text or "").strip().split())
    if len(cleaned) > MAX_SNIPPET_LEN:
        return cleaned[:MAX_SNIPPET_LEN] + "…"
    return cleaned


def collect_audit_stats(quota_db: Path, days: int = 7) -> dict[str, Any]:
    """从 quota.db 汇总近 N 天脱敏工具调用、异常回补与 429 配额压力。"""
    if not quota_db.exists():
        return {
            "exists": False,
            "total_events": 0,
            "by_tool": {},
            "by_status": {},
            "refunded_count": 0,
            "quota_exceeded_count": 0,
        }

    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with closing(sqlite3.connect(str(quota_db), timeout=5.0)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON;")
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "mcp_audit_log" not in tables:
            return {
                "exists": True,
                "total_events": 0,
                "by_tool": {},
                "by_status": {},
                "refunded_count": 0,
                "quota_exceeded_count": 0,
            }

        rows = conn.execute(
            "SELECT rpc_method, COALESCE(tool_name, '(none)') AS tool_name, status "
            "FROM mcp_audit_log WHERE ts >= ?",
            (cutoff,),
        ).fetchall()

    by_tool: Counter[str] = Counter()
    by_status: Counter[str] = Counter()
    refunded = 0
    exceeded = 0
    for r in rows:
        by_tool[r["tool_name"]] += 1
        st = r["status"]
        by_status[st] += 1
        if st.startswith("refunded"):
            refunded += 1
        if st.startswith("quota_exceeded"):
            exceeded += 1

    return {
        "exists": True,
        "total_events": len(rows),
        "by_tool": dict(by_tool.most_common()),
        "by_status": dict(by_status.most_common()),
        "refunded_count": refunded,
        "quota_exceeded_count": exceeded,
    }


def collect_miss_events(events_jsonl: Path | None) -> list[dict[str, Any]]:
    """读取脱敏未命中/错配 JSONL（每行仅保留短句/match_type/声称作者/归类，剥离任何长正文）。"""
    if not events_jsonl or not events_jsonl.exists():
        return []

    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for line in events_jsonl.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        match_type = str(obj.get("match_type") or "not_found")
        if match_type not in ("not_found", "fuzzy_diff", "author_mismatch"):
            continue
        quote_short = _sanitize_snippet(str(obj.get("quote") or obj.get("input_quote") or ""))
        if not quote_short:
            continue
        claimed_author = _sanitize_snippet(str(obj.get("claimed_author") or ""))[:12]
        bucket = _classify_governance_bucket(match_type, obj)
        key = (match_type, quote_short, claimed_author)
        if key not in grouped:
            grouped[key] = {
                "match_type": match_type,
                "quote": quote_short,
                "claimed_author": claimed_author or None,
                "bucket": bucket,
                "hits": 0,
            }
        grouped[key]["hits"] += int(obj.get("hits", 1) or 1)

    return sorted(grouped.values(), key=lambda x: (-x["hits"], x["match_type"], x["quote"]))


def _classify_governance_bucket(match_type: str, raw: dict[str, Any]) -> str:
    if match_type == "author_mismatch":
        return "author_or_anthology_check"
    if match_type == "fuzzy_diff":
        return "variant_text_candidate"
    if raw.get("tool") == "verify_classic_quote":
        return "missing_classics_corpus"
    return "missing_poetry_or_pseudo_quote"


def generate_governance_artifacts(
    *,
    quota_db: Path,
    events_jsonl: Path | None,
    out_dir: Path,
    days: int = 7,
    top_n: int = 30,
) -> tuple[Path, Path]:
    """生成周度治理工单 Markdown 与回归测试草稿 JSON。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    audit = collect_audit_stats(quota_db, days=days)
    misses = collect_miss_events(events_jsonl)

    bucket_counts: defaultdict[str, int] = defaultdict(int)
    for m in misses:
        bucket_counts[m["bucket"]] += m["hits"]

    md_lines = [
        f"# 问问有文化 · 周度数据治理与反哺工单（{stamp}）",
        "",
        f"> 统计窗口：近 {days} 天 | 生成时间（UTC）：{datetime.now(timezone.utc).isoformat()}",
        "> 隐私口径：本报告仅基于脱敏工具审计计数与短引文聚合（≤40字），不含任何用户完整稿件正文。",
        "",
        "## 一、工具调用与稳定性分布（`mcp_audit_log`）",
        "",
        f"- 审计事件总数：**{audit['total_events']}**",
        f"- 异常自动回补次数：**{audit['refunded_count']}**",
        f"- 配额耗尽（429）次数：**{audit['quota_exceeded_count']}**",
        "",
        "| 工具名 | 调用次数 |",
        "|---|---:|",
    ]
    if audit["by_tool"]:
        for tool_name, cnt in audit["by_tool"].items():
            md_lines.append(f"| `{tool_name}` | {cnt} |")
    else:
        md_lines.append("| *(窗口内暂无调用记录)* | 0 |")

    md_lines.extend(
        [
            "",
            "## 二、未命中 / 异文 / 错配聚合工单（Top 优先治理）",
            "",
            "| 治理分桶 | 累计命中 | 建议基座动作 |",
            "|---|---:|---|",
        ]
    )
    bucket_advice = {
        "missing_poetry_or_pseudo_quote": "核查是否为漏收古诗文（补录 `core_registry`）或网络伪作（固化进回归反例）",
        "missing_classics_corpus": "评估纳入 `wenwen_classics_mart.db` 公版典籍扩展排期",
        "variant_text_candidate": "复核通行本 vs 异文版本，必要时写入异文表/回归集",
        "author_or_anthology_check": "排查选集/总集收录污染，确认 `doc_layer='single_work'` 排序优先",
    }
    if bucket_counts:
        for b, cnt in sorted(bucket_counts.items(), key=lambda x: -x[1]):
            md_lines.append(f"| `{b}` | {cnt} | {bucket_advice.get(b, '人工复核')} |")
    else:
        md_lines.append("| *(本次未输入未命中事件日志)* | 0 | 保持观察 |")

    md_lines.extend(
        [
            "",
            "### Top 候选明细",
            "",
            "| 频次 | 判定 | 短句（≤40字） | 声称作者 | 分桶 |",
            "|---:|---|---|---|---|",
        ]
    )
    for item in misses[:top_n]:
        md_lines.append(
            f"| {item['hits']} | `{item['match_type']}` | {item['quote']} | {item['claimed_author'] or '-'} | `{item['bucket']}` |"
        )
    if not misses:
        md_lines.append("| 0 | - | *(无)* | - | - |")

    md_path = out_dir / f"not_found_governance_{stamp}.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    # 产出可直接审阅并合入 tests/test_regression_30.py 的回归用例草稿
    draft_cases = []
    for idx, item in enumerate(misses[:top_n], 1):
        draft_cases.append(
            {
                "case_id": f"G{idx:02d}",
                "category": item["bucket"],
                "quote": item["quote"],
                "claimed_author": item["claimed_author"],
                "observed_match_type": item["match_type"],
                "expected_match_type": "TODO_REVIEW",
                "hits": item["hits"],
            }
        )
    draft_payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "window_days": days,
        "audit_summary": audit,
        "draft_regression_cases": draft_cases,
    }
    json_path = out_dir / f"regression_draft_{stamp}.json"
    json_path.write_text(json.dumps(draft_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return md_path, json_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--quota-db",
        default=os.getenv("WENWEN_QUOTA_DB", str(ROOT_DIR / "data" / "quota.db")),
        help="quota.db 路径（只读读取）",
    )
    parser.add_argument("--events-jsonl", default="", help="可选脱敏未命中事件 JSONL 路径")
    parser.add_argument("--out-dir", default=str(ROOT_DIR / "reports" / "governance"), help="输出目录")
    parser.add_argument("--days", type=int, default=7, help="统计窗口天数（默认 7）")
    parser.add_argument("--top-n", type=int, default=30, help="导出前 N 条候选（默认 30）")
    args = parser.parse_args()

    md_path, json_path = generate_governance_artifacts(
        quota_db=Path(args.quota_db),
        events_jsonl=Path(args.events_jsonl) if args.events_jsonl else None,
        out_dir=Path(args.out_dir),
        days=args.days,
        top_n=args.top_n,
    )
    print(f"GOVERNANCE_MD  : {md_path}")
    print(f"REGRESSION_JSON: {json_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
