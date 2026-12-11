from contextlib import asynccontextmanager
from datetime import datetime, timezone
import inspect
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

ROOT_DIR = str(Path(__file__).resolve().parents[2])
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from src.core.db import DB_SNAPSHOT_VERSION
from src.core.quotes import TRIGRAM_DB_PATH, verify_quote
from src.mcp_server.server import mcp as mcp_server
from src.verify_api.quota import (
    DAILY_LIMIT,
    check_and_consume,
    validate_web_code,
    verify_and_consume_api_key,
)


def _build_mcp_http_app():
    kwargs: dict[str, Any] = {"streamable_http_path": "/mcp"}
    sig = inspect.signature(mcp_server.streamable_http_app).parameters
    if "host" in sig:
        kwargs["host"] = "0.0.0.0"
    if "transport_security" in sig:
        try:
            from mcp.server.transport_security import TransportSecuritySettings
            kwargs["transport_security"] = TransportSecuritySettings(enable_dns_rebinding_protection=False)
        except Exception:
            pass
    return mcp_server.streamable_http_app(**kwargs)


mcp_http_app = _build_mcp_http_app()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with mcp_server.session_manager.run():
        yield


class MCPAuthMiddleware:
    """纯 ASGI 鉴权与计次中间件：仅拦截 /mcp 路径，不缓冲流式响应。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith("/mcp"):
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        auth_val = headers.get("authorization", "")
        raw_key = auth_val[7:].strip() if auth_val.lower().startswith("bearer ") else headers.get("x-api-key", "").strip()

        method = scope.get("method", "GET").upper()
        body_chunks: list[bytes] = []
        req_id = None

        if method == "POST":
            while True:
                message = await receive()
                if message["type"] == "http.request":
                    chunk = message.get("body", b"")
                    if chunk:
                        body_chunks.append(chunk)
                    if not message.get("more_body", False):
                        break
                elif message["type"] == "http.disconnect":
                    return

            full_body = b"".join(body_chunks)
            tool_calls: list[dict[str, Any]] = []
            rpc_method = "unknown"

            if full_body:
                try:
                    payload = json.loads(full_body.decode("utf-8"))
                    items = payload if isinstance(payload, list) else [payload]
                    if items and isinstance(items[0], dict):
                        req_id = items[0].get("id")
                        rpc_method = str(items[0].get("method", "unknown"))
                    tool_calls = [
                        it for it in items
                        if isinstance(it, dict) and it.get("method") == "tools/call"
                    ]
                except Exception:
                    rpc_method = "invalid_json"

            if tool_calls:
                for tc in tool_calls:
                    tool_name = str((tc.get("params") or {}).get("name", ""))
                    auth_res = verify_and_consume_api_key(
                        raw_key, consume=True, rpc_method="tools/call", tool_name=tool_name
                    )
                    if not auth_res["allowed"]:
                        resp = JSONResponse(
                            status_code=auth_res["code"],
                            content={
                                "jsonrpc": "2.0",
                                "id": tc.get("id", req_id),
                                "error": {"code": -32001, "message": auth_res["reason"]},
                            },
                        )
                        await resp(scope, receive, send)
                        return
            else:
                auth_res = verify_and_consume_api_key(raw_key, consume=False, rpc_method=rpc_method)
                if not auth_res["allowed"]:
                    resp = JSONResponse(
                        status_code=auth_res["code"],
                        content={
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32001, "message": auth_res["reason"]},
                        },
                    )
                    await resp(scope, receive, send)
                    return

            body_sent = False

            async def replay_receive():
                nonlocal body_sent
                if not body_sent:
                    body_sent = True
                    return {"type": "http.request", "body": full_body, "more_body": False}
                return await receive()

            await self.app(scope, replay_receive, send)
            return

        auth_res = verify_and_consume_api_key(raw_key, consume=False, rpc_method=method)
        if not auth_res["allowed"]:
            resp = JSONResponse(
                status_code=auth_res["code"],
                content={"error": "Unauthorized", "message": auth_res["reason"]},
            )
            await resp(scope, receive, send)
            return

        await self.app(scope, receive, send)


try:
    MAX_BODY_BYTES = int(os.getenv("WENWEN_MAX_BODY_BYTES", "262144"))
except ValueError:
    MAX_BODY_BYTES = 262144


class BodyLimitMiddleware:
    """拒绝超过上限的 POST 请求体，避免长文拖垮查询。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and scope.get("method", "").upper() == "POST":
            headers = {
                k.decode("latin1").lower(): v.decode("latin1")
                for k, v in scope.get("headers", [])
            }
            content_length = headers.get("content-length", "")
            if content_length.isdigit() and int(content_length) > MAX_BODY_BYTES:
                resp = JSONResponse(
                    status_code=413,
                    content={
                        "error": "Payload Too Large",
                        "message": f"请求体超过 {MAX_BODY_BYTES} 字节上限",
                    },
                )
                await resp(scope, receive, send)
                return
        await self.app(scope, receive, send)


app = FastAPI(title="问问有文化 - 古诗文引文核查器", lifespan=lifespan)
app.add_middleware(MCPAuthMiddleware)
# 最后添加的中间件位于最外层，确保超大请求在鉴权/解析之前被拒绝
app.add_middleware(BodyLimitMiddleware)


