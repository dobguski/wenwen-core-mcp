# 问问有文化（wenwen-core-mcp）第二阶段增量台账

> **状态：已冻结（历史记录）** —— 本文记录当时验收结果，不再随代码更新。
> 当前有效的契约与运维口径见 [docs/README.md](../README.md)。

- 更新日期：2026-12-09 | 状态：本地功能与日志验收通过（全 200 OK）
- **2026-12-11 更正：新版本已开发，生产尚未部署（独立评估实测 `/healthz`、`/api/config` 为 404）；本台账保留为第二阶段历史记录。**

## 1. 新增与修改代码资产
- src/verify_api/quota.py（新增）：独立 IP 每日免费额度模块，默认 5 次/日（环境变量 WENWEN_DAILY_LIMIT 可调），兼容 X-Forwarded-For / X-Real-IP 代理头。
- src/verify_api/app.py（更新）：补齐 HTTPException/Request 导入；verify_article 增加可选参数 request: Request = None（兼容 30 条回归测试），超限返回 429，响应体新增 quota 字段。
- src/verify_api/index.html（更新）：在 </body> 前注入右下角悬浮工具栏（#ww-toolbar），支持实时显示今日剩余次数及「一键复制修订报告」（Markdown 格式）；在 <head> 内嵌 SVG 卷轴图标（📜），消除 /favicon.ico 404 日志。

## 2. 运行时数据资产（已由 .gitignore 的 data/*.db 忽略）
- data/quota.db：独立读写计数库（表 ip_quota: day, ip, count），与 3.72 GB 只读主库物理隔离；本地重置计数直接删除该文件即可。

## 3. 验收状态
- 4 处引文测试样例核查正常返回；右下角剩余次数、一键复制修订报告及 429 拦截均已生效；终端日志清零无 404/500 报错。
