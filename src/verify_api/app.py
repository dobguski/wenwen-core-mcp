from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import html
import inspect
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

ROOT_DIR = str(Path(__file__).resolve().parents[2])
ALIPAY_QR_FILE = Path(__file__).resolve().parent / "assets" / "alipay_qr.jpg"
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from src.core.db import DB_SNAPSHOT_VERSION, POEMS_DB_PATH, WORKS_DB_PATH
from src.core.engine import get_default_engine, extract_quotes_from_text
from src.core.quotes import TRIGRAM_DB_PATH, verify_quote
from src.mcp_server.server import mcp as mcp_server
from src.verify_api import quota as quota_mod
from src.verify_api.quota import (
    DAILY_LIMIT,
    QUOTA_DB,
    WEB_CODE_DAILY_LIMIT,
    WEB_SESSION_TTL_SECONDS,
    check_and_consume,
    check_api_key_quota,
    get_client_ip,
    hash_api_key,
    init_db,
    issue_web_session_token,
    normalize_web_code,
    refund_api_key_batch,
    reserve_api_key_batch,
    validate_web_code,
    validate_web_code_by_hash,
    verify_and_consume_api_key,
    verify_web_session_token,
)

WEB_SESSION_COOKIE = "ww_web_session"
DEFAULT_BUY_URL = "https://afdian.com/a/wenwenMCP?tab=shop"
_FALLBACK_TOOL_NAMES = {
    "verify_quote",
    "search_works",
    "get_person_profile",
    "check_entity_ambiguity",
}

try:
    MAX_BODY_BYTES = int(os.getenv("WENWEN_MAX_BODY_BYTES", "262144"))
except ValueError:
    MAX_BODY_BYTES = 262144

try:
    ZI_MAX_BODY_BYTES = int(os.getenv("WENWEN_ZI_MAX_BODY_BYTES", str(3 * 1024 * 1024)))
except ValueError:
    ZI_MAX_BODY_BYTES = 3 * 1024 * 1024

try:
    WEB_RATE_LIMIT_PER_MIN = int(os.getenv("WENWEN_WEB_RATE_LIMIT_PER_MIN", "6"))
except ValueError:
    WEB_RATE_LIMIT_PER_MIN = 6

try:
    MCP_DISCOVERY_RATE_LIMIT_PER_MIN = int(os.getenv("WENWEN_MCP_DISCOVERY_RATE_LIMIT_PER_MIN", "30"))
except ValueError:
    MCP_DISCOVERY_RATE_LIMIT_PER_MIN = 30

_MCP_PUBLIC_DISCOVERY_METHODS = frozenset(
    {"initialize", "notifications/initialized", "tools/list", "ping"}
)


def _known_tool_names() -> set[str]:
    """动态从已注册的 MCPServer 读取工具白名单，避免与 server.py 漂移。"""
    tm = getattr(mcp_server, "_tool_manager", None)
    tools = getattr(tm, "_tools", None)
    if isinstance(tools, dict) and tools:
        return set(tools.keys())
    return set(_FALLBACK_TOOL_NAMES)


def _quota_headers(quota_res: dict[str, Any]) -> list[tuple[bytes, bytes]]:
    """构造标准额度响应头（字节形式，便于 ASGI 与 FastAPI 共用）。"""
    daily_used = quota_res.get("daily_used")
    daily_limit = quota_res.get("daily_limit")
    remaining_total = quota_res.get("remaining_total")
    if remaining_total is None and quota_res.get("total_quota", -1) >= 0:
        remaining_total = max(0, quota_res["total_quota"] - quota_res.get("total_used", 0))
    headers: list[tuple[bytes, bytes]] = []
    if daily_used is not None:
        headers.append((b"x-wenwen-quota-daily-used", str(daily_used).encode("latin1")))
    if daily_limit is not None:
        headers.append((b"x-wenwen-quota-daily-limit", str(daily_limit).encode("latin1")))
    if remaining_total is not None:
        headers.append((b"x-wenwen-quota-total-remaining", str(remaining_total).encode("latin1")))
    else:
        headers.append((b"x-wenwen-quota-total-remaining", b"unlimited"))
    return headers


def _count_mcp_payload_errors(raw_bytes: bytes) -> int:
    """从 JSON 或 SSE 响应体中检测 JSON-RPC error 或工具 isError:true 数量。"""
    if not raw_bytes:
        return 0
    text = raw_bytes.decode("utf-8", "ignore").strip()
    if not text:
        return 0

    candidates: list[str] = []
    if text.startswith("{") or text.startswith("["):
        candidates.append(text)
    else:
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload and payload != "[DONE]":
                    candidates.append(payload)

    errors = 0
    for chunk in candidates:
        try:
            obj = json.loads(chunk)
        except Exception:
            continue
        items = obj if isinstance(obj, list) else [obj]
        for item in items:
            if not isinstance(item, dict):
                continue
            if "error" in item and item["error"] is not None:
                errors += 1
                continue
            result = item.get("result")
            if isinstance(result, dict) and result.get("isError") is True:
                errors += 1
    return errors


class _SlidingWindowLimiter:
    """轻量进程内滑动窗口限频器（仅用于 Web 端点防脚本高频刷接口）。"""

    def __init__(self, max_requests: int, window_seconds: float = 60.0):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, key: str, max_override: int | None = None) -> bool:
        limit = self.max_requests if max_override is None else max_override
        if limit <= 0:
            return True
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            dq = self._buckets.get(key)
            if dq is None:
                dq = deque()
                self._buckets[key] = dq
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                return False
            dq.append(now)
            # 简单防内存膨胀：键数超过 4096 时清理空桶
            if len(self._buckets) > 4096:
                stale = [k for k, v in self._buckets.items() if not v or v[-1] <= cutoff]
                for k in stale:
                    del self._buckets[k]
            return True

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


WEB_RATE_LIMITER = _SlidingWindowLimiter(max_requests=WEB_RATE_LIMIT_PER_MIN, window_seconds=60.0)
MCP_DISCOVERY_RATE_LIMITER = _SlidingWindowLimiter(
    max_requests=MCP_DISCOVERY_RATE_LIMIT_PER_MIN, window_seconds=60.0
)


def _build_mcp_http_app():
    kwargs: dict[str, Any] = {"streamable_http_path": "/mcp"}
    sig = inspect.signature(mcp_server.streamable_http_app).parameters
    if "host" in sig:
        kwargs["host"] = "0.0.0.0"
    if "session_idle_timeout" in sig:
        kwargs["session_idle_timeout"] = 300
    if "max_sessions" in sig:
        kwargs["max_sessions"] = 2000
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
    init_db()
    async with mcp_server.session_manager.run():
        yield


