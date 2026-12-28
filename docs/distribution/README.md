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
- **登录账号**：直接复用现有**阿里云账号**（无需新注册）。
- **上架方式**：选择「外部/自定义 Remote MCP Server（Streamable HTTP）」，填入 `https://wenwen.aeyoome.com/mcp`，鉴权说明标注 `Authorization: Bearer ww_live_...`（引导至 `https://afdian.com/a/wenwenMCP?tab=shop` 获取），或直接关联仓库 `server.json`。
- **示例联动**：在阿里云百炼创建 1 个「文史审校助手」示范 Agent，挂载本 MCP 后发布，验证 `verify_quote` 与 `verify_classic_quote` 调用。

### 2. 扣子（Coze）插件商店（国内流量最大）
- **登录账号**：使用 `dobguski@gmail.com` 或绑定手机注册/登录扣子开放平台（`https://www.coze.cn`）。
- **上架方式**：新建插件 → 选择「通过 OpenAPI / JSON/YAML 导入」→ 上传 [../../deploy/coze_openapi.yaml](../../deploy/coze_openapi.yaml)。
- **鉴权配置**：选择 Header 鉴权（`X-API-Key` 或 `Authorization: Bearer`），引导开发者填入自己的 `ww_live_...` Key；`/api/verify` 亦支持无 Key 每日免费体验。
- **示例联动**：创建一个「古诗文防幻觉校对官」公开 Bot 挂载该插件并提交插件商店审核。

### 3. Dify 插件市场 / HTTP 工具（触达 B 端工作室）
- **登录账号**：使用 `dobguski@gmail.com` 登录 Dify 账号。
- **上架方式**：前期可先用「自定义工具 → 导入 OpenAPI」导入 `deploy/coze_openapi.yaml` 验证工作流；再按 Dify CLI 脚手架打包为轻量 Tool Plugin（透传请求至 `https://wenwen.aeyoome.com/api/...`）提交至 Dify Marketplace。

### 4. 海外 MCP 目录（Smithery / Glama / mcpservers.org）
- **登录账号**：GitHub（`DobGuski`）一键登录。
- **上架方式**：关联 `DobGuski/wenwen-core-mcp` 仓库，平台会自动读取根目录的 `smithery.yaml` 与 `server.json`。

### 5. RapidAPI（海外信用卡收款代理）
- **登录账号**：使用 `dobguski@gmail.com` 注册 RapidAPI Provider。
- **上架方式**：导入 [../../deploy/coze_openapi.yaml](../../deploy/coze_openapi.yaml) 作为后端源站；在 RapidAPI 后台统一配置平台代收的月度订阅/超量按次计费，并在网关 Header 注入一枚专用的后端统计 `X-API-Key`（不暴露给终端买家）。
