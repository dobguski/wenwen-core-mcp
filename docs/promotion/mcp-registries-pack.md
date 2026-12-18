# 问问有文化（Wenwen Culture）· MCP 广场与生态目录上架材料包

> 本文档为可直接复制提交的 **全渠道 MCP 上架与工作流接入材料包**，覆盖 **国内 3 大生态渠道**（魔搭 ModelScope MCP 广场、Cherry Studio 社区、Dify / Coze 工作流模板）与 **国际 6 大 MCP 目录**（Official MCP Registry、Smithery.ai、Glama.ai、mcp.so、PulseMCP、Cursor Directory）。
>
> **严守红线**：文内所有配置均使用 `YOUR_API_KEY` 占位符，不含任何真实密钥、私密口令或未验证性能数字。

---

## 一、统一核心档案与可复用素材（Single Source of Truth）

### 1.1 项目基础事实

| 字段 | 标准值 |
| --- | --- |
| 中文名称 | 问问有文化 · 古诗文引文核查 MCP |
| 英文名称 | Wenwen Culture — Classical Chinese Quote Verifier MCP |
| 服务标识符（Slug / Server ID） | `wenwen-culture`（官方 Registry 命名空间：`io.github.dobguski/wenwen-core-mcp`） |
| 在线体验（Web UI） | `https://wenwen.aeyoome.com`（每日 3 次免费核查，免注册即用） |
| Remote MCP 端点 | `https://wenwen.aeyoome.com/mcp` |
| 传输协议（Transport） | Streamable HTTP |
| 鉴权方式 | `Authorization: Bearer YOUR_API_KEY`（亦支持 `X-API-Key: YOUR_API_KEY`，密钥格式 `ww_live_...`） |
| REST API（一卡双通） | `POST https://wenwen.aeyoome.com/api/verify`（长文自动抽取并核查最多 20 处引文）、`GET https://wenwen.aeyoome.com/api/quota`（查余量不扣次） |
| 开源仓库（GitHub） | `https://github.com/dobguski/wenwen-core-mcp` |
| 开源模式与许可证 | Open-Core：接入契约、MCP Server 适配层与调用示例采用 **Apache-2.0**；商业合规数据集市 `Mart-A` 与云端算力由项目方托管运营 |
| 数据规模与商业合规 | 去重后 **60.3 万篇** 公版诗词与单篇诗文 + **2.49 万** 历史人物基础档案（含 Wikidata CC0 生卒校验）+ 单篇诗文三字索引；严格执行 `LICENSE_PROFILE=commercial`，**零 NC（非商业许可）学术数据库污染** |
| 自助购卡商店（爱发电，已通过认证） | `https://afdian.com/a/wenwenMCP?tab=shop`（6 款一次性自动发卡商品已全部上线） |
| 透明定价 | Web 口令卡：月卡 ¥19.9 / 年卡 ¥99；MCP/REST API 次卡（不设到期日）：500 次 ¥9.9 / 1,000 次 ¥19.9 / 5,000 次 ¥69；专业版：¥199/月起 |
| 计费规则 | MCP 握手（`initialize`）与拉取工具列表（`tools/list`）**免费不扣次**；仅 `tools/call` 扣 1 次；REST `/api/verify` 单次最多核查 20 处引文仍只扣 1 次 |

### 1.2 核心 4 个确定性只读工具（Baseline Tools）

| 工具名 | 核心能力 | 关键参数 | 典型返回要点 |
| --- | --- | --- | --- |
| `verify_quote` | 核查古诗文、名句的原文真伪、逐字错漏与作者归属 | `quote`（必填）、`claimed_author`、`claimed_title`、`top_k` | `match_type`（`exact` / `fuzzy_diff` / `author_mismatch` / `not_found`）、`diff_spans` 逐字差异、标准原文与出处锚点 |
| `search_works` | 按作者、题名、朝代或正文关键词确定性检索公版诗词与单篇诗文 | `query`、`author`、`title`、`dynasty`、`limit` | 作品列表、120 字摘要、作品 ID 与出处定位 |
| `get_person_profile` | 查询历史人物基础档案 | `name`（必填）、`dynasty`、`figure_id` | 朝代、字号、生卒（Wikidata CC0 校验）、籍贯、Wikidata QID、简介与代表作 |
| `check_entity_ambiguity` | 同名 / 同字号历史人物消歧 | `name`（必填）、`limit` | `is_ambiguous`、候选实体列表（Wikidata QID、生卒、作品数） |