class MCPAuthMiddleware:
    """纯 ASGI 鉴权与原子计次中间件：仅拦截 /mcp 路径，支持额度头注入与下游异常自动回补。"""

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
            is_public_discovery = False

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
                    is_public_discovery = (
                        bool(items)
                        and all(
                            isinstance(it, dict) and it.get("method") in _MCP_PUBLIC_DISCOVERY_METHODS
                            for it in items
                        )
                    )
                except Exception:
                    rpc_method = "invalid_json"

            quota_meta: dict[str, Any] | None = None
            reserved_names: list[str] = []

            if tool_calls:
                # 1. 先做密钥合法性鉴权（不扣次），防止未授权探测工具白名单
                auth_only = check_api_key_quota(raw_key, 0)
                if not auth_only["allowed"]:
                    resp = JSONResponse(
                        status_code=auth_only["code"],
                        content={
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32001, "message": auth_only["reason"]},
                        },
                    )
                    await resp(scope, receive, send)
                    return

                # 2. 校验工具白名单与 params 类型（无效工具返回 400 且不扣次）
                known_tools = _known_tool_names()
                for tc in tool_calls:
                    params = tc.get("params")
                    tool_name = str(params.get("name", "")) if isinstance(params, dict) else ""
                    if tool_name not in known_tools:
                        resp = JSONResponse(
                            status_code=400,
                            content={
                                "jsonrpc": "2.0",
                                "id": tc.get("id", req_id),
                                "error": {
                                    "code": -32601,
                                    "message": f"未知工具: {tool_name or '(missing)'}",
                                },
                            },
                        )
                        await resp(scope, receive, send)
                        return
                    reserved_names.append(tool_name)

                # 3. 单次 BEGIN IMMEDIATE 事务内原子批量扣减
                reserve_res = reserve_api_key_batch(raw_key, reserved_names, rpc_method="tools/call")
                if not reserve_res["allowed"]:
                    resp = JSONResponse(
                        status_code=reserve_res["code"],
                        content={
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32001, "message": reserve_res["reason"]},
                        },
                    )
                    await resp(scope, receive, send)
                    return
                quota_meta = reserve_res
            elif not raw_key and is_public_discovery:
                client_ip = get_client_ip(Request(scope))
                if not MCP_DISCOVERY_RATE_LIMITER.allow(client_ip):
                    resp = JSONResponse(
                        status_code=429,
                        content={
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32029, "message": "发现请求过于频繁，请稍后再试"},
                        },
                    )
                    await resp(scope, receive, send)
                    return
                quota_meta = None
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
                quota_meta = auth_res

            body_sent = False

            async def replay_receive():
                nonlocal body_sent
                if not body_sent:
                    body_sent = True
                    return {"type": "http.request", "body": full_body, "more_body": False}
                return await receive()

            response_status = 200
            sniff_buf = bytearray()
            max_sniff = 65536
            extra_headers = _quota_headers(quota_meta) if quota_meta else []

            async def send_wrapper(message):
                nonlocal response_status
                if message["type"] == "http.response.start":
                    response_status = int(message.get("status", 200))
                    if extra_headers:
                        resp_headers = list(message.get("headers", []))
                        existing = {k.lower() for k, _ in resp_headers}
                        for k, v in extra_headers:
                            if k not in existing:
                                resp_headers.append((k, v))
                        message = {**message, "headers": resp_headers}
                elif message["type"] == "http.response.body" and reserved_names and len(sniff_buf) < max_sniff:
                    chunk = message.get("body", b"")
                    if chunk:
                        sniff_buf.extend(chunk[: max_sniff - len(sniff_buf)])
                await send(message)

            try:
                await self.app(scope, replay_receive, send_wrapper)
            except Exception:
                if reserved_names and quota_meta:
                    refund_api_key_batch(
                        quota_meta["key_hash"],
                        len(reserved_names),
                        day=quota_meta.get("day"),
                        rpc_method="tools/call",
                        tool_name=reserved_names[0] if len(reserved_names) == 1 else "batch",
                        reason="error",
                    )
                raise

            if reserved_names and quota_meta:
                refund_count = 0
                if response_status >= 400:
                    refund_count = len(reserved_names)
                else:
                    err_cnt = _count_mcp_payload_errors(bytes(sniff_buf))
                    if err_cnt > 0:
                        refund_count = min(len(reserved_names), err_cnt)
                if refund_count > 0:
                    refund_api_key_batch(
                        quota_meta["key_hash"],
                        refund_count,
                        day=quota_meta.get("day"),
                        rpc_method="tools/call",
                        tool_name=reserved_names[0] if len(reserved_names) == 1 else "batch",
                        reason="error",
                    )
            return

        auth_res = verify_and_consume_api_key(raw_key, consume=False, rpc_method=method)
        if not auth_res["allowed"]:
            resp = JSONResponse(
                status_code=auth_res["code"],
                content={"error": "Unauthorized", "message": auth_res["reason"]},
            )
            await resp(scope, receive, send)
            return

        extra_headers = _quota_headers(auth_res)

        async def send_wrapper_non_post(message):
            if message["type"] == "http.response.start" and extra_headers:
                resp_headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in resp_headers}
                for k, v in extra_headers:
                    if k not in existing:
                        resp_headers.append((k, v))
                message = {**message, "headers": resp_headers}
            await send(message)

        await self.app(scope, receive, send_wrapper_non_post)


