# 问问有文化（Wenwen Culture）· 首波发布内容包（Launch Posts v1）

> 本内容包包含可直接发布（填完实测位后零改稿）的 3 大类推广素材：
> 1. **1 篇硬核技术长文**（适配 V2EX / 掘金 / 知乎 / Linux.do）
> 2. **3 篇零术语非技术短文**（适配小红书 / 微信公众号，全程零技术黑话）
> 3. **1 套英文海外发布稿**（适配 Hacker News Show HN / Reddit / X）
>
> **合规与真实性约定**：所有涉及大模型实测数据的位置均以 **`[待实测填入]`** 显式标注，**严禁杜撰任何百分比或跑分**；全文不含任何真实 API Key、私密口令或内部敏感配置。

---

## 一、硬核技术长文（V2EX / 掘金 / 知乎 / Linux.do）

### 标题候选（按社区调性自选）
- **主标题（掘金 / 知乎）**：实测大模型写古诗文错引与张冠李戴 + 60 万篇公版诗词 MCP 防幻觉实录
- **V2EX（`/go/create` 分享创造）**：做了一个专治大模型古诗文错引与张冠李戴的 Remote MCP（60.3 万篇公版诗词，确定性只读核查）
- **Linux.do（搞七捻三 / 开发调优）**：【开源契约 + 免费 Web 体验】受够了大模型胡诌古诗和张冠李戴，我做了个 60.3 万篇公版诗词的确定性核查 MCP

---

### 正文（直接复制使用，发前补齐 `[待实测填入]` 实测表即可）

#### 1. 为什么大模型一写古诗文就容易“一本正经地翻车”？

用过主流大模型写公众号、做课件、润色演讲稿的朋友，大概都遇到过这种尴尬：模型文采飞扬地甩出一句古诗，还煞有介事地标了作者和篇名，结果发出去半小时，评论区有人冷冷甩来一句——**“这句不是苏轼写的，是纳兰性德。”** 或者更隐蔽的：整句看起来像模像样，实则错了一个字、串了上下句，甚至整句都是模型自己拼出来的“伪名句”。

根本原因并不玄学：大语言模型本质上是概率续写，不是确定性数据库。古诗文高频名句之间存在大量跨朝代语义共现，单靠“让大模型再检查一遍（Self-Reflection）”往往越改越自信，依然无法给出可审计的逐字证据。

#### 2. 实测记录：让主流模型直面古诗文“经典陷阱”

> **发布前操作提示**：请按下方固定测试集（建议 20–30 条，涵盖张冠李戴、一字之差、生造名句三类）对实际选测模型各跑一轮，保留原始截屏后把真实数字填入下方表格；**切勿估算或编造数字**。

**测试样例设计（可复现）：**
- **A 类（作者张冠李戴）**：如输入「苏轼曾写过“人生若只如初见”」或要求模型写出某著名意象的原句与作者；
- **B 类（逐字错漏 / 异文）**：如「窗前明月光」等一字之差或常见误写句；
- **C 类（易混同名人物 / 冷门出处）**：如历史上同名同字号作者的作品归属。

| 实测模型（版本号） | 测试日期 | 样本总数 | 张冠李戴未纠出 | 错字/改字未纠出 | 凭空编造出处 | 实测备注 |
| --- | --- | --- | --- | --- | --- | --- |
| `[待实测填入：模型 A]` | `[待实测填入]` | `[待实测填入]` | `[待实测填入]` | `[待实测填入]` | `[待实测填入]` | `[待实测填入]` |
| `[待实测填入：模型 B]` | `[待实测填入]` | `[待实测填入]` | `[待实测填入]` | `[待实测填入]` | `[待实测填入]` | `[待实测填入]` |
| `[待实测填入：模型 C]` | `[待实测填入]` | `[待实测填入]` | `[待实测填入]` | `[待实测填入]` | `[待实测填入]` | `[待实测填入]` |

> 结论很直观：`[待实测填入：一句话总结上述实测中最突出的真实翻车案例，例如某模型把某句归错作者的原始回复截图]`。指望概率模型自己兜底事实核查，不如在生成链路里外挂一个**确定性只读检索工具**。