---

### 1.3 双语标题、短描述与长描述（直接复制使用）

#### 中文版
- **短标题（≤20 字）**：问问有文化 · 古诗文引文核查 MCP
- **副标题 / 一句话标语（≤35 字）**：60.3 万篇公版诗词确定性核查，让 AI 写古诗文不再张冠李戴与胡诌原句
- **短描述（≤120 字）**：
  > 面向大模型与 AI Agent 的确定性古诗文引文核查 Remote MCP。基于 60.3 万篇去重公版诗词与 2.49 万历史人物商业纯净库，提供原文真伪与逐字查错、作者纠偏、作品检索及同名消歧 4 个只读工具，零部署直连。
- **长描述（适用广场详情页 / Markdown 正文）**：
  > **问问有文化（Wenwen Culture）** 是一款专为大模型、写作助手与内容审校工作流打造的 **确定性只读古诗文引文核查 Remote MCP 服务**。
  >
  > 大模型在生成或引用中国古典诗词时，常出现“张冠李戴”（如把纳兰性德《木兰花》“人生若只如初见”归给苏轼）、“一字之差”或凭空捏造名句等幻觉问题。本服务不依赖模型二次猜测，而是基于 **60.3 万篇去重公版诗词与单篇诗文**、**2.49 万历史人物基础档案（含 Wikidata CC0 生卒校验）** 与三字倒排索引，通过 4 个确定性只读工具提供可溯源核查：
  >
  > 1. `verify_quote`：逐字核查引文真伪与作者归属，精准输出 `exact` / `fuzzy_diff` / `author_mismatch` / `not_found` 及 `diff_spans` 逐字差异与出处锚点；
  > 2. `search_works`：按作者、题名、朝代或正文关键词确定性检索公版作品；
  > 3. `get_person_profile`：查询历史人物朝代、字号、生卒年份、籍贯、Wikidata QID 与代表作；
  > 4. `check_entity_ambiguity`：对同名或同字号历史人物进行实体消歧。
  >
  > **核心特性：**
  > - **零部署接入**：原生 Streamable HTTP 托管端点 `https://wenwen.aeyoome.com/mcp`，支持 Claude Code、Claude Desktop、Cursor、Cherry Studio、Dify 等客户端，无需自建数据库或 GPU。
  > - **商业合规纯净源**：严格隔离非商业（NC）学术数据库，采用 Open-Core（Apache-2.0 开源契约 + 托管商业合规库）模式，可放心集成至商业内容平台与企业应用。
  > - **透明计费**：`initialize` 与 `tools/list` 免费不扣次；Web 端提供每日 3 次免费体验，API/MCP 一卡双通、次卡不设到期日。

#### English Version
- **Short Title**: Wenwen Culture — Classical Chinese Quote Verifier MCP
- **Tagline (≤100 chars)**: Deterministic MCP server to verify Classical Chinese poetry quotes & prevent LLM hallucinations.
- **Short Description (≤160 chars)**:
  > Remote Streamable HTTP MCP server for deterministic verification of Classical Chinese quotes, authors, and historical figures across 603K public-domain works.