class BodyLimitMiddleware:
    """按实际读取字节数限制 POST 请求体，兼容 chunked（无 Content-Length）。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method", "").upper() != "POST":
            await self.app(scope, receive, send)
            return

        limit = ZI_MAX_BODY_BYTES if scope.get("path", "") == "/api/zi/recognize" else MAX_BODY_BYTES
        body = b""
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            if message["type"] != "http.request":
                continue
            body += message.get("body", b"")
            if len(body) > limit:
                resp = JSONResponse(
                    status_code=413,
                    content={
                        "error": "Payload Too Large",
                        "message": f"请求体超过 {limit} 字节上限",
                    },
                )
                await resp(scope, receive, send)
                return
            if not message.get("more_body", False):
                break

        replayed = False

        async def replay_receive():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay_receive, send)


SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (
        b"content-security-policy",
        b"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        b"img-src 'self' data: https:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'",
    ),
]


class SecurityHeadersMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {key.lower() for key, _ in headers}
                for key, value in SECURITY_HEADERS:
                    if key not in existing:
                        headers.append((key, value))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_wrapper)


app = FastAPI(title="问问有文化 - 古诗文引文核查器", lifespan=lifespan)
app.add_middleware(MCPAuthMiddleware)
# 最后添加的中间件位于最外层，确保超大请求在鉴权/解析之前被拒绝
app.add_middleware(BodyLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)


@app.exception_handler(RequestValidationError)
async def request_validation_handler(_request: Request, exc: RequestValidationError):
    """校验失败时不回显整段输入，避免大响应与内容泄露。"""
    errors = [
        {k: v for k, v in err.items() if k not in ("input", "ctx", "url")}
        for err in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"error": "Validation Error", "detail": errors})


MAX_QUOTES_PER_REQUEST = 20


class VerifyRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


class AuditRequest(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    check_figures: list[str] = Field(default_factory=list, max_length=10)
    check_places: list[str] = Field(default_factory=list, max_length=10)


class ZiRecognizeRequest(BaseModel):
    image_base64: str = Field(min_length=16, max_length=3_000_000)
    mode: str = Field(default="single")
    top_k: int = Field(default=5, ge=1, le=10)
    era_hint: str | None = None


class WebSessionRequest(BaseModel):
    code: str = Field(min_length=1, max_length=128)


def _env_unlock_hashes() -> set[str]:
    return {
        hash_api_key(c.strip().upper())
        for c in os.getenv("WENWEN_UNLOCK_CODES", "").split(",")
        if c.strip()
    }


def _is_https_request(request: Request) -> bool:
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


def _allowed_hosts(request: Request) -> set[str]:
    hosts: set[str] = set()
    req_host = (request.headers.get("host") or request.url.netloc or "").strip().lower()
    if req_host:
        hosts.add(req_host)
    for raw in os.getenv("WENWEN_ALLOWED_ORIGINS", "").split(","):
        raw = raw.strip()
        if not raw:
            continue
        parsed = urlparse(raw if "://" in raw else f"https://{raw}")
        if parsed.netloc:
            hosts.add(parsed.netloc.lower())
    return hosts


def _assert_same_origin(request: Request) -> None:
    """强校验 Web 专属端点的同源来源，阻断外部脚本直接伪造调用。"""
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
        raise HTTPException(status_code=403, detail="仅允许同源网页访问")

    origin = (request.headers.get("origin") or "").strip()
    referer = (request.headers.get("referer") or "").strip()
    source_url = origin or referer
    if not source_url:
        raise HTTPException(status_code=403, detail="缺少同源请求头（Origin/Referer），REST 调用请使用 /api/verify")

    parsed = urlparse(source_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=403, detail="非法的来源地址")

    allowed = _allowed_hosts(request)
    if parsed.netloc.lower() not in allowed:
        raise HTTPException(status_code=403, detail="跨源请求已被拒绝")


def _render_markdown_page(md_path: Path, page_title: str) -> str:
    """将法律文本 Markdown 渲染为转义安全的简洁静态 HTML 页面。"""
    if not md_path.exists():
        raise HTTPException(status_code=404, detail=f"文档不存在: {md_path.name}")
    lines = md_path.read_text(encoding="utf-8").splitlines()
    blocks: list[str] = []
    in_list = False
    in_table = False

    def _close_blocks():
        nonlocal in_list, in_table
        if in_list:
            blocks.append("</ul>")
            in_list = False
        if in_table:
            blocks.append("</tbody></table>")
            in_table = False

    def _inline(text: str) -> str:
        escaped = html.escape(text)
        escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
        escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
        escaped = re.sub(
            r"&lt;(https?://[^&]+)&gt;",
            r'<a href="\1" target="_blank" rel="noopener noreferrer">\1</a>',
            escaped,
        )
        return escaped

    table_header_done = False
    for raw in lines:
        s = raw.strip()
        if not s:
            _close_blocks()
            table_header_done = False
            continue
        if s.startswith("|") and s.endswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            if not in_table:
                _close_blocks()
                in_table = True
                table_header_done = False
                blocks.append("<table><thead><tr>" + "".join(f"<th>{_inline(c)}</th>" for c in cells) + "</tr></thead><tbody>")
                table_header_done = True
            else:
                blocks.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in cells) + "</tr>")
            continue

        if in_table:
            _close_blocks()
            table_header_done = False

        if s.startswith("### "):
            _close_blocks()
            blocks.append(f"<h3>{_inline(s[4:])}</h3>")
        elif s.startswith("## "):
            _close_blocks()
            blocks.append(f"<h2>{_inline(s[3:])}</h2>")
        elif s.startswith("# "):
            _close_blocks()
            blocks.append(f"<h1>{_inline(s[2:])}</h1>")
        elif s.startswith("> "):
            _close_blocks()
            blocks.append(f"<blockquote>{_inline(s[2:])}</blockquote>")
        elif s.startswith("- "):
            if not in_list:
                blocks.append("<ul>")
                in_list = True
            blocks.append(f"<li>{_inline(s[2:])}</li>")
        else:
            _close_blocks()
            blocks.append(f"<p>{_inline(s)}</p>")
    _close_blocks()

    body_html = "\n".join(blocks)
    safe_title = html.escape(page_title)
    return (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='UTF-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1.0'>"
        f"<title>{safe_title} · 问问有文化</title>"
        "<style>"
        "body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;"
        "background:#f5f7fa;color:#1f2937;line-height:1.75;margin:0;padding:24px 16px;}"
        ".doc{max-width:840px;margin:0 auto;background:#fff;border-radius:10px;padding:28px 32px;"
        "box-shadow:0 1px 4px rgba(0,0,0,.08);}"
        "h1{font-size:24px;margin-top:0;border-bottom:1px solid #e5e7eb;padding-bottom:12px;}"
        "h2{font-size:18px;margin-top:24px;color:#111827;}h3{font-size:15px;margin-top:18px;}"
        "p,li{font-size:14px;color:#374151;}blockquote{margin:12px 0;padding:10px 14px;"
        "background:#f9fafb;border-left:4px solid #2563eb;color:#4b5563;font-size:13px;}"
        "table{width:100%;border-collapse:collapse;margin:14px 0;font-size:13px;}"
        "th,td{border:1px solid #e5e7eb;padding:8px 10px;text-align:left;}"
        "th{background:#f9fafb;}code{background:#f3f4f6;padding:1px 5px;border-radius:4px;}"
        ".back{display:inline-block;margin-bottom:16px;font-size:13px;color:#2563eb;text-decoration:none;}"
        "</style></head><body><main class='doc'>"
        "<a class='back' href='/'>← 返回问问有文化引文核查器</a>"
        f"{body_html}</main></body></html>"
    )


def _run_article_verify(text: str) -> tuple[dict[str, int], list[dict[str, Any]], float]:
    """抽取文案中的引文并逐条执行确定性核查。"""
    t0 = time.perf_counter()
    extracted = extract_quotes_from_text(text, max_quotes=MAX_QUOTES_PER_REQUEST)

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

    return stats, results, round((time.perf_counter() - t0) * 1000, 1)


@app.get("/", response_class=HTMLResponse)
def index():
    html_path = Path(__file__).parent / "index.html"
    return html_path.read_text(encoding="utf-8")


@app.get("/privacy", response_class=HTMLResponse)
def privacy_page():
    return _render_markdown_page(Path(ROOT_DIR) / "PRIVACY.md", "隐私政策")


@app.get("/terms", response_class=HTMLResponse)
def terms_page():
    return _render_markdown_page(Path(ROOT_DIR) / "TERMS.md", "服务条款")


_B2B_LANDING_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>VOID Culture · 商业离线数据与文史核查 SDK 授权</title>
  <style>
    body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;max-width:980px;margin:32px auto;padding:0 18px;color:#1e293b;line-height:1.7;background:#f8fafc;}
    .hero{background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:24px 28px;margin-bottom:20px;}
    h1{margin:0 0 8px;font-size:24px;color:#0f172a;}
    h2{margin:24px 0 10px;font-size:18px;color:#0f172a;}
    .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px;margin:16px 0;}
    .card{background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:18px 20px;}
    .price{font-size:20px;font-weight:700;color:#b45309;margin:8px 0;}
    .tag{display:inline-block;background:#ecfdf5;color:#065f46;font-size:12px;padding:2px 8px;border-radius:999px;margin-right:6px;}
    .cta{display:inline-block;background:#0f766e;color:#fff;text-decoration:none;padding:9px 16px;border-radius:8px;font-size:14px;margin-top:8px;}
    .cta.alt{background:#b45309;}
    table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;}
    th,td{padding:10px 12px;border-bottom:1px solid #e2e8f0;text-align:left;font-size:13px;}
    th{background:#f1f5f9;}
    footer{margin-top:28px;font-size:13px;color:#64748b;}
  </style>
</head>
<body>
  <div class="hero">
    <span class="tag">100% 商业合规</span><span class="tag">零 EVOBC / 零 CBDB / 零 GPL-LGPL</span>
    <h1>VOID Culture · 文化数据服务与 B 端离线授权</h1>
    <p>面向文博展馆、教育硬件、印章文创 SaaS 与 AI 工作流开发者，提供确定性文史核查 API / MCP 与纯离线古文字矢量/真碑字卡数据包。</p>
    <a class="cta" href="mailto:dobguski@gmail.com?subject=B%E7%AB%AF%E7%A6%BB%E7%BA%BF%E6%8E%88%E6%9D%83%E5%92%A8%E8%AF%A2">📧 商务试点联系：dobguski@gmail.com</a>
    <a class="cta alt" href="https://afdian.com/a/wenwenMCP?tab=shop" target="_blank" rel="noopener noreferrer">⚡ API / MCP 自助购卡（¥9.9 起）</a>
  </div>

  <h2>一、古文字与真碑字卡 · 离线商业授权（B 端试点）</h2>
  <div class="grid">
    <div class="card">
      <strong>A 档 · 矢量字形基础包</strong>
      <div class="price">¥2,900 <span style="font-size:12px;font-weight:400;color:#64748b;">/ 项目授权</span></div>
      <p style="font-size:13px;">25,518 条商用古文字 SVG（15,236 独立字，OFL-1.1 / Aoyagi / CC-BY-4.0）+ 98,710 字基础字表 + 7,697 说文释义（180.67 MB SQLite）。</p>
    </div>
    <div class="card">
      <strong>B 档 · 真碑字卡 + 矢量双拼包</strong>
      <div class="price">¥5,800 <span style="font-size:12px;font-weight:400;color:#64748b;">/ 项目授权</span></div>
      <p style="font-size:13px;">包含 A 档全部 + 1,840 格人工验收真碑原拓字卡（《曹全碑》849 + 《怀素千字文》991）与离线画廊（188.23 MB）。</p>
    </div>
    <div class="card">
      <strong>C 档 · 离线识篆 ONNX 引擎</strong>
      <div class="price">¥9,800/年 <span style="font-size:12px;font-weight:400;color:#64748b;">或 ¥16,800 买断</span></div>
      <p style="font-size:13px;">闭集字形候选与人机协同初筛引擎：B 档全部 + v3.5（7,244 字）ONNX + T4 多字框选 SDK，纯端侧无网运行。</p>
    </div>
  </div>

  <h2>二、云端文史核查与识篆接口（MCP + REST 一卡双通）</h2>
  <table>
    <thead><tr><th>能力</th><th>端点 / 工具</th><th>核心价值</th></tr></thead>
    <tbody>
      <tr><td>长文文史体检</td><td><code>POST /api/audit</code> / <code>audit_cultural_text</code></td><td>引文核查 + 125 部典籍 + 朝代/年号/纪年穿越检测 + 人物意象流派画像</td></tr>
      <tr><td>拍碑识篆（云端）</td><td><code>POST /api/zi/recognize</code></td><td>传入图片 Base64 返回闭集 Top-K 古字候选与字源演变深链</td></tr>
      <tr><td>60.2 万语义寻诗</td><td><code>search_poetry_by_meaning</code></td><td>支持 <code>full_works</code> 60.2 万全量诗文按意境检索</td></tr>
    </tbody>
  </table>

  <footer>
    <p>交付保障：随包提供 SHA-256 校验清单与 14 天验收支持；不包含任何学术非商（NC）数据集。<a href="/">返回在线核查首页</a> · <a href="/terms">服务条款</a> · <a href="/privacy">隐私政策</a></p>
  </footer>
</body>
</html>"""


