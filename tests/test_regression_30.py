import sys, time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from src.core.quotes import verify_quote
from src.verify_api.app import VerifyRequest, verify_article

# (编号, 分类, 输入文本/引文, 声称作者, 期望match_type, 模式: quote|article, 期望识别条数)
CASES = [
    # A. 完全准确 (exact)
    ("A1", "完全准确", "床前明月光，疑是地上霜", "李白", "exact", "quote", 1),
    ("A2", "完全准确", "大漠孤烟直，长河落日圆", "王维", "exact", "quote", 1),
    ("A3", "完全准确", "人生如逆旅，我亦是行人", "苏轼", "exact", "quote", 1),
    ("A4", "完全准确", "会当凌绝顶，一览众山小", "杜甫", "exact", "quote", 1),
    ("A5", "完全准确", "海内存知己，天涯若比邻", None, "exact", "quote", 1),
    # B. 错字与异文 (fuzzy_diff)
    ("B1", "错字异文", "窗前明月光，疑是地上霜", "李白", "fuzzy_diff", "quote", 1),
    ("B2", "错字异文", "窗前明月光，疑是瓦上霜", "李白", "fuzzy_diff", "quote", 1),
    ("B3", "错字异文", "大漠孤烟值，长河落日圆", "王维", "fuzzy_diff", "quote", 1),
    ("B4", "宋本异文", "床前看月光，疑是地上霜", "李白", "exact", "quote", 1),
    ("B5", "错字异文", "春风又绿江南暗，明月何时照我还", None, "fuzzy_diff", "quote", 1),
    # C. 张冠李戴 (author_mismatch)
    ("C1", "张冠李戴", "床前明月光，疑是地上霜", "杜甫", "author_mismatch", "quote", 1),
    ("C2", "张冠李戴", "大漠孤烟直，长河落日圆", "孟浩然", "author_mismatch", "quote", 1),
    ("C3", "张冠李戴", "人生如逆旅，我亦是行人", "李白", "author_mismatch", "quote", 1),
    ("C4", "张冠李戴", "会当凌绝顶，一览众山小", "白居易", "author_mismatch", "quote", 1),
    ("C5", "张冠李戴", "杜甫的诗句，窗前明月光，疑是瓦上霜", None, "author_mismatch", "article", 1),
    # D. 伪作/现代名言/未收录 (not_found)
    ("D1", "伪作未录", "世上本没有路，走的人多了，也便成了路", "苏轼", "not_found", "quote", 1),
    ("D2", "伪作未录", "你见或者不见我，我就在那里不悲不喜", "仓央嘉措", "not_found", "quote", 1),
    ("D3", "伪作未录", "人生就像一场戏，因为有缘才相聚", None, "not_found", "quote", 1),
    ("D4", "伪作未录", "风萧萧兮易水寒，壮士一去不复返，喝杯奶茶再出发", None, "not_found", "quote", 1),
    ("D5", "伪作未录", "今天天气不错，适合去公园散步喝咖啡", None, "not_found", "quote", 1),
    # E. 繁简混排与标点扰动
    ("E1", "繁简扰动", "床前明月光，疑是地上霜。", "李白", "exact", "quote", 1),
    ("E2", "繁简扰动", "大漠孤煙直，長河落日圓", "王維", "exact", "quote", 1),
    ("E3", "繁简扰动", "會當凌絕頂 一覽眾山小", "杜甫", "exact", "quote", 1),
    ("E4", "繁简扰动", "海內存知己,天涯若比鄰!", None, "exact", "quote", 1),
    ("E5", "繁简扰动", "窗前明月光疑是瓦上霜", "李白", "fuzzy_diff", "quote", 1),
    # F. 长文多引文与提取边界 (article)
    ("F1", "长文抽取", "杜甫写过‘窗前明月光，疑是地上霜’，其实写错了。", None, "author_mismatch", "article", 1),
    ("F2", "长文抽取", "王维诗云「大漠孤烟直，长河落日圆」，气势恢宏。", None, "exact", "article", 1),
    ("F3", "长文抽取", "古人说“海内存知己，天涯若比邻”，并非某人独创。", None, "exact", "article", 1),
    ("F4", "长文抽取", "苏轼的《临江仙》中写道“人生如逆旅，我亦是行人”。", None, "exact", "article", 1),
    ("F5", "长文抽取", "杜甫写过“窗前明月光，疑是地上霜”。王维说“大漠孤烟直，长河落日圆”。苏轼曾说“世上本没有路，走的人多了，也便成了路”。", None, "multi", "article", 3),
]

passed, failed, latencies = 0, [], []
t_all = time.perf_counter()

for cid, cat, text, author, exp_type, mode, exp_cnt in CASES:
    t0 = time.perf_counter()
    if mode == "quote":
        res = verify_quote(quote=text, claimed_author=author, top_k=2)
        got_type = res["data"].get("match_type", "not_found")
        got_cnt = 1
    else:
        res = verify_article(VerifyRequest(text=text))
        items = res.get("items", [])
        got_cnt = len(items)
        got_type = items[0]["match_type"] if got_cnt == 1 else ("multi" if got_cnt == exp_cnt else "mismatch_cnt")
    ms = round((time.perf_counter() - t0) * 1000, 1)
    latencies.append((ms, cid))

    ok = (got_type == exp_type and got_cnt == exp_cnt)
    if ok:
        passed += 1
        print(f"[PASS] {cid} ({cat}) | {ms:5.1f} ms | {got_type}")
    else:
        failed.append((cid, cat, exp_type, got_type, exp_cnt, got_cnt, ms))
        print(f"[FAIL] {cid} ({cat}) | {ms:5.1f} ms | 期望={exp_type}({exp_cnt}) 实际={got_type}({got_cnt})")

max_ms, max_id = max(latencies)
avg_ms = sum(x[0] for x in latencies) / len(latencies)
print("-" * 60)
print(f"回归结果: {passed}/{len(CASES)} 通过 | 总耗时: {time.perf_counter()-t_all:.2f}s")
print(f"性能统计: 平均 {avg_ms:.1f} ms | 最慢 {max_ms:.1f} ms ({max_id})")
if failed:
    print("失败明细:", failed)
