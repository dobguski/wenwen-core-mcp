# 问问有文化（wenwen-core-mcp）第一阶段成果与资产台账

> **状态：已冻结（历史记录）** —— 本文记录当时验收结果，不再随代码更新。
> 当前有效的契约与运维口径见 [docs/README.md](../README.md)。

- 归档日期：2026-12-09 | 状态：已验收收口（30/30 通过，平均 161.9 ms）

## 1. 数据资产（只读，不入 Git）
- poems.db：594,833 条（含在 3.72 GB 主库内）
- works.db：602,127 条（含在 3.72 GB 主库内）
- data/quote_trigram.db：2,105.0 MB，1,196,960 条 FTS5 trigram 索引

## 2. 核心代码与脚本
- src/core/quotes.py：FTS5 优先 + trigram 4字滑窗兜底 + 长文局部探针滑窗
- src/verify_api/app.py：多引号抽取 + 作者非贪婪匹配 + 无引号前缀剥离
- scripts/build_trigram_index.py：索引构建脚本（约 281s）
- tests/test_regression_30.py：30 条边界回归测试集

## 3. 性能基线（优化前 -> Phase 1 收口）
- 回归通过率：28/30 -> 30/30 (100%)
- 30 条总耗时：171.60 s -> 4.86 s（提速 35.3x）
- 平均耗时：5,719.8 ms -> 161.9 ms | 双句多错字：8,155.5 ms -> 47.2 ms