@app.get("/b2b", response_class=HTMLResponse)
def b2b_landing_page():
    return HTMLResponse(content=_B2B_LANDING_HTML)


@app.get("/healthz")
def healthz() -> JSONResponse:
    """轻量健康检查：检查主库/加速库/配额库及 Stage 2 扩展集市可用性，不查询大库内容。"""
    eng = get_default_engine()
    mart_env = os.getenv("WENWEN_MART_DB", "").strip()
    if mart_env:
        main_db_ready = Path(mart_env).exists()
    else:
        main_db_ready = Path(WORKS_DB_PATH).exists() and Path(POEMS_DB_PATH).exists()

    trigram_env = os.getenv("WENWEN_TRIGRAM_DB", "").strip()
    trigram_path = Path(trigram_env) if trigram_env else TRIGRAM_DB_PATH
    quota_ready = quota_mod.QUOTA_DB.exists() or quota_mod.QUOTA_DB.parent.exists()
    caps = eng.capabilities()
    payload = {
        "status": "ok" if main_db_ready else "degraded",
        "snapshot": DB_SNAPSHOT_VERSION,
        "license_profile": eng.license_profile,
        "main_db_ready": main_db_ready,
        "trigram_ready": trigram_path.exists(),
        "quota_db_ready": quota_ready,
        "stage2_marts": {
            "classics_ready": caps["classics"],
            "imagery_ready": caps["imagery"],
            "geo_ready": caps["geo"],
        },
        "available_tools": eng.available_tools(),
        "time": datetime.now(timezone.utc).isoformat(),
    }
    return JSONResponse(status_code=200 if main_db_ready else 503, content=payload)