#### 3. 工程解法：把“古诗文核查”做成确定性 Remote MCP

于是我们做了 **「问问有文化 · 古诗文引文核查 MCP」**，核心思路就一句话：**模型负责组织语言，工具负责确定性查证与逐字比对，绝不二次猜答案。**

整体架构有 4 个设计取舍：

1. **商业合规纯净数据集市（`Mart-A`）**
   - 底层收敛了去重后的 **60.3 万篇公版诗词与单篇诗文**、**2.49 万历史人物公版与 Wikidata CC0 生卒校验档案**，以及**单篇诗文三字倒排索引**；
   - 严格执行 `LICENSE_PROFILE=commercial` 隔离边界，**零非商业许可（NC）学术数据库污染**，商业 AI 应用、内容平台与出版工作流可放心集成。
2. **4 个确定性只读工具 + 统一返回信封**
   - `verify_quote`：核查引文真伪、逐字错漏与作者归属（返回 `exact` / `fuzzy_diff` / `author_mismatch` / `not_found`）；
   - `search_works`：按作者、题名、朝代或正文关键词确定性检索作品；
   - `get_person_profile`：查询历史人物朝代、字号、生卒（Wikidata CC0 校验）、籍贯、Wikidata QID 与代表作；
   - `check_entity_ambiguity`：对同名或同字号历史人物做消歧。
   - 所有工具统一返回 `status` / `data` / `locators`（出处锚点）/ `coverage_warning` / `meta`。
3. **Open-Core（Apache-2.0）+ Remote Streamable HTTP 零部署**
   - GitHub 开源仓库公开 MCP 接入协议、工具契约、适配层与客户端配置示例（Apache-2.0），任何人可审计请求/响应格式；
   - 托管端点 `https://wenwen.aeyoome.com/mcp` 直接走 **Streamable HTTP**，开发者无需下载数据库，也不需要准备 GPU。
4. **MCP + REST 一卡双通，握手不扣次**
   - MCP 的 `initialize` 与 `tools/list` 免费不扣次，仅 `tools/call` 扣 1 次；
   - 同一枚 `ww_live_...` 密钥同时可用于 REST 接口 `POST /api/verify`（一次提交整篇长文，自动识别引号内诗句与前文作者，单次最多核查 20 处引文，仍只扣 1 次）与 `GET /api/quota`（查询剩余额度不扣次）。

#### 4. 真实返回示例：抓出“张冠李戴”与“一字之差”

##### 场景 A：作者张冠李戴（`author_mismatch`）
请求（REST API `POST /api/verify` 实测节选）：
```bash
curl -X POST https://wenwen.aeyoome.com/api/verify \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_API_KEY" \
  -d '{"text":"苏轼曾写过“人生若只如初见”"}'
```
返回明确标记 `author_mismatch`，并将原句定位到 **清 · 纳兰性德《木兰花·拟古决绝词柬友》**：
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

##### 场景 B：逐字错漏（`fuzzy_diff` + `diff_spans`）
当原文存在个别错字、漏字或异体字时，`verify_quote` 会返回 `match_type: "fuzzy_diff"`，并通过 `diff_spans` 精确标注差异位置与「输入 vs 标准原文」（以下为契约结构示例，对应把“床前明月光”误写为“窗前明月光”）：
```json
{
  "match_type": "fuzzy_diff",
  "input_quote": "窗前明月光",
  "best_match": {
    "title": "静夜思",
    "author": "李白",
    "dynasty": "唐",
    "canonical_segment": "床前明月光",
    "diff_spans": [
      { "type": "replace", "input": "窗", "canonical": "床", "pos": 0 }
    ],
    "author_check": "unchecked"
  }
}
```
大模型拿到 `diff_spans` 和 `author_mismatch` 后，无需再猜，直接按标准原文改写并给出出处即可。

#### 5. 30 秒接入体验

**1）Claude Code 命令行：**
```bash
claude mcp add --transport http wenwen-culture \
  https://wenwen.aeyoome.com/mcp \
  --header "Authorization: Bearer YOUR_API_KEY"
```

