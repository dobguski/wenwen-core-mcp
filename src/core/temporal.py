"""跨库时空校验与暗知识增强模块（M2 · 100% 商业合规）。

依赖（可选，缺失时优雅降级）：
- wenwen_cross_mart.db (owned_all + commercial_ok): 朝代起止、帝王年号、人物高频意象与流派
"""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Optional

from .db import readonly_conn

_DYNASTY_TOKENS = (
    "先秦时期|先秦|西周|东周|春秋|战国|秦朝|秦代|西汉|东汉|两汉|汉朝|汉代|"
    "三国时期|三国|西晋|东晋|两晋|晋朝|晋代|南北朝时期|南北朝|隋朝|隋代|"
    "初唐|盛唐|中唐|晚唐|唐朝|唐代|五代十国时期|五代十国|"
    "北宋|南宋|两宋|宋朝|宋代|辽朝|辽代|金朝|金代|元朝|元代|"
    "晚明|明朝|明代|大明|晚清|清末|清朝|清代|大清|中华民国|民国时期|民国"
)

_BOUNDARY_AFTER_NAME = r"(?=[，。；、？！：“”\"'\s（）\(\)]|曾|写|作|于|在|是|与|和|及|的|之|为|等|也|都|$)"

_DYNASTY_FIGURE_RE = re.compile(
    rf"(?P<dynasty>{_DYNASTY_TOKENS})"
    r"(?:时期|年间)?(?:的)?(?:著名)?(?:诗人|词人|文学家|作家|名士|学者|大臣|画家|书法家)?"
    rf"(?P<figure>[\u4e00-\u9fa5]{{2,4}}?){_BOUNDARY_AFTER_NAME}"
)

_ERA_FIGURE_RE = re.compile(
    r"(?P<era>[\u4e00-\u9fa5]{2,4}?)(?:年间|初年|末年|元年|\d{1,2}年)(?:的|时)?"
    r"(?:诗人|词人|文学家|作家|名士|学者)?"
    rf"(?P<figure>[\u4e00-\u9fa5]{{2,4}}?){_BOUNDARY_AFTER_NAME}"
)

_FIGURE_YEAR_RE = re.compile(
    rf"(?P<figure>[\u4e00-\u9fa5]{{2,4}}?)(?:于|在|生于|卒于|写于|作于)(?:公元(?P<bc>前)?\s*)?"
    r"(?P<year>\d{3,4})\s*年"
)

_YEAR_FIGURE_RE = re.compile(
    r"(?:公元(?P<bc>前)?\s*)(?P<year>\d{3,4})\s*年(?:的|时)?"
    rf"(?:诗人|词人|文学家|作家|名士|学者)?(?P<figure>[\u4e00-\u9fa5]{{2,4}}?){_BOUNDARY_AFTER_NAME}"
)

_FIGURE_STOPWORDS = frozenset({
    "时期", "年间", "以来", "之前", "之后", "文化", "历史", "社会", "经济", "政治",
    "文学", "诗歌", "诗词", "制度", "首都", "皇帝", "人民", "政府", "时代", "社会",
    "初期", "中期", "末期", "前期", "后期", "著名", "代表", "作品", "文章", "经典",
})

_BUILTIN_PARENT_DYNASTY: dict[str, str] = {
    "夏": "先秦", "夏朝": "先秦", "夏代": "先秦",
    "商": "先秦", "商朝": "先秦", "商代": "先秦",
    "周": "先秦", "周朝": "先秦", "周代": "先秦", "西周": "先秦", "东周": "先秦",
    "春秋": "先秦", "战国": "先秦", "先秦": "先秦", "先秦时期": "先秦",
    "秦": "秦", "秦朝": "秦", "秦代": "秦",
    "汉": "汉", "汉朝": "汉", "汉代": "汉", "西汉": "汉", "东汉": "汉", "两汉": "汉",
    "三国": "三国", "三国时期": "三国",
    "晋": "晋", "晋朝": "晋", "晋代": "晋", "西晋": "晋", "东晋": "晋", "两晋": "晋",
    "南北朝": "南北朝", "南北朝时期": "南北朝",
    "隋": "隋", "隋朝": "隋", "隋代": "隋",
    "唐": "唐", "唐朝": "唐", "唐代": "唐", "初唐": "唐", "盛唐": "唐", "中唐": "唐", "晚唐": "唐",
    "五代十国": "五代十国", "五代十国时期": "五代十国",
    "宋": "宋", "宋朝": "宋", "宋代": "宋", "北宋": "宋", "南宋": "宋", "两宋": "宋",
    "辽": "辽", "辽朝": "辽", "辽代": "辽",
    "金": "金", "金朝": "金", "金代": "金",
    "元": "元", "元朝": "元", "元代": "元",
    "明": "明", "明朝": "明", "明代": "明", "大明": "明", "晚明": "明",
    "清": "清", "清朝": "清", "清代": "清", "大清": "清", "晚清": "清", "清末": "清",
    "民国": "民国", "民国时期": "民国", "中华民国": "民国",
}