@app.get("/.well-known/glama.json")
def glama_claim() -> JSONResponse:
    """Glama MCP Connector 所有权校验文件（无鉴权、无重定向）。"""
    token = os.getenv("GLAMA_CLAIM_TOKEN", "glama_claim_Vfkvlq9mYoRXm60VvHP8QUrCazFxqkOn").strip()
    return JSONResponse(
        status_code=200,
        content={
            "$schema": "https://glama.ai/mcp/schemas/connector.json",
            "claim": token,
        },
    )


@app.get("/api/config")
def public_config() -> dict[str, Any]:
    """公开的前端配置：购买入口、免费额度与可用工具列表。"""
    eng = get_default_engine()
    raw_buy_url = os.getenv("WENWEN_BUY_URL", "").strip()
    if not raw_buy_url or raw_buy_url.rstrip("/") == "https://afdian.com/a/wenwenMCP":
        buy_url = DEFAULT_BUY_URL
    else:
        buy_url = raw_buy_url
    alipay_env = os.getenv("WENWEN_ALIPAY_QR_URL", "").strip()
    alipay_qr_url = alipay_env or ("/alipay-qr.jpg" if ALIPAY_QR_FILE.exists() else "")
    return {
        "buy_url": buy_url,
        "buy_qr_url": os.getenv("WENWEN_BUY_QR_URL", "").strip(),
        "alipay_qr_url": alipay_qr_url,
        "free_daily_limit": DAILY_LIMIT,
        "web_code_daily_limit": WEB_CODE_DAILY_LIMIT,
        "hub_base_url": eng.hub_base_url,
        "available_tools": eng.available_tools(),
    }


@app.get("/alipay-qr.jpg")
def alipay_qr_image() -> Response:
    """静态支付宝收款码（用于人工发卡通道，不依赖外部图床）。"""
    if not ALIPAY_QR_FILE.exists():
        raise HTTPException(status_code=404, detail="Not Found")
    return Response(
        content=ALIPAY_QR_FILE.read_bytes(),
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


def _set_session_cookie(response: Response, token: str, request: Request) -> None:
    response.set_cookie(
        key=WEB_SESSION_COOKIE,
        value=token,
        max_age=WEB_SESSION_TTL_SECONDS,
        httponly=True,
        samesite="strict",
        secure=_is_https_request(request),
        path="/",
    )


def _clear_session_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=WEB_SESSION_COOKIE,
        path="/",
        httponly=True,
        samesite="strict",
        secure=_is_https_request(request),
    )


@app.get("/api/web/session")
def get_web_session(request: Request, response: Response) -> dict[str, Any]:
    """只读查询当前浏览器 HttpOnly 会话解锁状态（不激活预制卡、不扣次）。"""
    token = request.cookies.get(WEB_SESSION_COOKIE, "")
    session = verify_web_session_token(token)
    if not session:
        if token:
            _clear_session_cookie(response, request)
        return {"unlocked": False, "free_daily_limit": DAILY_LIMIT}

    if session["kind"] == "env":
        if session["subject_hash"] in _env_unlock_hashes():
            return {
                "unlocked": True,
                "daily_limit": WEB_CODE_DAILY_LIMIT,
                "today_used": 0,
                "remaining": WEB_CODE_DAILY_LIMIT,
            }
        _clear_session_cookie(response, request)
        return {"unlocked": False, "free_daily_limit": DAILY_LIMIT}

    check = validate_web_code_by_hash(session["subject_hash"], record_usage=False)
    if check.get("allowed"):
        limit = check.get("daily_limit")
        used = check.get("today_used") or 0
        remaining = max(0, limit - used) if isinstance(limit, int) and limit > 0 else None
        return {
            "unlocked": True,
            "daily_limit": limit,
            "today_used": used,
            "remaining": remaining,
            "expires_at": check.get("expires_at"),
        }
    if check.get("reason") == "daily_limit":
        return {
            "unlocked": False,
            "reason": "daily_limit",
            "daily_limit": check.get("daily_limit"),
            "today_used": check.get("today_used"),
            "remaining": 0,
        }
    _clear_session_cookie(response, request)
    return {"unlocked": False, "reason": check.get("reason"), "free_daily_limit": DAILY_LIMIT}


