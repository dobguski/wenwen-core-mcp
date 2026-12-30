# 问问有文化 · 多平台分发上架指南（Phase 0 / Phase 1）

> 现行（2026-12-28）
> 运营主体：`VOID Culture` | 联系邮箱：`dobguski@gmail.com` | 购卡入口：`https://afdian.com/a/wenwenMCP?tab=shop`

## 一、核心分发资产清单

- **Remote MCP 端点（Streamable HTTP）**：`https://wenwen.aeyoome.com/mcp`
- **MCP 标准清单**：[../../server.json](../../server.json)
- **Smithery 清单**：[../../smithery.yaml](../../smithery.yaml)
- **OpenAPI 3.0.1 插件描述**：[../../deploy/coze_openapi.yaml](../../deploy/coze_openapi.yaml)
- **统一鉴权头**：`Authorization: Bearer ww_live_...` 或 `X-API-Key: ww_live_...`

---

## 二、各平台开户与上架操作清单

### 1. 魔搭社区 ModelScope MCP 广场 + 阿里云百炼（国内首选）
- **广场已发布地址**：`https://modelscope.cn/mcp/servers/DobGuski/wenwen-core-mcp`（2026-12-29 已创建）
- **阿里云百炼联调通过**：自定义 MCP `问问有文化`（`mcp-NjI2MjFlNzNkZmVh`）已以 `streamableHttp` 成功拉取全部 **9 个工具**，并实测 `verify_quote` 运行成功（`57.8 ms`）。
- **登录账号**：直接复用现有**阿里云账号**（无需新注册）。
- **上架方式**：选择「外部/自定义 Remote MCP Server（Streamable HTTP）」，填入 `https://wenwen.aeyoome.com/mcp`，鉴权说明标注 `Authorization: Bearer ww_live_...`（引导至 `https://afdian.com/a/wenwenMCP?tab=shop` 获取），或直接关联仓库 `server.json`。
- **示例联动**：在阿里云百炼创建 1 个「文史审校助手」示范 Agent，挂载本 MCP 后发布，验证 `verify_quote` 与 `verify_classic_quote` 调用。

### 2. 扣子（Coze）→ TRAE 轻量版（`lite.trae.cn`）
- **最新入口**：`https://lite.trae.cn/skills?tab=space&ia=capability&capability=mcp`（原 `www.coze.cn` 已迁移至 `lite.trae.cn`，2026-12-29 实测已取消 OpenAPI 导入，改为 **MCP / Skill / ZIP 插件**）。
- **自定义 MCP 接入**：支持 `Streamable HTTP`（`"type": "streamable_http"`，暂不支持 STDIO 与 OAuth），仅限当前账号私有使用（可作为搭建公开 Skill 的底层能力）。
- **公开变现入口与门槛**：`我的 → 我的技能 → 开通商户`（`https://code-lite.trae.cn/merchant-management`）需提交**营业执照**等主体资质，**个人无执照开发者暂不走平台原生商户结算**，可仅将 TRAE 作为免费 Demo/引流窗口（引导至爱发电 `wenwenMCP`）。

### 3. Dify 插件市场 / HTTP 工具（触达 B 端工作室）
- **全英文插件源码已就绪**：[../../deploy/dify-plugin/](../../deploy/dify-plugin/)（含 `manifest.yaml`、纯英文 `README.md` / `PRIVACY.md`、自定义 `_assets/icon.svg`、`provider/wenwen.py` 凭证校验，以及 `verify_article` / `verify_quote` / `verify_classic_quote` / `search_poetry_by_meaning` 4 个工具，已通过零中文字符与 `py_compile` 检查）。
- **打包与上架**：使用官方 Dify CLI 在 `deploy/dify-plugin` 目录执行 `dify plugin package` 生成 `.difypkg` 后，即可向 `langgenius/dify-plugins` 提交全英文 PR。
- **零门槛替代**：Dify 用户亦可直接在「自定义工具 → 导入 OpenAPI」导入 [../../deploy/coze_openapi.yaml](../../deploy/coze_openapi.yaml)。

### 4. 海外 MCP 目录（Smithery / Glama）
- **Smithery**：2026-12-29 实测其已于 **2026-10-31** 关闭托管代理、账号体系与自主提交入口，转为只读公开目录。
- **Glama（已通过并完成认领 + 健康检查通过）**：2026-12-29 已通过 `https://wenwen.aeyoome.com/.well-known/glama.json` 完成所有权认领（线上页：`https://glama.ai/mcp/connectors/com.aeyoome.wenwen/wenwen-culture-verifier`），并在 `Admin → Test profile` 完成密钥配置与连通性测试；`Admin → Selling` 支持 Glama Router 按次定价（80% 分成）。
- **B 端离线试点授权露出（2026-12-30 新增）**：已在根 `README.md` 商业授权表及 Glama/RapidAPI 简介末尾补充 `¥2,900 起` 离线数据包/SDK 授权入口（联系 `dobguski@gmail.com`）；详单见工作区过程资产 `05_B端试点授权报价单.md`。

### 5. RapidAPI（海外信用卡收款代理）
- **已配置上线（2026-12-29）**：`Wenwen Culture Verifier`（ID：`api_0a0b521d-551a-4530-93d7-712edecdc393`，Base URL：`https://wenwen.aeyoome.com`，公开页：`https://rapidapi.com/DobGuski/api/wenwen-culture-verifier`）。
- **已落地配置**：
  - `POST /api/verify`（`verifyArticleQuotes`）已通过分组内 `+ Create Endpoint` 激活（规避了 OpenAPI 导入 504 与顶部 Create Endpoint 的 `groupId` UI 缺陷）；
  - `Monetize → Public Plans`：`BASIC` 设为 `30 / day` 硬上限（未绑定 PayPal 提现前，已关闭 `PRO / ULTRA / MEGA` 付费档，仅作海外体验引流至爱发电）；
  - `Gateway → Secret Headers`：已注入 `X-API-Key` 透传密钥；
  - 后续可按需在 `api` 分组内继续补齐其余 `/api/tools/*` 端点。