@app.exception_handler(RequestValidationError)
async def request_validation_handler(_request: Request, exc: RequestValidationError):
    """校验失败时不回显整段输入，避免大响应与内容泄露。"""
    errors = [
        {k: v for k, v in err.items() if k not in ("input", "ctx", "url")}
        for err in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"error": "Validation Error", "detail": errors})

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
MAX_QUOTES_PER_REQUEST = 20


class VerifyRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


@app.get("/", response_class=HTMLResponse)
def index():
    html_path = Path(__file__).parent / "index.html"
    return html_path.read_text(encoding="utf-8")


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    """轻量健康检查：只查进程与关键文件，不查询大库。"""
    return {
        "status": "ok",
        "snapshot": DB_SNAPSHOT_VERSION,
        "trigram_ready": TRIGRAM_DB_PATH.exists(),
        "time": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/config")
def public_config() -> dict[str, Any]:
    """公开的前端配置：购买入口与免费额度。"""
    return {
        "buy_url": os.getenv("WENWEN_BUY_URL", ""),
        "buy_qr_url": os.getenv("WENWEN_BUY_QR_URL", ""),
        "free_daily_limit": DAILY_LIMIT,
    }


@app.post("/api/verify")
def verify_article(req: VerifyRequest, request: Request = None) -> dict[str, Any]:
    quota_info = None
    if request is not None:
        auth_header = (request.headers.get("Authorization") or "").strip()
        bearer_key = (
            auth_header[7:].strip()
            if auth_header.lower().startswith("bearer ")
            else (request.headers.get("X-API-Key") or "").strip()
        )
        if bearer_key:
            key_res = verify_and_consume_api_key(
                bearer_key, consume=True, rpc_method="rest_api", tool_name="/api/verify"
            )
            if not key_res["allowed"]:
                raise HTTPException(status_code=key_res["code"], detail=key_res["reason"])
            quota_info = {
                "allowed": True,
                "auth_type": "api_key",
                "owner": key_res["owner"],
                "daily_used": key_res["daily_used"],
                "daily_limit": key_res["daily_limit"],
                "total_used": key_res["total_used"],
                "total_quota": key_res["total_quota"],
            }
        else:
            valid_codes = {
                c.strip().upper()
                for c in os.getenv("WENWEN_UNLOCK_CODES", "").split(",")
                if c.strip()
            }
            unlock_code = (request.headers.get("X-Unlock-Code") or "").strip()
            web_code = validate_web_code(unlock_code, record_usage=True) if unlock_code else {"allowed": False}
            if unlock_code and (unlock_code.upper() in valid_codes or web_code.get("allowed")):
                quota_info = {
                    "allowed": True,
                    "unlocked": True,
                    "auth_type": "web_code",
                    "code_owner": web_code.get("owner"),
                    "remaining": 999,
                    "limit": 999,
                }
            else:
                quota_info = check_and_consume(request)
                if unlock_code:
                    quota_info["invalid_code"] = True
                if not quota_info["allowed"]:
                    raise HTTPException(
                        status_code=429,
                        detail=(
                            f"今日免费核查额度（{quota_info['limit']}次）已用完。"
                            "可点击右下角「💳 购买/升级」获取月卡，或明日 0 点后再试。"
                        ),
                    )

    t0 = time.perf_counter()
    text = (req.text or "").strip()
    if not text:
        return {"status": "error", "message": "请粘贴需要核查的文案内容"}

    extracted: list[tuple[str, str | None]] = []
    seen_quotes = set()

    for m in _QUOTE_PATTERN.finditer(text):
        if len(extracted) >= MAX_QUOTES_PER_REQUEST:
            break
        quote = next((m.group(k) for k in ("q1", "q2", "q3", "q4", "q5", "q6") if m.group(k)), "").strip()
        if not quote or quote in seen_quotes:
            continue
        seen_quotes.add(quote)
        author = m.group("author")
        if author in _STOP_AUTHORS:
            author = None
        extracted.append((quote, author))

    if not extracted and len(text) <= 80:
        pm = re.match(
            r"^(?P<author>[\u4e00-\u9fa5]{2,4}?)(?:的诗句|的词句|的名句|的诗|的词|写过|写道|曾说|说过|说|云|的)[，,：:\s]*",
            text,
        )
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


@app.get("/api/quota")
def api_quota(request: Request) -> dict[str, Any]:
    """查询 API Key 剩余额度，不扣次。"""
    auth_header = (request.headers.get("Authorization") or "").strip()
    raw_key = (
        auth_header[7:].strip()
        if auth_header.lower().startswith("bearer ")
        else (request.headers.get("X-API-Key") or "").strip()
    )
    if not raw_key:
        raise HTTPException(status_code=401, detail="缺少 Bearer API Key 或 X-API-Key")

    res = verify_and_consume_api_key(raw_key, consume=False, rpc_method="rest_quota")
    if not res["allowed"]:
        raise HTTPException(status_code=res["code"], detail=res["reason"])

    total_quota = res["total_quota"]
    return {
        "owner": res["owner"],
        "daily_used": res["daily_used"],
        "daily_limit": res["daily_limit"],
        "total_used": res["total_used"],
        "total_quota": total_quota,
        "remaining_total": None if total_quota < 0 else max(0, total_quota - res["total_used"]),
    }


# 挂载 Remote MCP Streamable HTTP 端点
app.mount("/", mcp_http_app)