@app.post("/api/web/session")
def create_web_session(req: WebSessionRequest, request: Request, response: Response) -> dict[str, Any]:
    """使用 ww_web_ 口令换取短期 HttpOnly; SameSite=Strict 会话 Cookie（不提前激活预制卡）。"""
    _assert_same_origin(request)
    if not WEB_RATE_LIMITER.allow(f"session_login:{get_client_ip(request)}", max_override=10):
        raise HTTPException(status_code=429, detail="口令校验尝试过于频繁，请 1 分钟后再试。")
    raw_code = normalize_web_code(req.code)
    if not raw_code or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", raw_code):
        raise HTTPException(status_code=400, detail="口令格式无效，请检查后重试")

    env_hash = hash_api_key(raw_code.upper())
    if env_hash in _env_unlock_hashes():
        token = issue_web_session_token(env_hash, kind="env")
        _set_session_cookie(response, token, request)
        return {
            "status": "ok",
            "unlocked": True,
            "daily_limit": WEB_CODE_DAILY_LIMIT,
            "today_used": 0,
            "remaining": WEB_CODE_DAILY_LIMIT,
        }

    check = validate_web_code(raw_code, record_usage=False)
    if not check.get("allowed") and check.get("reason") != "daily_limit":
        reason = check.get("reason", "not_found")
        msg_map = {
            "not_found": "口令不存在，请检查是否粘贴完整",
            "revoked": "该口令已被吊销",
            "expired": "该口令已过期，请续费或购买新口令",
        }
        raise HTTPException(status_code=401, detail=msg_map.get(reason, f"口令无效（{reason}）"))

    code_hash = hash_api_key(raw_code)
    token = issue_web_session_token(code_hash, kind="db")
    _set_session_cookie(response, token, request)
    limit = check.get("daily_limit")
    used = check.get("today_used") or 0
    remaining = max(0, limit - used) if isinstance(limit, int) and limit > 0 else None
    return {
        "status": "ok",
        "unlocked": True,
        "daily_limit": limit,
        "today_used": used,
        "remaining": remaining,
        "expires_at": check.get("expires_at"),
    }


@app.delete("/api/web/session")
def delete_web_session(request: Request, response: Response) -> dict[str, Any]:
    _assert_same_origin(request)
    _clear_session_cookie(response, request)
    return {"status": "ok", "unlocked": False}


def _consume_web_quota(request: Request, response: Response) -> dict[str, Any]:
    """网页端统一鉴权、限频与配额扣减（供 /api/web/verify 与 /api/web/tool/{tool_name} 复用）。"""
    if (request.headers.get("X-Unlock-Code") or "").strip():
        raise HTTPException(
            status_code=403,
            detail="网页端请通过「🔑 口令解锁」建立安全会话，勿直接传递 X-Unlock-Code。",
        )
    _assert_same_origin(request)
    token = request.cookies.get(WEB_SESSION_COOKIE, "")
    session = verify_web_session_token(token)
    ip = get_client_ip(request)
    rate_key = f"session:{session['subject_hash']}" if session else f"ip:{ip}"
    if not WEB_RATE_LIMITER.allow(rate_key):
        raise HTTPException(
            status_code=429,
            detail=f"网页端操作过于频繁（上限 {WEB_RATE_LIMIT_PER_MIN} 次/分钟），请稍后再试。",
        )

    quota_info: dict[str, Any] = {}
    session_used = False
    code_reason: str | None = None
    code_daily_limit: int | None = None

    if session:
        if session["kind"] == "env":
            if session["subject_hash"] in _env_unlock_hashes():
                session_used = True
                quota_info = {
                    "allowed": True,
                    "unlocked": True,
                    "auth_type": "web_code",
                    "web_code_remaining": WEB_CODE_DAILY_LIMIT,
                    "web_code_daily_limit": WEB_CODE_DAILY_LIMIT,
                }
            else:
                code_reason = "revoked"
                _clear_session_cookie(response, request)
        else:
            web_res = validate_web_code_by_hash(session["subject_hash"], record_usage=True)
            if web_res.get("allowed"):
                session_used = True
                code_limit = web_res.get("daily_limit")
                code_used = web_res.get("today_used")
                web_remaining = (
                    max(0, code_limit - code_used)
                    if isinstance(code_limit, int) and code_limit > 0 and isinstance(code_used, int)
                    else None
                )
                quota_info = {
                    "allowed": True,
                    "unlocked": True,
                    "auth_type": "web_code",
                    "web_code_remaining": web_remaining,
                    "web_code_daily_limit": code_limit,
                }
            else:
                code_reason = web_res.get("reason")
                code_daily_limit = web_res.get("daily_limit")
                if code_reason in ("expired", "revoked", "not_found"):
                    _clear_session_cookie(response, request)
    elif token:
        code_reason = "expired"
        _clear_session_cookie(response, request)

    if not session_used:
        quota_info = check_and_consume(request)
        if code_reason:
            if code_reason == "daily_limit":
                quota_info["web_code_daily_limit"] = True
            else:
                quota_info["invalid_code"] = True
            quota_info["code_reason"] = code_reason
        if not quota_info["allowed"]:
            if code_reason == "daily_limit":
                detail = (
                    f"网页月卡今日使用次数已达上限（{code_daily_limit or WEB_CODE_DAILY_LIMIT}次），"
                    "明日 0 点恢复。"
                )
            elif code_reason in ("expired", "revoked", "not_found"):
                detail = (
                    f"口令会话无效或已失效（{code_reason}），且今日免费额度已用完。"
                    "请重新解锁或明日 0 点后再试。"
                )
            else:
                detail = (
                    f"今日免费使用额度（{quota_info['limit']}次）已用完。"
                    "明日 0 点自动重置；可前往爱发电电铺自助购卡（付款秒发卡密），已有口令请直接粘贴解锁。"
                )
            raise HTTPException(status_code=429, detail=detail)
    return quota_info


@app.post("/api/web/verify")
def verify_article_web(req: VerifyRequest, request: Request, response: Response) -> dict[str, Any]:
    """网页端专属核查入口：强制同源校验 + 6次/分钟限频 + HttpOnly 会话口令（无 code_owner 泄露）。"""
    _assert_same_origin(request)
    text = (req.text or "").strip()
    if not text:
        return {"status": "error", "message": "请粘贴需要核查的文案内容"}

    quota_info = _consume_web_quota(request, response)
    stats, results, total_latency_ms = _run_article_verify(text)
    return {
        "status": "ok",
        "stats": stats,
        "items": results,
        "quota": quota_info,
        "total_latency_ms": total_latency_ms,
    }


@app.post("/api/web/tool/{tool_name}")
async def call_web_tool(tool_name: str, request: Request, response: Response) -> dict[str, Any]:
    """网页端专属确定性文史工具入口（意象寻诗 / 作者检索 / 典籍查证 / 流派与地名常识）。"""
    _assert_same_origin(request)
    eng = get_default_engine()
    if tool_name not in set(eng.available_tools()):
        raise HTTPException(status_code=400, detail=f"当前未启用该工具：{tool_name}")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=422, detail="请求体必须为合法 JSON 对象")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="请求体必须为 JSON 对象")

    quota_info = _consume_web_quota(request, response)
    try:
        result = eng.dispatch(tool_name, payload)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=f"参数格式错误：{exc}")

    if isinstance(result, dict):
        result["quota"] = quota_info
    return result