- **Long Description (for Registry / Directory Pages)**:
  > **Wenwen Culture** is a deterministic, read-only **Remote Streamable HTTP MCP server** built to eliminate LLM hallucinations when quoting Classical Chinese poetry and prose.
  >
  > LLMs frequently misattribute famous lines (e.g., attributing Nalan Xingde's *"人生若只如初见"* to Su Shi), alter single characters, or fabricate non-existent verses. Instead of asking another LLM to guess, Wenwen Culture runs deterministic index lookups against a commercially clean dataset (**603,000+ deduplicated public-domain Classical Chinese works** and **24,900+ historical figure profiles** cross-checked with Wikidata CC0, zero NC-licensed academic data pollution).
  >
  > **4 Deterministic Read-Only Tools:**
  > - `verify_quote`: Verifies quote authenticity, character-level typos (`diff_spans`), and author attribution (`exact` / `fuzzy_diff` / `author_mismatch` / `not_found`) with source locators.
  > - `search_works`: Searches public-domain poetry and essays by author, title, dynasty, or body text.
  > - `get_person_profile`: Retrieves structured historical figure profiles (dynasty, courtesy/art names, birth/death years via Wikidata CC0, birthplace, QID, notable works).
  > - `check_entity_ambiguity`: Disambiguates historical figures sharing the same name or courtesy name.
  >
  > **Why Developers Use It:**
  > - **Zero local setup**: Connect directly to `https://wenwen.aeyoome.com/mcp` via Streamable HTTP (works with Claude Code, Claude Desktop, Cursor, Cherry Studio, Dify).
  > - **Open-Core (Apache-2.0)**: Transparent protocol contracts and schemas in GitHub; managed dataset and cloud compute hosted centrally.
  > - **Fair metering**: `initialize` and `tools/list` are free; quota is only consumed on `tools/call`. Same API key works on both MCP and REST API (`/api/verify`). Try free 3x/day on the web at `https://wenwen.aeyoome.com`.

#### 标签 / 关键词（Tags）
- **中文标签**：`古诗文核查`、`防幻觉`、`文史查证`、`诗词检索`、`事实核查`、`内容审校`、`中文大模型`、`Streamable HTTP`、`确定性检索`
- **English Tags**：`classical-chinese`, `fact-checking`, `hallucination-detection`, `poetry`, `citation-verification`, `chinese-literature`, `streamable-http`, `remote-mcp`, `deterministic`, `read-only`

---

### 1.4 通用 Streamable HTTP 配置 JSON 模板

#### 标准客户端配置（Claude Desktop / Cursor / 通用 MCP 客户端）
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

#### Claude Code 命令行一键接入
```bash
claude mcp add --transport http wenwen-culture \
  https://wenwen.aeyoome.com/mcp \
  --header "Authorization: Bearer YOUR_API_KEY"
```

---

### 1.5 Icon 与 Banner 视觉文案规范（供制图 / 上传封面使用）

- **方形 Icon（建议 512×512 PNG，透明或深墨绿/宣纸底）**：
  - 视觉意象：印章风“问”字或朱砂方印 + 极简对勾（✓）徽章，体现“古典文史 × 确定性核查”。
  - 配色参考：墨黑 `#1C1F24`、宣纸米白 `#F7F4EC`、朱砂印泥红 `#B83B2A`、核验青绿 `#1F7A5C`。
- **横版 Banner / OG 封面（建议 1280×640 或 1200×630 PNG）**：
  - **中文主标题**：让 AI 引用古诗文，不再张冠李戴
  - **中文副标题**：60.3 万篇公版诗词 × 2.49 万历史人物 · 确定性只读 Remote MCP
  - **中文角标文案**：`Streamable HTTP` ｜ `零部署直连` ｜ `商业合规无 NC`
  - **英文主标题**：Stop LLM Hallucinations on Classical Chinese Quotes
  - **英文副标题**：Deterministic Quote & Author Verification MCP · 603K Public-Domain Works
  - **英文角标文案**：`Remote Streamable HTTP` · `4 Read-Only Tools` · `Open-Core Apache-2.0`
  - **Banner 核心视觉对比卡片（右侧示意）**：
    - 输入：`苏轼：“人生若只如初见”`
    - 输出徽章：`author_mismatch` → 实为 **清 · 纳兰性德**《木兰花·拟古决绝词柬友》

---

## 二、国内生态渠道上架包（3 大平台）

### 渠道 1：魔搭 ModelScope MCP 广场

- **提交入口**：`https://www.modelscope.cn/mcp`（登录魔搭账号 → 点击右上角「提交 MCP」/「发布服务」→ 选择 **Remote / Streamable HTTP** 类型）
- **表单填写对照**：
  - **服务名称**：`问问有文化 · 古诗文引文核查`
  - **英文标识（Slug）**：`wenwen-culture`
  - **一句话简介**：基于 60.3 万篇公版诗词与 2.49 万历史人物的确定性只读引文核查 MCP，专治大模型古诗文错引、错字与张冠李戴。
  - **分类建议**：内容安全与事实核查 / 知识检索 / 中文垂类工具
  - **标签**：`古诗文核查`、`防幻觉`、`诗词检索`、`事实核查`、`Streamable HTTP`
  - **开源仓库 URL**：`https://github.com/dobguski/wenwen-core-mcp`
  - **服务官网 URL**：`https://wenwen.aeyoome.com`
  - **传输协议**：`Streamable HTTP`
  - **Endpoint URL**：`https://wenwen.aeyoome.com/mcp`
  - **鉴权配置提示**：需用户在客户端或魔搭凭证配置中填入请求头 `Authorization: Bearer YOUR_API_KEY`（前往 `https://afdian.com/a/wenwenMCP?tab=shop` 自助获取 `ww_live_...` 次卡密钥，或先在 `https://wenwen.aeyoome.com` 免费体验 Web 版每日 3 次）
- **魔搭详情页推荐配置代码段**：
```json
{
  "mcpServers": {
    "wenwen-culture": {
      "type": "streamableHttp",
      "url": "https://wenwen.aeyoome.com/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_API_KEY"
      }
    }
  }
}
```
  > 注：部分客户端字段名为 `"type": "http"`，若魔搭广场自动生成配置模板支持自定义，优先按广场规范选择 Streamable HTTP 字段名，并在详情说明中同时注明兼容 `"type": "http"`。
- **上架步骤与核验清单**：
  - [ ] 准备 512×512 方形 Icon 与 1280×640 中文 Banner
  - [ ] 确认 `https://wenwen.aeyoome.com/mcp` 可正常响应 `initialize` 与 `tools/list`
  - [ ] 粘贴「1.3 中文长描述」与 4 个工具参数说明，补充 `苏轼→纳兰性德` 典型示例
  - [ ] 在魔搭后台填写获取 API Key 的指引链接（Web 体验 + 爱发电自助商店）
  - [ ] 提交后使用测试账号在魔搭广场页面发起一次在线连通测试并截图存档

---

### 渠道 2：Cherry Studio 社区（内置 MCP 配置 + 社区推荐帖）

- **提交 / 发布入口**：
  - Cherry Studio GitHub Discussions（MCP 分享板块）：`https://github.com/CherryHQ/cherry-studio/discussions`
  - Cherry Studio 官方文档 / 社区精选提交（如开启社区 PR/Issue 征集）：`https://docs.cherry-ai.com`
- **Cherry Studio 图形化配置步骤（供直接贴入社区帖与用户教程）**：
  1. 打开 Cherry Studio → 点击左下角 **设置（Settings）** → **MCP 服务器** → 点击 **添加服务器**；
  2. 填写以下配置：
     - **名称**：`问问有文化（wenwen-culture）`
     - **类型（Type）**：选择 **可流式传输的 HTTP（Streamable HTTP）**
     - **URL**：`https://wenwen.aeyoome.com/mcp`
     - **请求头（Headers）**：
       ```text
       Authorization=Bearer YOUR_API_KEY
       ```
       （JSON 格式客户端则为 `{"Authorization": "Bearer YOUR_API_KEY"}`）
  3. 点击保存并开启开关，看到工具列表自动拉取 4 个工具（`verify_quote`、`search_works`、`get_person_profile`、`check_entity_ambiguity`）即接入成功（拉取工具列表免费不扣次）。
- **社区分享帖标题（可直接发帖）**：
  > 【Remote MCP 分享】问问有文化：零部署 Streamable HTTP 古诗文核查 MCP，专治大模型写古诗张冠李戴与错字（60.3 万篇公版诗词）
- **推荐系统提示词（System Prompt，配合 Cherry Studio 助手使用）**：
  > 当回答或撰写的文本中涉及中国古典诗词名句、典故出处或历史人物生平与作品归属时，必须先调用 `verify_quote` 或 `get_person_profile` 核查原文与作者。如返回 `author_mismatch` 或 `fuzzy_diff`，请按标准原文修正后再输出；如返回 `not_found`，明确提示用户暂未收录、请谨慎引用，禁止自行编造出处。
- **上架步骤与核验清单**：
  - [ ] 在本地 Cherry Studio 实测一次 Streamable HTTP 添加并截 2 张图（配置弹窗图 + 对话中触发 `verify_quote` 纠错 `苏轼→纳兰性德` 的结果图）
  - [ ] 截图前打码/隐去真实 API Key
  - [ ] 在 GitHub Discussions 发布社区帖，附带免费 Web 体验链接与开源契约仓库地址
  - [ ] 在帖末收集 Cherry Studio 用户对工具提示词与报错信息的反馈

---

### 渠道 3：Dify / Coze（扣子）工作流模板说明

> Dify 与 Coze 的核心受众是企业内容团队、自媒体自动化运营者与教育场景搭建者。推荐采用 **“一卡双通”双路径**：支持 Remote Streamable HTTP 的版本直接挂 MCP；低代码可视化工作流则直接用 **HTTP 请求 / 自定义插件** 调 `POST https://wenwen.aeyoome.com/api/verify`（单次请求自动扫描整篇文章最多 20 处引文，仅扣 1 次额度，性价比最高）。

#### 3A. Dify 接入与工作流模板
- **入口**：Dify 控制台 → **工具（Tools）** → **MCP**（添加 Remote Streamable HTTP）或 **自定义工具（Custom Tool / OpenAPI）**；社区分享可发布至 Dify GitHub Discussions / 官方 Discord / 模板分享社区。
- **方式一：Dify 原生 MCP（Streamable HTTP）配置**：
  - Server URL：`https://wenwen.aeyoome.com/mcp`
  - Authentication / Header：`Authorization: Bearer YOUR_API_KEY`
  - 适用场景：Agent 对话节点自动按需调用 `verify_quote`、`search_works`、`get_person_profile`、`check_entity_ambiguity`。
- **方式二：Dify 自定义工具 OpenAPI 3.0 Schema（直接复制导入，零代码）**：
```yaml
openapi: 3.1.0
info:
  title: Wenwen Culture Quote Verifier API
  description: 问问有文化古诗文引文批量核查 API（支持整篇长文自动抽取并逐条核查最多 20 处引文）
  version: 1.0.0
servers:
  - url: https://wenwen.aeyoome.com
paths:
  /api/verify:
    post:
      operationId: verifyArticleQuotes
      summary: 核查文章中的古诗文引文真伪、逐字错漏与作者归属
      requestBody:
        required: true
        content:
          application/json:
            schema:
              type: object
              required:
                - text
              properties:
                text:
                  type: string
                  description: 待核查的完整文章或段落文本（最多 5000 字）
      responses:
        "200":
          description: 核查结果 JSON（包含 stats 与每条引文的 match_type、best_match、diff_spans）
```
  - 鉴权设置：鉴权类型选 `API Key` → Header 名称 `Authorization` → 值 `Bearer YOUR_API_KEY`。
- **Dify 模板编排（4 节点「AI 写稿防社死审校流」）**：
  1. **开始节点**：输入 `draft_text`（待发文章/推文草稿）
  2. **HTTP 请求 / 自定义工具节点**：调用 `POST https://wenwen.aeyoome.com/api/verify`，传入 `{"text": "{{#start.draft_text#}}"}`
  3. **条件分支节点**：检查返回中 `stats.author_mismatch > 0` 或 `stats.fuzzy_diff > 0` 或 `stats.not_found > 0`
  4. **LLM 修订汇总节点**：仅基于工具返回的 `best_match.canonical_segment`、`best_match.author` 与 `diff_spans` 生成《逐条修订建议表》与修正后终稿（严禁 LLM 自行脑补未查到的出处）。

#### 3B. Coze（扣子）插件与工作流模板
- **入口**：扣子空间（`https://www.coze.cn` / `https://www.coze.com`）→ **插件（Plugins）** → **创建插件** → 选择 **通过现有服务创建（URL / JSON 导入）**。
- **插件基础配置**：
  - **插件名称**：`问问有文化古诗文核查`
  - **插件描述**：自动核查文本中的古诗文名句错字、作者张冠李戴与原句出处，基于 60.3 万篇公版诗词纯净库。
  - **服务 URL**：`https://wenwen.aeyoome.com`
  - **Header 列表**：`Authorization` = `Bearer YOUR_API_KEY`（配置为安全参数/Service Token）
  - **核心工具端点**：`POST /api/verify`，Body 参数 `text`（String，必填）
- **Coze 模板编排（3 节点「公众号/小红书发文前 3 秒自查 Bot」）**：
  1. 用户发送整篇草稿 → 2. 调用 `verifyArticleQuotes` 插件拿到结构化核查结果 → 3. 代码/卡片模板渲染为「✅ 原文无误 / ⚠️ 发现错字 / ❌ 作者张冠李戴」清单并给出标准出处。
- **Dify / Coze 上架核验清单**：
  - [ ] 导出 Dify DSL（`.yml`，确保导出前清空所有个人 API Key！）与 Coze 工作流截图
  - [ ] 使用「苏轼写过“人生若只如初见”」和含错字的诗句各跑通一次端到端测试
  - [ ] 在 Dify 社区帖与扣子模板商店说明页附上自助购卡入口 `https://afdian.com/a/wenwenMCP?tab=shop`

---

## 三、国际 MCP 目录与生态上架包（6 大平台）

> **推荐提交顺序**：**优先发布 Official MCP Registry**（作为上游权威源，PulseMCP 等多家目录会自动同步），随后按 Glama.ai → mcp.so → Cursor Directory → Smithery.ai 顺序逐一提交与认领。

---

### 渠道 4：Official MCP Registry（上游权威源）

- **官方入口**：`https://registry.modelcontextprotocol.io` / `https://github.com/modelcontextprotocol/registry`
- **提交方式**：通过官方 CLI 工具 `mcp-publisher` 发布项目根目录的 `server.json`（采用 GitHub 身份验证命名空间 `io.github.dobguski/wenwen-core-mcp`，或通过域名 DNS/HTTP 验证自定义域名命名空间）。
- **可直接使用的 `server.json` 模板**（正式发布时放入仓库根目录后执行 `mcp-publisher publish`）：
```json
{
  "$schema": "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json",
  "name": "io.github.dobguski/wenwen-core-mcp",
  "title": "Wenwen Culture — Classical Chinese Quote Verifier",
  "description": "Deterministic read-only MCP server to verify Classical Chinese poetry quotes, typos, author attribution, and historical figure profiles across 603K public-domain works.",
  "version": "0.1.0",
  "repository": {
    "url": "https://github.com/dobguski/wenwen-core-mcp",
    "source": "github"
  },
  "websiteUrl": "https://wenwen.aeyoome.com",
  "remotes": [
    {
      "type": "streamable-http",
      "url": "https://wenwen.aeyoome.com/mcp",
      "headers": [
        {
          "name": "Authorization",
          "description": "Bearer API key (format: Bearer YOUR_API_KEY). Get a key at https://afdian.com/a/wenwenMCP?tab=shop",
          "isRequired": true,
          "isSecret": true
        }
      ]
    }
  ]
}
```
- **发布命令步骤**：
  ```bash
  # 1. 安装或构建官方 mcp-publisher CLI（参考 github.com/modelcontextprotocol/registry）
  # 2. 使用仓库所属 GitHub 账号登录认证
  mcp-publisher login github
  # 3. 校验并发布 server.json
  mcp-publisher publish
  ```
- **核验清单**：
  - [ ] 在发布前检查官方最新 `server.schema.json` 版本号与 `headers` 字段校验规则（运行 `mcp-publisher validate`）
  - [ ] 确认 `version` 与仓库 `pyproject.toml`（`0.1.0`）保持一致
  - [ ] 确认 `https://wenwen.aeyoome.com/mcp` 公网 HTTPS 证书有效且正常响应
  - [ ] 发布后在 `https://registry.modelcontextprotocol.io` 搜索 `io.github.dobguski/wenwen-core-mcp` 确认索引生效

---

### 渠道 5：Smithery.ai

- **官方入口**：`https://smithery.ai`（点击「Publish / Add Server」或查看平台最新 Remote Directory 提交入口）
- **平台现状提示**：Smithery 已从旧版托管代理模式转向公开直连目录模式；提交时请选择 **Remote / External Streamable HTTP URL**，切勿配置为需 Smithery 代为容器化构建本地数据库（因本仓库为 Open-Core，数据库由 `wenwen.aeyoome.com` 独立托管）。
- **填写内容**：
  - **Server Name**：`Wenwen Culture (Classical Chinese Quote Verifier)`
  - **Repository URL**：`https://github.com/dobguski/wenwen-core-mcp`
  - **Remote Endpoint URL**：`https://wenwen.aeyoome.com/mcp`
  - **Transport**：`Streamable HTTP`
  - **Auth Header**：`Authorization: Bearer YOUR_API_KEY`
  - **Short / Long Description**：粘贴「1.3 English Version」
  - **Tags**：`classical-chinese`, `fact-checking`, `hallucination-detection`, `poetry`, `remote-mcp`
- **核验清单**：
  - [ ] 登录 GitHub 关联 Smithery 账号
  - [ ] 确认提交模式为 Remote Streamable HTTP 直连，而非本地 Docker 构建
  - [ ] 在目录详情页注明 Web 免费体验（3 次/天）与爱发电自助购卡地址
  - [ ] 提交后确认页面展示的端点 URL 与 4 个工具描述完整无误

---

### 渠道 6：Glama.ai

- **官方入口**：`https://glama.ai/mcp/servers`（点击「Add Server」提交 GitHub 仓库或 Remote Server，收录后点击「Claim Server」认领）
- **填写内容**：
  - **Repository URL**：`https://github.com/dobguski/wenwen-core-mcp`
  - **Server Type**：Remote MCP Server（Streamable HTTP）
  - **Endpoint**：`https://wenwen.aeyoome.com/mcp`
  - **Title**：`Wenwen Culture — Classical Chinese Quote Verifier MCP`
  - **Description**：粘贴「1.3 English Version」
  - **License**：`Apache-2.0`（Open-Core，在说明中标注底层托管数据独立运营）
  - **Categories / Tags**：`Knowledge & Memory`, `Fact Checking`, `Search`, `Chinese Literature`
- **Glama 特别注意事项**：
  - Glama 会自动解析 GitHub 仓库 README 并评估是否可构建；请在认领后的 Server 页面说明：**本服务为托管 Remote Streamable HTTP MCP，免本地部署、无需下载数据库**，避免自动评测将其误判为缺少本地依赖。
- **核验清单**：
  - [ ] 在 `https://glama.ai/mcp/servers` 提交仓库地址
  - [ ] 用 GitHub 账号认领（Claim）该条目，补充 Remote Endpoint 与工具列表说明
  - [ ] 上传 Icon 并确认主页链接指向 `https://wenwen.aeyoome.com`

---

### 渠道 7：mcp.so

- **官方入口**：`https://mcp.so/submit`（或首页右上角「Submit」）
- **填写内容**：
  - **Name**：`Wenwen Culture — Classical Chinese Quote Verifier`
  - **Type / Hosting**：Remote / Hosted（Streamable HTTP）
  - **Homepage URL**：`https://wenwen.aeyoome.com`
  - **GitHub Repository**：`https://github.com/dobguski/wenwen-core-mcp`
  - **Server URL**：`https://wenwen.aeyoome.com/mcp`
  - **Short Description**：粘贴「1.3 English Short Description」（可附一行中文副标：`中文古诗文引文真伪与作者归属确定性核查 MCP`）
  - **Detailed Description & Config JSON**：粘贴「1.3 English Long Description」+「1.4 标准客户端配置 JSON」
  - **Tags**：`fact-checking`, `poetry`, `classical-chinese`, `citation-verification`, `remote-mcp`
- **核验清单**：
  - [ ] 在提交页勾选 Remote Server 分类
  - [ ] 核对 JSON 代码块中仅含占位符 `YOUR_API_KEY`
  - [ ] 提交免费审核队列并记录提交日期（通常数日内索引）

---

### 渠道 8：PulseMCP

- **官方入口**：`https://www.pulsemcp.com/servers`（提交页 `https://www.pulsemcp.com/submit`）
- **平台同步机制提示**：PulseMCP 正在全面对接 **Official MCP Registry** 自动同步机制（人工直交表单可能间歇暂停）。因此：
  1. **首要动作**：完成 **渠道 4（Official MCP Registry）** 发布，等待 PulseMCP 自动拉取；
  2. **补充动作**：若 `https://www.pulsemcp.com/submit` 处于开放状态，可同步提交一次基础元数据加速收录。
- **提交元数据（如需人工补充）**：
  - **Server Name**：`Wenwen Culture`
  - **GitHub URL**：`https://github.com/dobguski/wenwen-core-mcp`
  - **Remote Endpoint**：`https://wenwen.aeyoome.com/mcp`（Streamable HTTP）
  - **One-liner**：Deterministic read-only MCP server for verifying Classical Chinese quotes, character diffs, and author attribution across 603K public-domain works.
  - **Commercial / Auth Note**：Open-Core (Apache-2.0 contract). Hosted API requires Bearer key (one-time quota packs from ¥9.9); free 3/day web check at `https://wenwen.aeyoome.com`.
- **核验清单**：
  - [ ] 确认 Official MCP Registry 已成功上线
  - [ ] 3–7 天后在 `https://www.pulsemcp.com/servers` 搜索 `wenwen` 确认自动收录状态
  - [ ] 若未自动收录，检查 `pulsemcp.com/submit` 是否开放并补交

---

### 渠道 9：Cursor Directory

- **官方入口**：`https://cursor.directory/mcp`（点击「Submit / Add MCP」；或其开源仓库提交入口）
- **填写内容**：
  - **Title**：`Wenwen Culture (Classical Chinese Quote Verifier)`
  - **Category**：`Data & Knowledge` / `Writing & Fact-Checking`
  - **Short Description**：Verify Classical Chinese poetry quotes, typos, and author attribution deterministically via Streamable HTTP MCP (603K public-domain works).
  - **Install Config（`~/.cursor/mcp.json`）**：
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
- **附赠 Cursor Rule 片段（可一并提交或贴于简介中，提升开发者转化率）**：
```markdown
When writing or editing content containing Classical Chinese quotes, poems, or historical figure attributions:
1. Always call `verify_quote` from the `wenwen-culture` MCP server before finalizing the quote.
2. If `match_type` is `author_mismatch` or `fuzzy_diff`, correct the text using `best_match.canonical_segment` and `best_match.author`.
3. If `match_type` is `not_found`, flag the quote for manual review instead of inventing a source.
```
- **核验清单**：
  - [ ] 在 Cursor IDE 中实测 `~/.cursor/mcp.json` 连接成功且显示 4 个工具为绿灯
  - [ ] 上传方形 Icon 并填写 GitHub 仓库与 `https://wenwen.aeyoome.com` 官网链接
  - [ ] 提交后验证页面一键复制的 JSON 语法合法、无真实密钥泄露

---

## 四、全渠道提交前总检清单与进度追踪表

### 4.1 提交前必做技术自检（全部打勾后再集中外发）
- [ ] **隐私红线扫描**：在仓库根目录运行 `python scripts/privacy_check.py`，确认输出 `CLEAN`；
- [ ] **端点可用性验证**：确认 `https://wenwen.aeyoome.com` Web 页与 `https://wenwen.aeyoome.com/mcp` 均返回正常响应，且 `initialize` / `tools/list` 不扣次；
- [ ] **购买链路验证**：确认 `https://afdian.com/a/wenwenMCP?tab=shop` 6 款自动发卡商品均处于正常可购状态、库存充足；
- [ ] **视觉素材就绪**：512×512 Icon、1280×640 中文 Banner、1280×640 英文 Banner、Cherry Studio / Cursor 实机截图（已隐藏真实 Key）；
- [ ] **UTM 追踪（可选）**：对外展示链接若需统计转化，可在官网链接附加 `?utm_source=<platform>`（如 `?utm_source=modelscope`、`?utm_source=glama`），但 MCP 端点 URL 保持纯净 `https://wenwen.aeyoome.com/mcp`。

### 4.2 9 大渠道上架状态追踪表

| # | 渠道 | 区域 | 提交入口 | 建议优先级 | 当前状态 | 上线链接 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Official MCP Registry | 国际 | `registry.modelcontextprotocol.io` (`mcp-publisher`) | P0（上游源） | `[ ] 待提交` | |
| 2 | 魔搭 ModelScope MCP 广场 | 国内 | `https://www.modelscope.cn/mcp` | P0（国内主阵地） | `[ ] 待提交` | |
| 3 | Cherry Studio 社区 | 国内 | `github.com/CherryHQ/cherry-studio/discussions` | P0（高活跃用户） | `[ ] 待提交` | |
| 4 | Glama.ai | 国际 | `https://glama.ai/mcp/servers` | P1 | `[ ] 待提交` | |
| 5 | mcp.so | 国际 | `https://mcp.so/submit` | P1 | `[ ] 待提交` | |
| 6 | Cursor Directory | 国际 | `https://cursor.directory/mcp` | P1 | `[ ] 待提交` | |
| 7 | Smithery.ai | 国际 | `https://smithery.ai` | P1 | `[ ] 待提交` | |
| 8 | PulseMCP | 国际 | `https://www.pulsemcp.com/servers`（随上游同步） | P2（自动同步） | `[ ] 待同步` | |
| 9 | Dify / Coze 模板社区 | 国内/国际 | Dify 社区 / `coze.cn` 插件与模板市场 | P1 | `[ ] 待提交` | |