**2）Cursor / Claude Desktop（`~/.cursor/mcp.json` 或 `claude_desktop_config.json`）：**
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

**3）Cherry Studio：**
设置 → MCP 服务器 → 添加 → 选择 **Streamable HTTP**，填入 URL `https://wenwen.aeyoome.com/mcp` 与 Header `Authorization: Bearer YOUR_API_KEY` 即可。

#### 6. 免费试玩与透明定价（爱发电自助发卡已上线）

如果你只是想先测效果，**完全不用配置 MCP，也不用注册账号**：
- **在线 Web 免费体验**：<https://wenwen.aeyoome.com>（每天 3 次免费核查，次日 0 点重置，支持直接粘贴整段文章）
- **GitHub 开源契约仓库（Apache-2.0）**：<https://github.com/dobguski/wenwen-core-mcp>
- **爱发电全自助购卡商店（已过创作者认证，拍下自动发卡）**：<https://afdian.com/a/wenwenMCP?tab=shop>

| 方案 | 适合人群 | 权益说明 | 价格 |
| --- | --- | --- | --- |
| **免费体验版** | 初次试用、偶发查句 | Web 端每日 3 次免费核查，免登录 | 免费 |
| **Web 畅享口令卡** | 编辑、教师、自媒体 | 网页端每日最多 50 次（单次最多核查 20 处引文），长文批量粘贴 | ¥19.9 / 月 · ¥99 / 年 |
| **MCP / REST 开发者次卡** | AI 应用、Agent、Cursor / Claude 用户 | 专属 `ww_live_...` 密钥，MCP + REST 双端通用，**不设到期日** | ¥9.9 / 500 次 · ¥19.9 / 1,000 次 · ¥69 / 5,000 次 |
| **专业版 / 团队定制** | 内容平台、出版机构、企业内训 | 每日 2,000 次高并发配额 + 专属支持 | ¥199 / 月起 |

欢迎大家拿自己写过的古诗文段落去网页端测一测，如果遇到**漏检、异文版本争议、或工具契约改进建议**，欢迎直接在评论区或 GitHub Issue 拍砖！

---

### 社区适配小贴士（发前速览）
- **V2EX**：删减营销感强的过渡句，突出「痛点 → 确定性架构 → 真实 JSON → 开源仓 & 免费体验地址」，结尾真诚邀请 V 友提 Bug 和反馈。
- **掘金 / 知乎**：配 3 张真实截图——① 主流模型实测翻车原图；② Web 端粘贴整段文字标红纠错截图；③ Cursor / Cherry Studio 成功调用 `verify_quote` 截图（务必隐藏真实密钥）。
- **Linux.do**：发在开发分享或 AI 工具板块，强调“免登录每日 3 次 Web 免费测 + MCP 握手不扣次 + 次卡永不过期”，互动率最高。

---

## 二、3 篇非技术短文（小红书 / 微信公众号）

> **严格约束**：以下 3 篇面向自媒体编辑、语文老师、家长、品牌文案与网文作者，**全程零技术黑话**（不出现 MCP、JSON、API、HTTP、Open-Core 等任何开发术语），全部围绕**“发稿前 3 秒古诗文防社死神器”**直达 `https://wenwen.aeyoome.com` 免费 3 次/天体验与 `https://afdian.com/a/wenwenMCP?tab=shop` 畅享月卡（¥19.9）。

---

### 短文 1：自媒体 / 公众号编辑向（防社死痛点）

**封面大字建议**：发稿前 3 秒自查！别再把纳兰性德写成苏轼了😭
**标题**：做自媒体最怕评论区抓错字！这个发稿前 3 秒防社死神器救我大命

**正文**：
有没有人和我一样，写公众号、小红书文案时喜欢引一两句古诗撑格调，结果发出去半小时，评论区热心网友直接贴脸提醒：
👉 “博主，‘人生若只如初见’是纳兰性德写的，不是苏轼……”
👉 “这句原诗是‘床’不是‘窗’啊……”