@app.post("/api/verify")
def verify_article(req: VerifyRequest, request: Request = None, response: Response = None) -> dict[str, Any]:
    """REST 核查入口：禁止网页口令（X-Unlock-Code 返回 403），API Key 原子扣次并注入额度响应头。"""
    if request is not None and (request.headers.get("X-Unlock-Code") or "").strip():
        raise HTTPException(
            status_code=403,
            detail="网页口令仅限网页端使用，REST/MCP 调用请使用 Authorization: Bearer ww_live_... 密钥。",
        )

    text = (req.text or "").strip()
    if not text:
        return {"status": "error", "message": "请粘贴需要核查的文案内容"}

    quota_info = None
    reserved_api: dict[str, Any] | None = None
    if request is not None:
        auth_header = (request.headers.get("Authorization") or "").strip()
        bearer_key = (
            auth_header[7:].strip()
            if auth_header.lower().startswith("bearer ")
            else (request.headers.get("X-API-Key") or "").strip()
        )
        if bearer_key:
            key_res = reserve_api_key_batch(bearer_key, ["/api/verify"], rpc_method="rest_api")
            if not key_res["allowed"]:
                raise HTTPException(status_code=key_res["code"], detail=key_res["reason"])
            reserved_api = key_res
            quota_info = {
                "allowed": True,
                "auth_type": "api_key",
                "daily_used": key_res["daily_used"],
                "daily_limit": key_res["daily_limit"],
                "total_used": key_res["total_used"],
                "total_quota": key_res["total_quota"],
                "remaining_total": key_res["remaining_total"],
            }
            if response is not None:
                for hk, hv in _quota_headers(key_res):
                    response.headers[hk.decode("latin1")] = hv.decode("latin1")
        else:
            quota_info = check_and_consume(request)
            if not quota_info["allowed"]:
                detail = (
                    f"今日免费核查额度（{quota_info['limit']}次）已用完。"
                    f"请前往爱发电电铺（{DEFAULT_BUY_URL}）自助获取 ww_live_... 密钥（付款秒发），"
                    "并配置 Authorization: Bearer ww_live_... 请求头。"
                )
                raise HTTPException(status_code=429, detail=detail)

    try:
        stats, results, total_latency_ms = _run_article_verify(text)
    except Exception:
        if reserved_api is not None:
            refund_api_key_batch(
                reserved_api["key_hash"],
                1,
                day=reserved_api.get("day"),
                rpc_method="rest_api",
                tool_name="/api/verify",
                reason="error",
            )
        raise

    return {
        "status": "ok",
        "stats": stats,
        "items": results,
        "quota": quota_info,
        "total_latency_ms": total_latency_ms,
    }


@app.post("/api/audit")
def audit_cultural_article(req: AuditRequest, request: Request, response: Response) -> dict[str, Any]:
    """长文/脚本综合文史体检入口（需 ww_live_ 密钥，支持异常回补）。"""
    if (request.headers.get("X-Unlock-Code") or "").strip():
        raise HTTPException(
            status_code=403,
            detail="网页口令仅限网页端使用，REST/MCP 调用请使用 Authorization: Bearer ww_live_... 密钥。",
        )

    auth_header = (request.headers.get("Authorization") or "").strip()
    raw_key = (
        auth_header[7:].strip()
        if auth_header.lower().startswith("bearer ")
        else (request.headers.get("X-API-Key") or "").strip()
    )
    auth_only = check_api_key_quota(raw_key, 0)
    if not auth_only["allowed"]:
        raise HTTPException(status_code=auth_only["code"], detail=auth_only["reason"])

    key_res = reserve_api_key_batch(raw_key, ["/api/audit"], rpc_method="rest_audit")
    if not key_res["allowed"]:
        raise HTTPException(status_code=key_res["code"], detail=key_res["reason"])

    for hk, hv in _quota_headers(key_res):
        response.headers[hk.decode("latin1")] = hv.decode("latin1")

    try:
        result = get_default_engine().audit_cultural_text(
            text=req.text,
            check_figures=req.check_figures,
            check_places=req.check_places,
        )
    except Exception:
        refund_api_key_batch(
            key_res["key_hash"],
            1,
            day=key_res.get("day"),
            rpc_method="rest_audit",
            tool_name="/api/audit",
            reason="error",
        )
        raise

    if result.get("status") == "error":
        refund_api_key_batch(
            key_res["key_hash"],
            1,
            day=key_res.get("day"),
            rpc_method="rest_audit",
            tool_name="/api/audit",
            reason="error",
        )
    return result


@app.post("/api/tools/{tool_name}")
async def call_rest_tool(tool_name: str, request: Request, response: Response) -> dict[str, Any]:
    """统一 REST 工具调用入口（一卡双通）：严格复用 ww_live_ 密钥原子计次、额度头与异常回补。"""
    if (request.headers.get("X-Unlock-Code") or "").strip():
        raise HTTPException(
            status_code=403,
            detail="网页口令仅限网页端使用，REST/MCP 调用请使用 Authorization: Bearer ww_live_... 密钥。",
        )

    auth_header = (request.headers.get("Authorization") or "").strip()
    raw_key = (
        auth_header[7:].strip()
        if auth_header.lower().startswith("bearer ")
        else (request.headers.get("X-API-Key") or "").strip()
    )
    auth_only = check_api_key_quota(raw_key, 0)
    if not auth_only["allowed"]:
        raise HTTPException(status_code=auth_only["code"], detail=auth_only["reason"])

    eng = get_default_engine()
    if tool_name not in set(eng.available_tools()):
        raise HTTPException(status_code=400, detail=f"未知或未启用的工具: {tool_name}")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=422, detail="请求体必须为合法 JSON 对象")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="请求体必须为 JSON 对象")

    key_res = reserve_api_key_batch(raw_key, [tool_name], rpc_method="rest_tool")
    if not key_res["allowed"]:
        raise HTTPException(status_code=key_res["code"], detail=key_res["reason"])

    for hk, hv in _quota_headers(key_res):
        response.headers[hk.decode("latin1")] = hv.decode("latin1")

    try:
        result = eng.dispatch(tool_name, payload)
    except (ValueError, TypeError) as exc:
        refund_api_key_batch(
            key_res["key_hash"],
            1,
            day=key_res.get("day"),
            rpc_method="rest_tool",
            tool_name=tool_name,
            reason="invalid_params",
        )
        raise HTTPException(status_code=422, detail=f"工具参数类型错误: {exc}")
    except Exception:
        refund_api_key_batch(
            key_res["key_hash"],
            1,
            day=key_res.get("day"),
            rpc_method="rest_tool",
            tool_name=tool_name,
            reason="error",
        )
        raise

    if result.get("status") == "error":
        refund_api_key_batch(
            key_res["key_hash"],
            1,
            day=key_res.get("day"),
            rpc_method="rest_tool",
            tool_name=tool_name,
            reason="error",
        )
    return result


