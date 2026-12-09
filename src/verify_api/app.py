import os
from fastapi import HTTPException, Request
from .quota import check_and_consume
import re
import sys
import time
from pathlib import Path
from typing import Any
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

ROOT_DIR = str(Path(__file__).resolve().parents[2])
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from src.core.quotes import verify_quote

app = FastAPI(title="问问有文化 - 古诗文引文核查器")

# 支持中英文双引号、单引号、直角引号的成对匹配
_QUOTE_PATTERN = re.compile(
    r"(?:(?P<author>[\u4e00-\u9fa5]{2,4}?)(?:曾说|说过|说|写过|写道|云|诗云|词云|曾写|的《[^》]+》中写道|的))?"
    r"(?:"
    r"“(?P<q1>[^”]{4,80})”|"
    r"‘(?P<q2>[^’]{4,80})’|"
    r"「(?P<q3>[^」]{4,80})」|"
    r"『(?P<q4>[^』]{4,80})』|"
    r"\"(?P<q5>[^\"]{4,80})\"|"
    r"'(?P<q6>[^']{4,80})'"
    r")"
)

_STOP_AUTHORS = {"有人", "古人", "俗话", "成语", "诗句", "名言", "曾经", "写道", "其中", "所谓"}


class VerifyRequest(BaseModel):
    text: str


@app.get("/", response_class=HTMLResponse)
def index():
    html_path = Path(__file__).parent / "index.html"
    return html_path.read_text(encoding="utf-8")


@app.post("/api/verify")
def verify_article(req: VerifyRequest, request: Request = None) -> dict[str, Any]:
    quota_info = None
    if request is not None:
        valid_codes = {c.strip().upper() for c in os.getenv("WENWEN_UNLOCK_CODES", "WENWEN2026,AEYOOMEVIP").split(",") if c.strip()}
        unlock_code = (request.headers.get("X-Unlock-Code") or "").strip().upper()
        if unlock_code and unlock_code in valid_codes:
            quota_info = {"allowed": True, "unlocked": True, "remaining": 999, "limit": 999}
        else:
            quota_info = check_and_consume(request)
            if unlock_code:
                quota_info["invalid_code"] = True
            if not quota_info["allowed"]:
                raise HTTPException(status_code=429, detail=f"今日免费核查额度（{quota_info['limit']}次）已用完，请点击右下角「🔑 口令解锁」或明日 0 点再试。")
    t0 = time.perf_counter()
    text = (req.text or "").strip()
    if not text:
        return {"status": "error", "message": "请粘贴需要核查的文案内容"}

    extracted: list[tuple[str, str | None]] = []
    seen_quotes = set()

    for m in _QUOTE_PATTERN.finditer(text):
        quote = next((m.group(k) for k in ("q1", "q2", "q3", "q4", "q5", "q6") if m.group(k)), "").strip()
        if not quote or quote in seen_quotes:
            continue
        seen_quotes.add(quote)
        author = m.group("author")
        if author in _STOP_AUTHORS:
            author = None
        extracted.append((quote, author))

    # 兜底：若未检测到任何引号且输入较短，直接当作单条引文核查
    if not extracted and len(text) <= 80:
        pm = re.match(r"^(?P<author>[\u4e00-\u9fa5]{2,4}?)(?:的诗句|的词句|的名句|的诗|的词|写过|写道|曾说|说过|说|云|的)[，,：:\s]*", text)
        author = pm.group("author") if pm and pm.group("author") not in _STOP_AUTHORS else None
        clean_q = text[pm.end():].strip() if pm else text
        if clean_q:
            extracted.append((clean_q, author))

    results = []
    stats = {"total": 0, "exact": 0, "fuzzy_diff": 0, "author_mismatch": 0, "not_found": 0}

    for quote, author in extracted:
        res = verify_quote(quote=quote, claimed_author=author, top_k=2)
        m_type = res["data"].get("match_type", "not_found") if res["status"] != "error" else "not_found"

        stats["total"] += 1
        if m_type in stats:
            stats[m_type] += 1

        results.append({
            "input_quote": quote,
            "claimed_author": author,
            "match_type": m_type,
            "best_match": res["data"].get("best_match"),
            "locators": res.get("locators", [])[:2],
            "warnings": res.get("coverage_warning", []),
            "latency_ms": res["meta"]["latency_ms"],
        })

    return {
        "status": "ok",
        "stats": stats,
        "items": results,
        "quota": quota_info,
        "total_latency_ms": round((time.perf_counter() - t0) * 1000, 1),
    }