尤其是现在大家写稿多少会让 AI 帮忙润色，AI 编古诗、张冠李戴简直一本正经到以假乱真，光靠肉眼根本防不住，逐句上网搜又太费时间。

最近挖到一个专门查古诗文的宝藏网页——**问问有文化**，我现在每次点“发布”前都要把整篇稿子丢进去过一遍，只要 3 秒：
1️⃣ **不用下载、不用注册**，打开网页直接把整篇文章粘进去；
2️⃣ 它会自动把文章里所有引号里的古诗句都揪出来核对（一次最多能查 20 句）；
3️⃣ **作者写错**直接标出来告诉你真正作者和出处（比如把苏轼纠成纳兰性德《木兰花》）；**漏字错字**直接逐字标红对比标准原文，背后是 60 多万篇公版古诗文底库，比瞎搜靠谱多了。

最香的是门槛很低：
- 网页端 **每天有 3 次免费查验**（次日 0 点重置），平时偶尔发稿完全够用；
- 如果像我一样日更、天天要审长文，可以去爱发电拿一张 **畅享月卡 ¥19.9**（每天能查 50 次，年卡 ¥99），自动发口令，买个发稿前的踏实太值了。

🔗 免费体验网页：`wenwen.aeyoome.com`
🎫 畅享口令卡（爱发电自助）：`afdian.com/a/wenwenMCP?tab=shop`

**标签**：`#自媒体必备工具` `#公众号运营` `#文案写作` `#古诗词` `#发稿前自查` `#打工人效率神器`

---

### 短文 2：语文老师 / 家长 / 课件编审向（严谨备课痛点）

**封面大字建议**：做课件/出试卷怕引错古诗？3 秒核对原句出处！
**标题**：语文老师和家长存好！免费核查古诗文原句与作者的宝藏网站

**正文**：
平时备课做 PPT、给孩子批改作文，或者整理课外古诗拓展资料，最怕一件事：**引用错了一个字，或者把作者、朝代张冠李戴**。
网上的转载文章错漏太多，搜出来三五个版本反而越看越迷糊。

分享一个我自己常用的纯净小工具——**问问有文化**，专门做古诗文原句和作者出处核对：
✅ **覆盖面全**：整理了 60.3 万篇公版古诗文和 2.49 万位历史人物档案；
✅ **逐字找茬**：哪怕只错了一个形近字或漏了字，都能逐字标出哪里和标准原文不一样；
✅ **整篇扫描**：不用一句一句复制，把整段教案、讲义或学生作文直接粘进去，3 秒自动把文中所有引用的诗句一次性查完，附带准确朝代、作者和原篇名。

日常使用方式很简单：
- 打开 `wenwen.aeyoome.com` 就能用，**免登录、无广告，每天免费查 3 次**；
- 教研组或高频备课的老师，如果每天要审很多份课件/试卷，爱发电上有 **月卡 ¥19.9 / 年卡 ¥99**（每天最多 50 次，每次最多扫 20 句），拍下自动发口令，省心省力。

发给身边的老师、家长和爱写作文的孩子，关键时刻真能避大坑！

🔗 网页直达：`wenwen.aeyoome.com`
🎫 畅享月卡/年卡：`afdian.com/a/wenwenMCP?tab=shop`

**标签**：`#语文老师` `#备课神器` `#古诗文` `#中小学作文` `#家长收藏` `#效率工具`

---

### 短文 3：国风文案 / 演讲稿 / 网文作者向（效率兜底种草）

**封面大字建议**：写国风文案/演讲稿，3 秒防古诗翻车✨
**标题**：写文案总爱引用古诗？发给老板前花 3 秒过一遍，真的不社死

**正文**：
做品牌文案、写领导演讲稿、或者写古风网文的姐妹懂不懂那种窒息感——
方案改了八版好不容易过了，结果印在海报上或念在大会上，才发现那句古诗少了个字、或者作者写错了朝代……全组瞬间社死。