def normalize_parent_dynasty(dynasty: Optional[str]) -> str:
    raw = (dynasty or "").strip()
    if not raw:
        return ""
    if raw in _BUILTIN_PARENT_DYNASTY:
        return _BUILTIN_PARENT_DYNASTY[raw]
    for k, v in _BUILTIN_PARENT_DYNASTY.items():
        if raw.startswith(k):
            return v
    return raw


def _parse_int_year(val: Any) -> Optional[int]:
    if val is None:
        return None
    if isinstance(val, int):
        return val
    s = str(val).strip()
    if not s:
        return None
    m = re.search(r"-?\d{1,4}", s)
    return int(m.group(0)) if m else None


def extract_temporal_bindings(text: str, cross_db: Optional[Path] = None) -> list[dict[str, Any]]:
    """从长文中抽取「朝代/年号/公元纪年 + 人物」绑定关系（最多 20 条）。"""
    bindings: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    for m in _DYNASTY_FIGURE_RE.finditer(text):
        fig = m.group("figure").strip()
        dyn = m.group("dynasty").strip()
        if fig in _FIGURE_STOPWORDS or len(fig) < 2:
            continue
        key = ("dynasty", fig, dyn)
        if key not in seen:
            seen.add(key)
            bindings.append({"kind": "dynasty", "figure": fig, "dynasty": dyn})
        if len(bindings) >= 20:
            return bindings

    if cross_db and cross_db.exists():
        with readonly_conn(cross_db) as conn:
            era_set = {
                r[0] for r in conn.execute("SELECT DISTINCT era_name FROM era_timeline").fetchall()
            }
        for m in _ERA_FIGURE_RE.finditer(text):
            era = m.group("era").strip()
            fig = m.group("figure").strip()
            if era not in era_set or fig in _FIGURE_STOPWORDS or len(fig) < 2:
                continue
            key = ("era", fig, era)
            if key not in seen:
                seen.add(key)
                bindings.append({"kind": "era", "figure": fig, "era": era})
            if len(bindings) >= 20:
                return bindings

    for pat in (_FIGURE_YEAR_RE, _YEAR_FIGURE_RE):
        for m in pat.finditer(text):
            fig = m.group("figure").strip()
            if fig in _FIGURE_STOPWORDS or len(fig) < 2:
                continue
            yr = int(m.group("year"))
            if m.group("bc"):
                yr = -yr
            key = ("year", fig, str(yr))
            if key not in seen:
                seen.add(key)
                bindings.append({"kind": "year", "figure": fig, "year": yr})
            if len(bindings) >= 20:
                return bindings

    return bindings


def _ranges_overlap(a1: int, a2: int, b1: int, b2: int, tol: int = 5) -> bool:
    return max(a1, b1 - tol) <= min(a2, b2 + tol)