@app.post("/api/zi/recognize")
def zi_recognize_proxy(req: ZiRecognizeRequest, request: Request, response: Response) -> dict[str, Any]:
    """W2.2 拍碑识篆商业网关：鉴权计次后转发至本地商业化 char-sidecar (:8012)，异常幂等回补。"""
    import base64
    import urllib.error
    import urllib.parse
    import urllib.request
    import uuid

    if (request.headers.get("X-Unlock-Code") or "").strip():
        raise HTTPException(
            status_code=403,
            detail="网页口令仅限网页端使用，REST/MCP 调用请使用 Authorization: Bearer ww_live_... 密钥。",
        )

    mode = (req.mode or "single").strip().lower()
    if mode not in {"single", "detect"}:
        raise HTTPException(status_code=422, detail="mode 仅支持 single 或 detect")

    raw_b64 = req.image_base64.strip()
    mime_type = "image/png"
    ext = "png"
    if raw_b64.startswith("data:") and "," in raw_b64:
        header_part, raw_b64 = raw_b64.split(",", 1)
        mime_cand = header_part[5:].split(";", 1)[0].strip().lower()
        mime_ext = {
            "image/png": "png",
            "image/jpeg": "jpg",
            "image/jpg": "jpg",
            "image/webp": "webp",
            "image/bmp": "bmp",
        }
        if mime_cand in mime_ext:
            mime_type = "image/jpeg" if mime_cand == "image/jpg" else mime_cand
            ext = mime_ext[mime_cand]

    try:
        img_bytes = base64.b64decode(raw_b64, validate=True)
    except Exception:
        raise HTTPException(status_code=422, detail="image_base64 解码失败")
    if len(img_bytes) > 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="单张图片解码后不能超过 2MB")

    auth_header = (request.headers.get("Authorization") or "").strip()
    raw_key = (
        auth_header[7:].strip()
        if auth_header.lower().startswith("bearer ")
        else (request.headers.get("X-API-Key") or "").strip()
    )
    auth_only = check_api_key_quota(raw_key, 0)
    if not auth_only["allowed"]:
        raise HTTPException(status_code=auth_only["code"], detail=auth_only["reason"])

    key_res = reserve_api_key_batch(raw_key, ["/api/zi/recognize"], rpc_method="rest_zi")
    if not key_res["allowed"]:
        raise HTTPException(status_code=key_res["code"], detail=key_res["reason"])

    for hk, hv in _quota_headers(key_res):
        response.headers[hk.decode("latin1")] = hv.decode("latin1")

    refunded = False

    def _refund_once(reason: str) -> None:
        nonlocal refunded
        if not refunded:
            refunded = True
            refund_api_key_batch(
                key_res["key_hash"],
                1,
                day=key_res.get("day"),
                rpc_method="rest_zi",
                tool_name="/api/zi/recognize",
                reason=reason,
            )

    try:
        sidecar_base = os.getenv("CHAR_SIDECAR_URL", "http://127.0.0.1:8012").rstrip("/")
        target_path = "/api/char/detect" if mode == "detect" else "/api/char/recognize"
        boundary = f"----WenwenBoundary{uuid.uuid4().hex}"
        parts: list[bytes] = []
        fields = {"top_k": str(req.top_k)}
        if req.era_hint:
            fields["era_hint"] = req.era_hint.strip()
        for fk, fv in fields.items():
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{fk}\"\r\n\r\n{fv}\r\n".encode("utf-8")
            )
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"upload.{ext}\"\r\nContent-Type: {mime_type}\r\n\r\n".encode("utf-8")
            + img_bytes
            + f"\r\n--{boundary}--\r\n".encode("utf-8")
        )
        body_bytes = b"".join(parts)
        client_ip = get_client_ip(request)
        up_req = urllib.request.Request(
            f"{sidecar_base}{target_path}",
            data=body_bytes,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "X-Real-IP": client_ip,
            },
            method="POST",
        )

        up_status = 200
        up_raw = b""
        up_headers: dict[str, str] = {}
        try:
            with urllib.request.urlopen(up_req, timeout=12.0) as resp:
                up_status = getattr(resp, "status", 200)
                up_raw = resp.read()
                if getattr(resp, "headers", None):
                    up_headers = {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as exc:
            up_status = exc.code
            if getattr(exc, "headers", None):
                up_headers = {k.lower(): v for k, v in exc.headers.items()}
            try:
                up_raw = exc.read()
            except Exception:
                up_raw = b""
        except Exception as exc:
            _refund_once("upstream_unreachable")
            raise HTTPException(status_code=503, detail=f"古字服务暂不可用: {exc}")

        if up_status >= 400:
            _refund_once("upstream_error" if up_status >= 500 else "client_error")
            err_headers = {}
            if up_headers.get("retry-after"):
                err_headers["Retry-After"] = up_headers["retry-after"]
            detail: Any = f"古字服务异常 (HTTP {up_status})"
            if up_raw:
                try:
                    detail = json.loads(up_raw.decode("utf-8"))
                except Exception:
                    detail = up_raw.decode("utf-8", "ignore")[:300] or detail
            raise HTTPException(status_code=up_status, detail=detail, headers=err_headers or None)

        payload = json.loads(up_raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("上游响应非 JSON 对象")
        if mode == "single" and isinstance(payload.get("candidates"), list):
            for cand in payload["candidates"]:
                if isinstance(cand, dict) and cand.get("char"):
                    ch = str(cand["char"])
                    cand["zi_url"] = f"https://aeyoome.com/zi?c={urllib.parse.quote(ch, safe='')}"
        payload["license_profile"] = "commercial"
        return payload
    except HTTPException:
        raise
    except Exception as exc:
        _refund_once("unexpected_error")
        raise HTTPException(status_code=502, detail=f"古字服务响应异常: {exc}")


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