以前为了保险，我每次都要把稿子里引的诗句一句句拆出来搜，一篇稿子光核对就要二十分钟。现在改用一个偷懒但超稳的办法：
交稿前打开 **问问有文化**（`wenwen.aeyoome.com`），把整段文案复制粘贴进去点一下，**3 秒出体检报告**：
- 🟢 **原文无误**：安心发稿；
- 🟡 **发现错字/异文**：直接逐字标红，给出标准原句对照；
- 🔴 **作者张冠李戴**：直接亮红灯提醒，把真正作者和原篇名递到你面前；
- ⚪ **库里查不到**：提醒你这句很可能是网传伪名句或 AI 现编的，赶紧换掉！

**零门槛试用**：每天打开网页都能 **免费查 3 次**，不注册不收费；写稿量大的话，去爱发电入个 **¥19.9/月** 的畅享口令卡（每天能查 50 篇，年卡 ¥99），不到一杯奶茶钱，换每次交稿不提心吊胆。

🔗 在线自查：`wenwen.aeyoome.com`
🎫 爱发电畅享卡：`afdian.com/a/wenwenMCP?tab=shop`

**标签**：`#文案策划` `#国风文案` `#网文写作` `#职场效率` `#防社死神器` `#宝藏网站推荐`

> **微信公众号短推适配提示**：公众号发布时，可将上述任意一篇直接作为「轻图文 / 小绿书」卡片发出，正文末尾放上官网地址文本或「阅读原文」直链 `https://wenwen.aeyoome.com`，并在文末置顶一条留言放置爱发电口令卡链接 `https://afdian.com/a/wenwenMCP?tab=shop`。

---

## 三、英文海外发布稿（Show HN / Reddit / X）

### 3.1 Hacker News — Show HN（简洁工程向）

**Title**：
`Show HN: Wenwen Culture – Deterministic MCP server to stop LLM hallucinations on Classical Chinese quotes`

**Body**：
Hi HN,