def check_figure_temporal_conflicts(
    figure_name: str,
    profile: Optional[dict[str, Any]],
    bindings: list[dict[str, Any]],
    cross_db: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """根据人物档案与时空绑定，检测朝代/年号/公元纪年穿越冲突。"""
    if not profile:
        return []

    issues: list[dict[str, Any]] = []
    actual_dyn = (profile.get("dynasty") or "").strip()
    actual_parent = normalize_parent_dynasty(actual_dyn)
    birth = _parse_int_year(profile.get("birth_year"))
    death = _parse_int_year(profile.get("death_year"))

    cross_conn: Optional[sqlite3.Connection] = None
    if cross_db and cross_db.exists():
        cross_conn = sqlite3.connect(f"file:{cross_db}?mode=ro", uri=True)
        cross_conn.row_factory = sqlite3.Row

    try:
        for b in bindings:
            if b.get("figure") != figure_name:
                continue
            kind = b["kind"]

            if kind == "dynasty":
                claimed_dyn = b["dynasty"]
                claimed_parent = normalize_parent_dynasty(claimed_dyn)
                if actual_parent and claimed_parent and claimed_parent != actual_parent:
                    # 若有起止年份，再确认生卒区间是否与声称朝代有交集（跨朝代人物如宋末元初/明末清初不误报）
                    overlaps_claimed = False
                    if cross_conn is not None and birth is not None and death is not None:
                        drow = cross_conn.execute(
                            "SELECT start_year, end_year FROM dynasty_timeline WHERE alias=?",
                            (claimed_dyn,),
                        ).fetchone()
                        if drow and _ranges_overlap(birth, death, int(drow["start_year"]), int(drow["end_year"]), tol=2):
                            overlaps_claimed = True
                    if not overlaps_claimed:
                        issues.append({
                            "severity": "high",
                            "category": "figure_dynasty_mismatch",
                            "figure": figure_name,
                            "claimed_dynasty": claimed_dyn,
                            "actual_dynasty": actual_dyn,
                            "message": f"人物朝代冲突：文中称「{claimed_dyn}{figure_name}」，但「{figure_name}」实为{actual_dyn}人物。",
                        })

            elif kind == "era" and cross_conn is not None:
                era = b["era"]
                erows = cross_conn.execute(
                    "SELECT dynasty_name, parent_dynasty, ruler_name, reign_start, reign_end FROM era_timeline WHERE era_name=?",
                    (era,),
                ).fetchall()
                if not erows:
                    continue
                matched_any = False
                for er in erows:
                    rs, re_ = er["reign_start"], er["reign_end"]
                    if birth is not None and death is not None and rs is not None and re_ is not None:
                        if _ranges_overlap(birth, death, int(rs), int(re_), tol=5):
                            matched_any = True
                            break
                    elif actual_parent and er["parent_dynasty"] == actual_parent:
                        matched_any = True
                        break
                if not matched_any and (actual_parent or (birth is not None and death is not None)):
                    sample = erows[0]
                    issues.append({
                        "severity": "high",
                        "category": "figure_era_anachronism",
                        "figure": figure_name,
                        "era": era,
                        "message": (
                            f"年号时空穿越：「{era}」为{sample['dynasty_name']}（{sample['reign_start']}—{sample['reign_end']}）年号，"
                            f"与{actual_dyn or ''}人物「{figure_name}」（{birth or '?'}—{death or '?'}）时代不符。"
                        ),
                    })

            elif kind == "year":
                yr = int(b["year"])
                out_of_range = False
                if birth is not None and death is not None:
                    out_of_range = not (birth - 5 <= yr <= death + 5)
                elif death is not None:
                    out_of_range = yr > death + 5 or yr < death - 110
                elif birth is not None:
                    out_of_range = yr < birth - 5 or yr > birth + 110
                if out_of_range:
                    issues.append({
                        "severity": "high",
                        "category": "figure_year_anachronism",
                        "figure": figure_name,
                        "year": yr,
                        "message": (
                            f"纪年时空穿越：文中将「{figure_name}」与公元 {yr} 年关联，"
                            f"但其生卒年为 {birth or '?'}—{death or '?'}。"
                        ),
                    })
    finally:
        if cross_conn is not None:
            cross_conn.close()

    return issues


def enrich_figure_cross_knowledge(anchor_id: Optional[str], cross_db: Optional[Path]) -> dict[str, Any]:
    """从 wenwen_cross_mart.db 读取人物高频意象与所属流派。"""
    if not anchor_id or not cross_db or not cross_db.exists():
        return {"top_imageries": [], "schools": []}

    with readonly_conn(cross_db) as conn:
        img_row = conn.execute(
            "SELECT top_imageries_json, imagery_work_count FROM figure_imagery_top WHERE anchor_id=?",
            (anchor_id,),
        ).fetchone()
        school_rows = conn.execute(
            "SELECT school_name, role FROM figure_schools WHERE anchor_id=?",
            (anchor_id,),
        ).fetchall()

    top_imageries = []
    if img_row and img_row["top_imageries_json"]:
        try:
            top_imageries = json.loads(img_row["top_imageries_json"])
        except Exception:
            top_imageries = []

    schools = [{"name": r["school_name"], "role": r["role"] or ""} for r in school_rows]
    return {"top_imageries": top_imageries, "schools": schools}
