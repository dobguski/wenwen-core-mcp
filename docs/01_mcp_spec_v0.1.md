# 问问有文化 · Remote MCP 契约 v0.1

> 状态：草案（2026-12-10）。以线上实现为准；变更会更新本文件版本号。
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
      "db": "works.db",
      "table": "figures",
      "record_id": "123",
      "source_label": "《作品》·作者",
      "excerpt": "原文片段"
    }
  ],
  "coverage_warning": ["可选提示"],
  "meta": {
    "query_mode": "deterministic_readonly",
    "db_snapshot": "2026-12-09",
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

查询人物权威档案。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 人物名 |
| `dynasty` | string | 否 | 朝代，用于同名消歧 |
| `figure_id` | int | 否 | 已知人物 ID，优先于 name |

返回：`canonical_name`、`dynasty`、`zi`、`hao`、`alt_names`、`birth_year`、`death_year`、
`birthplace`、`office_highest`、`bio`、`works_count`、`poems_count`、`top_works`。

### 3.4 `search_shiji_events`

检索《史记》事件。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `keyword` | string | 是 | 事件名、描述或原文关键词 |
| `chapter_title` | string | 否 | 章节名过滤 |
| `limit` | int | 否 | 1–20，默认 10 |

返回：`event_id`、`shiji_id`、`name`、`year`、`era`、`chapter_id`、`chapter_title`、
`summary`、`original_excerpt`。

### 3.5 `check_entity_ambiguity`

对同名/同字号人物消歧。

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 人物名、字或号 |
| `limit` | int | 否 | 1–15，默认 5 |

返回 `data.is_ambiguous` 与 `data.candidates[]`（含 `figure_id`、`cbdb_id`、`name`、`dynasty`、
`birth_year`、`death_year`、`zi`、`hao`、`total_works`）。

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