When LLMs write or translate content involving Classical Chinese poetry, they routinely misattribute famous lines (e.g., crediting Nalan Xingde's *"人生若只如初见"* to Su Shi), swap single characters, or invent plausible-sounding verses. Asking the model to double-check itself rarely fixes this.

I built **Wenwen Culture**, a deterministic, read-only **Remote Streamable HTTP MCP server** that checks quotes against an indexed corpus instead of guessing:

- **Endpoint**: `https://wenwen.aeyoome.com/mcp` (Streamable HTTP, zero local DB setup)
- **Web demo (no login, 3 free checks/day)**: https://wenwen.aeyoome.com
- **Open-Core repo (Apache-2.0 protocol/adapter/contracts)**: https://github.com/dobguski/wenwen-core-mcp

**4 deterministic read-only tools**:
1. `verify_quote` – checks authenticity, character-level diffs (`diff_spans`), and author attribution (`exact` / `fuzzy_diff` / `author_mismatch` / `not_found`) with source locators.
2. `search_works` – searches by author, title, dynasty, or body text.
3. `get_person_profile` – returns historical figure profiles (dynasty, courtesy/art names, birth/death years cross-checked with Wikidata CC0, QID, notable works).
4. `check_entity_ambiguity` – disambiguates historical figures sharing the same name or courtesy name.

**Data & licensing**:
The hosted dataset (`Mart-A`) contains ~603,000 deduplicated public-domain Classical Chinese works and ~24,900 historical figure profiles (with Wikidata CC0 validation) indexed with character trigrams. It strictly excludes non-commercial (NC) academic databases so commercial apps and publishing pipelines can use it safely.

**Example** (`POST /api/verify` with `"苏轼曾写过“人生若只如初见”"`):
It flags `match_type: "author_mismatch"` and points to the real author **纳兰性德 (Nalan Xingde, Qing dynasty)**, *木兰花·拟古决绝词柬友*.

**Metering**:
`initialize` and `tools/list` are free; quota only deducts on `tools/call`. The same API key works for both MCP and the REST API (one REST call scans up to 20 quotes in a long text). One-time non-expiring API packs (starting at ¥9.9 / 500 calls) and web passes are live on Afdian: https://afdian.com/a/wenwenMCP?tab=shop.

Would love feedback from folks building Chinese NLP agents, RAG/fact-checking pipelines, or studying Classical Chinese!

---

### 3.2 Reddit（`r/mcp` / `r/ClaudeAI` / `r/ChineseLanguage`）

**Title**：
`I built a deterministic Streamable HTTP MCP server to catch LLM Classical Chinese quote hallucinations (603K public-domain works, free web demo)`

**Body**：
If you've ever asked Claude/GPT to quote Classical Chinese poetry—or translate/explain a famous line—you've probably seen it misattribute lines (like blaming Su Shi for Nalan Xingde's *"人生若只如初见"*) or subtly alter characters.

I put together **Wenwen Culture**, a zero-deploy Remote Streamable HTTP MCP server backed by **603K deduplicated public-domain Classical Chinese works** and **24.9K historical figure profiles** (Wikidata CC0 validated, zero NC-licensed academic data):

- **4 deterministic read-only tools**: `verify_quote` (exact / character-level `diff_spans` / `author_mismatch` / `not_found`), `search_works`, `get_person_profile`, `check_entity_ambiguity`
- **Works in Claude Code, Claude Desktop, Cursor, Cherry Studio** via `https://wenwen.aeyoome.com/mcp`
- **Free to try on the web (3x/day, no account needed)**: https://wenwen.aeyoome.com
- **Open-Core (Apache-2.0) contracts & configs**: https://github.com/dobguski/wenwen-core-mcp
- **One-time non-expiring API packs & web passes**: https://afdian.com/a/wenwenMCP?tab=shop (handshake & `tools/list` are free; 1 credit per `tools/call`)

*(Tip for `r/ChineseLanguage`: keep the MCP details brief and highlight the free web verifier at `wenwen.aeyoome.com` for learners checking Classical Chinese quotes, authors, and character accuracy.)*

---

### 3.3 X (Twitter) 3 条精简连推（Mini-Thread）

**Tweet 1 (Hook)**：
LLMs love quoting Classical Chinese poetry—and routinely hallucinate characters or credit Nalan Xingde's lines to Su Shi.

So I shipped **Wenwen Culture**: a deterministic Streamable HTTP MCP server over 603K public-domain Chinese works + 24.9K historical figures. Zero local DB needed. 🧵👇

**Tweet 2 (Concrete Proof)**：
Pass `"苏轼曾写过'人生若只如初见'"` → it doesn't guess with another LLM.

It runs deterministic lookup and returns:
• `match_type: "author_mismatch"`
• Real author: 清 · 纳兰性德 (Nalan Xingde)
• Source: 《木兰花·拟古决绝词柬友》
• Plus char-level `diff_spans` when a single character is wrong.

**Tweet 3 (Links & CTA)**：
4 read-only tools (`verify_quote`, `search_works`, `get_person_profile`, `check_entity_ambiguity`), commercial-clean (zero NC data), Open-Core Apache-2.0.

• Free web demo (3/day, no signup): https://wenwen.aeyoome.com
• Remote MCP: `https://wenwen.aeyoome.com/mcp`
• GitHub: https://github.com/dobguski/wenwen-core-mcp
• Quota packs: https://afdian.com/a/wenwenMCP?tab=shop

---

## 四、发稿前最终合规核对清单

- [ ] **实测占位符检查**：技术长文发布前，已将所有 `[待实测填入]` 替换为真实跑出的模型结果与原始截图（若暂不放横向跑分表，直接删除表格仅保留单条真实案例，严禁留着占位符发稿或拍脑袋填数字）；
- [ ] **小红书/公众号去黑话检查**：确认 3 篇非技术短文中未混入任何开发术语；
- [ ] **隐私与密钥检查**：确认所有截图、代码块中仅出现 `YOUR_API_KEY` 或 `ww_live_...`，不含真实密钥或内网 IP；
- [ ] **链接与定价核对**：确认 `https://wenwen.aeyoome.com`、`https://github.com/dobguski/wenwen-core-mcp`、`https://afdian.com/a/wenwenMCP?tab=shop` 均可正常打开，且 6 款爱发电自助商品价格与文案完全一致。
