# 问问有文化 · Remote MCP 契约 v0.1

> 状态：草案 v0.2（2026-12-12，Stage 2 引擎统一 + `evidence_url` 双向深链 + 可选扩展集市版）。以线上实现为准；变更会更新本文件版本号。
> 端点：`https://wenwen.aeyoome.com/mcp`（Streamable HTTP）

## 1. 传输与鉴权

| 项目 | 说明 |
|---|---|
| Transport | Streamable HTTP |
| 鉴权 | `Authorization: Bearer ww_live_...` 或 `X-API-Key: ww_live_...` |
| 协议版本 | `initialize` 时由客户端与服务端协商 |
| 计费 | `initialize`、`tools/list` 不扣次；每个 `tools/call` 扣 1 次 |

未携带或携带无效密钥时，返回 HTTP 401，JSON-RPC 错误码 `-32001`：

```json
{"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"无效或缺失 Bearer API Key"}}
```

## 2. 统一返回信封

所有工具返回的 JSON 文本遵循：

```json
{
  "status": "ok | not_found | ambiguous | error",
  "data": {},
  "locators": [
    {
      "db": "wenwen_mart_a.db",
      "table": "works",
      "record_id": "123",
      "anchor_ref": "work:123",
      "evidence_url": "https://aeyoome.com/gallery/work/123?utm_source=wenwen_mcp",
      "source_label": "《作品》·作者",
      "excerpt": "原文片段"
    }
  ],
  "coverage_warning": ["可选提示"],
  "meta": {
    "query_mode": "deterministic_readonly",
    "license_profile": "commercial",
    "db_snapshot": "2026-12-11",
    "latency_ms": 12.3
  }
}
```

## 3. 工具

### 3.1 `verify_quote`

核查引文真伪、逐字错漏与作者归属。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `quote` | string | 是 | 待核查引文，至少 3 个有效汉字 |
| `claimed_author` | string | 否 | 稿件声称的作者 |
| `claimed_title` | string | 否 | 稿件声称的题名（当前版本保留） |
| `top_k` | int | 否 | 返回候选数，1–10，默认 3 |

`data` 字段：

```json
{
  "match_type": "exact | fuzzy_diff | author_mismatch | not_found",
  "input_quote": "…",
  "best_match": {
    "title": "…",
    "author": "…",
    "dynasty": "…",
    "canonical_segment": "…",
    "similarity": 1.0,
    "diff_spans": [{"type": "replace", "input": "窗", "canonical": "床", "pos": 0}],
    "author_check": "matched | mismatched | unchecked",
    "claimed_author": "…"
  },
  "alternatives": []
}
```

> `match_type` 语义：
> - `exact`：正文一致且作者无误；
> - `fuzzy_diff`：正文存在错字/异文；
> - `author_mismatch`：正文存在但作者不符；
> - `not_found`：库中未收录，需人工复核。

### 3.2 `search_works`

按作者、题名、朝代或正文关键词检索作品。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `query` | string | 否 | 题名或正文关键词 |
| `author` | string | 否 | 作者名（模糊匹配） |
| `title` | string | 否 | 题名（模糊匹配） |
| `dynasty` | string | 否 | 朝代（模糊匹配） |
| `limit` | int | 否 | 1–20，默认 10 |

至少提供一个检索条件，否则返回 `status=error`。

### 3.3 `get_person_profile`

查询历史人物基础档案（公版字段 + Wikidata CC0 生卒校验）。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 人物名 |
| `dynasty` | string | 否 | 朝代，用于同名消歧 |
| `figure_id` | string | 否 | 已知人物 ID，优先于 name |

返回：`figure_id`、`wikidata_id`、`canonical_name`、`dynasty`、`zi`、`hao`、`alt_names`、`birth_year`、`death_year`、`birthplace`、`bio`、`works_count`、`poems_count`、`top_works`。

### 3.4 `check_entity_ambiguity`

对同名/同字号人物消歧。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 人物名、字或号 |
| `limit` | int | 否 | 1–15，默认 5 |

返回 `data.is_ambiguous` 与 `data.candidates[]`（含 `figure_id`、`wikidata_id`、`name`、`dynasty`、`birth_year`、`death_year`、`zi`、`hao`、`total_works`）。

### 3.5 可选扩展工具（Stage 2 集市按需挂载，未配置时优雅降级为 3.1–3.4 基线）

| 工具名 | 启用环境变量 | 参数 | 返回要点 |
|---|---|---|---|
| `verify_classic_quote` | `WENWEN_CLASSICS_MART_DB` (+可选 `WENWEN_CLASSICS_TRIGRAM_DB`) | `quote`（必填）、`book_title`、`top_k` | 公版经史子集原句核查：`match_type`、`book_title`、`chapter_title`、`canonical_segment`、`diff_spans`、`anchor_ref`/`evidence_url` |
| `search_by_imagery` | `WENWEN_IMAGERY_MART_DB` | `imageries`（1–5 个意象词）、`dynasty`、`limit` | 多意象交集选句：`items[]`（含 `work_id`/`title`/`author`/`famous_line`）与 `/gallery/work/<id>` 深链 |
| `get_literary_school` | `WENWEN_IMAGERY_MART_DB` | `name`（必填）、`limit` | 文学流派/并称权威成员名单（带 `person:<anchor_id>` 深链）与书目引文 |
| `resolve_historical_place` | `WENWEN_GEO_MART_DB` | `name`（必填）、`dynasty`、`limit` | 商业合规古今地名换算（零 CHGIS）：今地名、省区、经纬度与别名列表 |

除 MCP `/mcp` 外，所有已启用工具亦可通过 `POST /api/tools/{tool_name}`（`Authorization: Bearer ww_live_...`）调用，一卡双通，响应头统一返回 `X-Wenwen-Quota-Daily-Used` / `X-Wenwen-Quota-Daily-Limit` / `X-Wenwen-Quota-Total-Remaining`，服务端异常或 `status=error` 自动回补。

## 4. HTTP 错误码

| 状态码 | 场景 |
|---|---|
| 400 | 未知工具名（已完成鉴权后） |
| 401 | 缺少/无效 API Key |
| 403 | API Key 已吊销 |
| 413 | 请求体超过 `WENWEN_MAX_BODY_BYTES`（默认 262144 字节） |
| 422 | **仅 REST `/api/verify`**：参数校验失败（如正文为空、超过 5000 字） |
| 429 | 日额度或总次数包耗尽 |

## 5. 调用示例

以下为**已建立会话后**的 `tools/call` 示例。首次调用需先 POST `initialize`，从响应头取 `Mcp-Session-Id`，后续请求带上该头。

```bash
curl -X POST https://wenwen.aeyoome.com/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -H "Authorization: Bearer YOUR_API_KEY" \
  -H "Mcp-Session-Id: <initialize 返回的会话 ID>" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {
      "name": "verify_quote",
      "arguments": {"quote": "人生若只如初见", "claimed_author": "苏轼"}
    }
  }'
```

## 6. 额度查询

```bash
curl https://wenwen.aeyoome.com/api/quota \
  -H "Authorization: Bearer YOUR_API_KEY"
```

不扣次。
