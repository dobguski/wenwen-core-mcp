# 问问有文化 · 古诗文引文核查 MCP

> 让 AI 不再一本正经地引错或错引、胡诌诗词名句。
> 面向大模型、写作工具与内容平台的可核查文史引文引擎。

**在线体验：** <https://wenwen.aeyoome.com>
**Remote MCP 端点：** `https://wenwen.aeyoome.com/mcp`（Streamable HTTP）
**爱发电自助购卡（付款自动秒发卡密）：** <https://afdian.com/a/wenwenMCP?tab=shop>
**English Docs:** [English Quickstart & Overview](#english-quickstart--overview)

---

## 一、项目定位

「问问有文化」采用 **Open-Core** 模式：

- **开源（本仓库）**：MCP 接入协议、工具契约、适配层与调用示例。任何人可以审计请求/响应格式，也可以在自己的客户端里直接接入。
- **托管（项目方运营）**：商业合规纯净数据集市 `Mart-A`（去重后的约 60.3 万篇公版诗词与单篇诗文、2.49 万历史人物公版与 Wikidata CC0 基础档案、单篇诗文三字索引）与云端检索算力。数据体量大、需持续清洗与更新，因此不随仓库分发。

你不需要部署数据库，也不需要准备 GPU：把端点加进 MCP 客户端，或调用一次 REST API 即可。

---

## 二、核心工具（10 项只读确定性工具）

服务对外提供 5 项核心基线工具 + 5 项扩展集市工具（自动按配置解锁），返回统一信封：`status` / `data` / `locators`（出处锚点）/ `coverage_warning` / `meta`。

| 工具 | 作用 | 关键返回 |
| --- | --- | --- |
| `verify_quote` | 古诗文、名句的原文真伪、逐字错漏与作者归属核查 | `match_type`：`exact` / `fuzzy_diff` / `author_mismatch` / `not_found`；`diff_spans` 标注逐字差异；标准原文与出处 |
| `audit_cultural_text` | 长文/脚本综合文史体检（引文抽取 + 诗文/125部典籍核查 + 朝代/年号/纪年穿越检测 + 人物消歧/流派与意象画像） | 结构化 `issues`（含 `figure_dynasty_mismatch` / `figure_era_anachronism` / `figure_year_anachronism` / `cross_figure_anachronism`）、`audit_scope` 与 Markdown 报告 |
| `search_works` | 按作者、题名、朝代或正文关键词确定性检索公版诗词与单篇诗文 | 作品列表、120 字摘要、作品 ID 与数据库定位 |
| `get_person_profile` | 查询历史人物基础档案 | 朝代、字号、生卒（含 Wikidata CC0 校验）、籍贯、Wikidata QID、简介与代表作 |
| `check_entity_ambiguity` | 同名 / 同字号人物消歧 | 候选实体列表、Wikidata QID、生卒与作品数，用于二次确认 |

> **扩展集市工具（线上已全量开启）：** `verify_classic_quote`（125 部经史子集典籍原句核查）、`search_by_imagery`（72.3 万诗文意象交集检索）、`get_literary_school`（49 文学流派成员与书目）、`resolve_historical_place`（3,396 古今地名坐标对照）、`search_poetry_by_meaning`（BGE 语义意境检索）。

### `verify_quote` 的三种典型判定

- `exact`：引文与库中原文一致，且作者归属无误。
- `fuzzy_diff`：原文存在，但有个别字词错漏、异体字或标点差异；`diff_spans` 会逐字给出「输入 vs 标准原文」。
- `author_mismatch`：句子确实存在，但作者张冠李戴（例如把纳兰性德的词算到苏轼头上）。

---

## 三、零依赖快速接入

> 把 `YOUR_API_KEY` 替换为你的 `ww_live_...` 密钥（前往 [爱发电电铺](https://afdian.com/a/wenwenMCP?tab=shop) 自助购买，**付款后系统自动秒发卡密**）。MCP 握手（`initialize`）与工具列表拉取（`tools/list`）免费、不扣次；只有实际调用工具（`tools/call`）时扣减 1 次额度。

### 1. Claude Code（命令行）

```bash
claude mcp add --transport http wenwen-culture \
  https://wenwen.aeyoome.com/mcp \
  --header "Authorization: Bearer YOUR_API_KEY"
```

添加后运行 `claude mcp list` 确认连接状态。

### 2. Claude Desktop / Cursor

编辑 `claude_desktop_config.json`（Claude Desktop）或 `~/.cursor/mcp.json`（Cursor）：

```json
{
  "mcpServers": {
    "wenwen-culture": {
      "type": "http",
      "url": "https://wenwen.aeyoome.com/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_API_KEY"
      }
    }
  }
}
```

### 3. Cherry Studio

在「设置 → MCP 服务器 → 添加」中选择 **Streamable HTTP**：

- URL：`https://wenwen.aeyoome.com/mcp`
- Header：`Authorization: Bearer YOUR_API_KEY`

### 4. REST API（一卡双通）

同一枚 `ww_live_...` 密钥同时适用于 MCP 与 REST，无需分别购买。

```bash
curl -X POST https://wenwen.aeyoome.com/api/verify \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_API_KEY" \
  -d '{"text":"苏轼曾写过“人生若只如初见”"}'
```

返回会指出作者归属错误，并将原句定位到纳兰性德《木兰花·拟古决绝词柬友》（示例输出为节选）：

```json
{
  "status": "ok",
  "stats": { "total": 1, "author_mismatch": 1 },
  "items": [
    {
      "input_quote": "人生若只如初见",
      "match_type": "author_mismatch",
      "best_match": {
        "title": "木兰花·拟古决绝词柬友",
        "author": "纳兰性德",
        "dynasty": "清",
        "similarity": 1.0,
        "author_check": "mismatched"
      }
    }
  ]
}
```

> 提示：`/api/verify` 支持一次提交长文，服务会自动识别引号内的诗句及其前文中的作者，逐条返回核查结果。

### 5. 长文 / 脚本文史体检（`/api/audit`）

一次提交最长 8,000 字长文，自动抽取引号引文并同步核查诗文与 125 部典籍、人物消歧及显式指定地名，返回结构化问题清单、`audit_scope` 核查范围说明与 Markdown 体检报告（需 `ww_live_...` 密钥）：

```bash
curl -X POST https://wenwen.aeyoome.com/api/audit \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_API_KEY" \
  -d '{"text":"苏轼曾写过“人生若只如初见”，又如“学而时习之，不亦说乎”。","check_figures":["纳兰性德"],"check_places":["长安"]}'
```

### 6. 拍碑识篆 · 古文字闭集候选（`/api/zi/recognize`）

传入单字或整页碑帖/印章图片的 Base64（支持 `data:image/...;base64,...`，解码后上限 2MB），调用商用六书体（7,244 字）与 T4 自动框选引擎返回候选列表与字源演变深链（`mode` 可选 `single` / `detect`，仅供文化科普闭集候选参考，非学术考释结论）：

```bash
curl -X POST https://wenwen.aeyoome.com/api/zi/recognize \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_API_KEY" \
  -d '{"image_base64":"<BASE64_IMAGE>","mode":"single","top_k":5}'
```

### 7. 查询剩余额度

```bash
curl https://wenwen.aeyoome.com/api/quota \
  -H "Authorization: Bearer YOUR_API_KEY"
```

返回 `daily_used` / `daily_limit` / `total_used` / `total_quota` / `remaining_total`，**不扣次**。
MCP 客户端不会自动展示额度，建议在批量调用前后各查一次。

---

## 四、体验与商业授权

| 方案 | 适用场景 | 权益 | 价格 |
| --- | --- | --- | --- |
| **免费体验版** | 初次试用、偶发核查 | Web 端每日 3 次免费核查，次日 0 点重置 | 免费 |
| **Web 畅享口令卡** | 编辑、教师、自媒体 | 网页端每日最多 **50 次**请求（每次最多 20 处引文），支持长文批量粘贴 | ¥19.9 / 30 天 · ¥99 / 365 天 |
| **MCP / REST API 次卡包** | AI 应用、Agent、插件开发者 | 专属 `ww_live_...` 密钥；MCP + REST API 双端通用；次数用完为止，不设到期日 | ¥9.9 / 500 次（试用包） · ¥19.9 / 1,000 次（入门包） · ¥69 / 5,000 次（标准包） |
| **专业版 / 团队定制** | 内容平台、出版机构、企业内训 | 每日 2,000 次高并发配额 + 专属支持 | ¥199 / 月起 |
| **B 端离线数据包 / SDK 试点授权** | 教育硬件、展馆大屏、文创 SaaS | 15,236 商用古文字 SVG + 1,840 人工验收真碑字卡（曹全/怀素）+ 可选 v3.5/T4 离线 ONNX 引擎 | ¥2,900 起（联系 `dobguski@gmail.com`） |

**额度说明：** 网页卡 **50 次/日**；API 次卡：500 次档 100 次/日，1,000 次档 200 次/日，5,000 次档 1,000 次/日；总次数不设到期日。

**自助购买（推荐，付款自动秒发卡密）：** 前往爱发电电铺 <https://afdian.com/a/wenwenMCP?tab=shop> 选择网页畅享月/年卡或 MCP / REST API 次卡包，付款后系统自动秒发 `ww_web_...` 口令或 `ww_live_...` 密钥。

**备用人工通道 & 团队定制：** 如不便使用爱发电，可打开 <https://wenwen.aeyoome.com> 点击页脚「支付宝扫码（备用人工通道）」（或在「🔑 口令解锁」弹窗中展开支付宝收款码），扫码支付后将付款截图与所选方案发送至 `dobguski@gmail.com`，24 小时内人工发卡；专业版 / 团队定制需求亦可通过邮箱联系。

**计费说明：** MCP 握手（`initialize`）与工具列表拉取（`tools/list`）免费、不扣次；仅实际调用工具（`tools/call`）时扣减 1 次额度。REST API `/api/verify` 每次请求扣减 1 次（无论文中有无可核查引文）；单次请求最多核查 20 处引文，仍只扣 1 次。

---

## 五、开源与数据声明

- 本仓库公开的是**接入层与契约规范**：MCP 工具定义、请求/响应格式、客户端配置示例。你可以自由审计、集成与二次开发。
- **底层索引数据库与托管算力由项目方独立运营**，不包含在本仓库中；公开仓不含任何用户数据、密钥或生产环境配置。
- 商业托管数据集市严格执行 `LICENSE_PROFILE=commercial` 隔离边界：仅收录公有领域古典诗文原文、Wikidata（CC0 1.0）开放生卒校验及项目自研去重与清洗规则，不包含任何标注非商业许可（NC）的学术数据库表；部分历史人物简注参考中文维基百科（CC BY-SA 4.0，详见 [NOTICE](NOTICE)）。
- 诗词、古籍原文的著作权状态依各自来源而定；本项目仅提供检索与比对能力，不对引文的最终使用授权负责。

**许可证：** 源代码采用 **Apache-2.0**（见 [LICENSE](LICENSE)）；底层数据与托管服务不在许可范围内（见 [NOTICE](NOTICE)）。
服务条款与隐私政策见 [TERMS.md](TERMS.md) / [PRIVACY.md](PRIVACY.md)——两者为上线模板，正式使用前需替换占位符并由运营方法务复核。

---

## 本地开发（可选）

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -r requirements.txt

# 配置数据库路径、时区与购买入口
copy config\.env.example config\.env
uvicorn src.verify_api.app:app --reload --port 8000
```

推荐通过环境变量 `WENWEN_MART_DB`（商业单库 `wenwen_mart_a.db`）与 `WENWEN_TRIGRAM_DB`（单篇诗文三字索引 `quote_trigram_poetry.db`）指定数据路径；未配置时兼容回退 `config/.env` 中的 `WORKS_DB_PATH` / `POEMS_DB_PATH`。
网页端购买入口由 `WENWEN_BUY_URL` / `WENWEN_BUY_QR_URL` / `WENWEN_ALIPAY_QR_URL` 注入；`WENWEN_BUY_URL` 留空时默认指向爱发电电铺 `https://afdian.com/a/wenwenMCP?tab=shop`（付款自动秒发卡密），同时保留内置支付宝收款码 `/alipay-qr.jpg` 作为备用人工通道。

> **注意**：本仓库**不包含数据库文件**。克隆后若没有自备数据快照，`verify_quote` 等工具无法运行；
> 可以直接使用托管端点 `https://wenwen.aeyoome.com/mcp`，或向项目方申请数据授权。

提交或公开前建议运行隐私红线检查：

```bash
# 复制示例并按需填入真实 IP / 密钥前缀 / 口令
copy config\privacy_denylist.example.txt config\privacy_denylist.txt
python scripts/privacy_check.py
```

---

## English Quickstart & Overview

**Wenwen Culture MCP** (`wenwen-core-mcp`) is a deterministic, read-only **Classical Chinese poetry & quote verification MCP server** built to stop LLMs from fabricating or misattributing classical Chinese quotes.

- **Web App (3 free checks/day):** <https://wenwen.aeyoome.com>
- **Remote MCP Endpoint (Streamable HTTP):** `https://wenwen.aeyoome.com/mcp`
- **Instant Self-Service API Keys & Web Passes (Afdian Shop):** <https://afdian.com/a/wenwenMCP?tab=shop> *(automated instant key delivery upon payment)*
- **Data Scope (Commercial-Safe Open-Core):** ~603K deduplicated public-domain classical Chinese poems & literary works and ~24.9K historical figure profiles (public-domain texts + Wikidata CC0; zero NC-licensed tables). Source code is Apache-2.0; hosted index & compute are operated by the maintainer.

### Core MCP Tools (5 Core + 5 Extended Deterministic Read-Only Tools)

| Tool | Purpose | Key Output |
| --- | --- | --- |
| `verify_quote` | Verify Classical Chinese quote authenticity, character-level diffs, and author attribution | `match_type` (`exact` / `fuzzy_diff` / `author_mismatch` / `not_found`), `diff_spans`, canonical text & source locators |
| `audit_cultural_text` | Long-text / script cultural audit (quotes across poems & 125 classics, dynasty/era/year anachronism detection, figure disambiguation & imagery/school profile) | Structured `issues`, `audit_scope` boundary note & Markdown report |
| `search_works` | Search public-domain poems & literary works by author, title, dynasty, or keywords | Work list, 120-char excerpts, work IDs & source locators |
| `get_person_profile` | Look up historical figure baseline profiles | Dynasty, courtesy/art names, lifespan (Wikidata CC0 checked), birthplace, QID, bio & representative works |
| `check_entity_ambiguity` | Disambiguate historical figures sharing the same name or alias | Candidate list with Wikidata QID, lifespan & work counts |

> **Extended hosted tools:** `verify_classic_quote`, `search_by_imagery`, `get_literary_school`, `resolve_historical_place`, `search_poetry_by_meaning`. Plus REST `POST /api/audit` and `POST /api/zi/recognize`.

### Quickstart Snippets (Zero Local Setup)

> Purchase a dual-use `ww_live_...` API key (works on both MCP & REST, never expires) via **Afdian Self-Service Shop** (<https://afdian.com/a/wenwenMCP?tab=shop>, instant automated delivery: Trial 500 calls ¥9.9 / Starter 1,000 calls ¥19.9 / Standard 5,000 calls ¥69; Web Passes ¥19.9/30d or ¥99/365d; Pro/Team from ¥199/mo). MCP `initialize` and `tools/list` are free (0 credits); only `tools/call` consumes 1 credit. Manual Alipay backup & enterprise inquiries: `dobguski@gmail.com`.

#### Claude Code (CLI)

```bash
claude mcp add --transport http wenwen-culture \
  https://wenwen.aeyoome.com/mcp \
  --header "Authorization: Bearer YOUR_API_KEY"
```

#### Cursor / Claude Desktop (`~/.cursor/mcp.json` or `claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "wenwen-culture": {
      "type": "http",
      "url": "https://wenwen.aeyoome.com/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_API_KEY"
      }
    }
  }
}
```

#### Cherry Studio

Go to **Settings → MCP Servers → Add**, select **Streamable HTTP**:

- **URL:** `https://wenwen.aeyoome.com/mcp`
- **Header:** `Authorization: Bearer YOUR_API_KEY`

#### REST API (Same `ww_live_...` Key)

```bash
curl -X POST https://wenwen.aeyoome.com/api/verify \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_API_KEY" \
  -d '{"text":"苏轼曾写过“人生若只如初见”"}'

# Check remaining quota (0 credits consumed)
curl https://wenwen.aeyoome.com/api/quota \
  -H "Authorization: Bearer YOUR_API_KEY"
```

---

© 问问有文化 · 让每一次引用都有出处
