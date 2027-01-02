"""轻量零 PyTorch 依赖的公版诗文/典籍语义检索内核（BGE-small-zh-v1.5 int8 ONNX + int8 NPZ）。

严格遵循商业合规与低配 ECS 约束：
- 模型：BAAI/bge-small-zh-v1.5（MIT 许可，22.9 MB 量化 ONNX），纯 Python WordPiece 分词（零 transformers/torch 依赖）；
- 索引：仅加载商业安全集市（wenwen_mart_a / wenwen_imagery_mart / wenwen_classics_mart）生成的 int8 紧凑向量（32.5 MB）；
- 边界：仅用于「按意境/自然语言寻诗找典籍」，与确定性零幻觉引文核查 verify_quote 物理隔离。
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Optional

import numpy as np

try:
    import onnxruntime as ort  # type: ignore
except Exception:  # pragma: no cover - optional runtime
    ort = None

from .db import build_locator, make_response, readonly_conn

LOGGER = logging.getLogger("wenwen.semantic")

BGE_QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："
VALID_SCOPES = ("all", "famous_lines", "classic_passages", "poems", "full_works")


def _is_cjk_char(cp: int) -> bool:
    return (
        (0x4E00 <= cp <= 0x9FFF)
        or (0x3400 <= cp <= 0x4DBF)
        or (0x20000 <= cp <= 0x2A6DF)
        or (0x2A700 <= cp <= 0x2B73F)
        or (0x2B740 <= cp <= 0x2B81F)
        or (0x2B820 <= cp <= 0x2CEAF)
        or (0xF900 <= cp <= 0xFAFF)
        or (0x2F800 <= cp <= 0x2FA1F)
    )


def _is_punctuation(ch: str) -> bool:
    cp = ord(ch)
    if (33 <= cp <= 47) or (58 <= cp <= 64) or (91 <= cp <= 96) or (123 <= cp <= 126):
        return True
    return unicodedata.category(ch).startswith("P")


class PureBertWordPieceTokenizer:
    """Zero-dependency BERT WordPiece tokenizer matching HuggingFace BertTokenizer for Chinese."""

    def __init__(self, vocab_path: str | Path) -> None:
        vocab: dict[str, int] = {}
        with Path(vocab_path).open("r", encoding="utf-8") as fh:
            for idx, raw in enumerate(fh):
                tok = raw.rstrip("\r\n")
                if tok:
                    vocab[tok] = idx
        self.vocab = vocab
        self.cls_id = vocab.get("[CLS]", 101)
        self.sep_id = vocab.get("[SEP]", 102)
        self.unk_id = vocab.get("[UNK]", 100)
        self.pad_id = vocab.get("[PAD]", 0)

    def _basic_tokenize(self, text: str) -> list[str]:
        chars: list[str] = []
        for ch in text.lower():
            cp = ord(ch)
            if cp == 0 or cp == 0xFFFD or unicodedata.category(ch).startswith("C"):
                continue
            if _is_cjk_char(cp) or _is_punctuation(ch):
                chars.append(" ")
                chars.append(ch)
                chars.append(" ")
            elif ch.isspace():
                chars.append(" ")
            else:
                chars.append(ch)
        return [tok for tok in "".join(chars).split() if tok]

    def _wordpiece(self, token: str) -> list[int]:
        if token in self.vocab:
            return [self.vocab[token]]
        ids: list[int] = []
        start = 0
        n = len(token)
        while start < n:
            end = n
            found: Optional[int] = None
            while start < end:
                sub = token[start:end]
                if start > 0:
                    sub = "##" + sub
                tid = self.vocab.get(sub)
                if tid is not None:
                    found = tid
                    break
                end -= 1
            if found is None:
                return [self.unk_id]
            ids.append(found)
            start = end
        return ids

    def encode(self, text: str, max_length: int = 128) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        token_ids: list[int] = [self.cls_id]
        for tok in self._basic_tokenize(text):
            token_ids.extend(self._wordpiece(tok))
            if len(token_ids) >= max_length - 1:
                break
        token_ids = token_ids[: max_length - 1]
        token_ids.append(self.sep_id)
        input_ids = np.asarray([token_ids], dtype=np.int64)
        attention_mask = np.ones_like(input_ids, dtype=np.int64)
        token_type_ids = np.zeros_like(input_ids, dtype=np.int64)
        return input_ids, attention_mask, token_type_ids


def _chunked_int8_topk(
    ids: np.ndarray,
    vectors: np.ndarray,
    row_norms: np.ndarray,
    query_vec: np.ndarray,
    k: int = 10,
) -> list[tuple[int, float]]:
    count = int(len(ids))
    q = np.asarray(query_vec, dtype=np.float32).reshape(-1)
    nq = float(np.linalg.norm(q))
    if nq < 1e-8 or count == 0:
        return []
    q = q / nq
    chunk = 16384
    scores = np.empty(count, dtype=np.float32)
    for s in range(0, count, chunk):
        e = min(count, s + chunk)
        dots = vectors[s:e].astype(np.float32) @ q
        scores[s:e] = dots / row_norms[s:e]
    take = min(count, max(1, int(k)))
    if take < count:
        idx = np.argpartition(-scores, take - 1)[:take]
        order = idx[np.argsort(-scores[idx], kind="stable")]
    else:
        order = np.argsort(-scores, kind="stable")
    return [(int(ids[int(i)]), float(scores[int(i)])) for i in order]


class _Int8Bucket:
    def __init__(self, path: Path) -> None:
        self.path = path
        with np.load(path, allow_pickle=False) as payload:
            self.ids = np.ascontiguousarray(payload["ids"], dtype=np.int64)
            self.vectors = np.ascontiguousarray(payload["vectors"], dtype=np.int8)
            scales = np.asarray(payload["scales"], dtype=np.float32).reshape(-1)
            norms = np.linalg.norm(self.vectors.astype(np.float32), axis=1)
            self.row_norms = np.maximum(norms, np.float32(1e-8))
            self.scales = scales
        self.count = int(len(self.ids))

    def top_k(self, query_vec: np.ndarray, k: int = 10) -> list[tuple[int, float]]:
        return _chunked_int8_topk(self.ids, self.vectors, self.row_norms, query_vec, k)


class _MmapInt8Bucket:
    """Memory-mapped int8 vector bucket for 600k+ works without RAM bloat."""

    def __init__(self, mmap_dir: Path) -> None:
        self.path = mmap_dir
        self.ids = np.load(mmap_dir / "ids.npy", mmap_mode="r")
        self.vectors = np.load(mmap_dir / "vectors.npy", mmap_mode="r")
        self.row_norms = np.load(mmap_dir / "row_norms.npy", mmap_mode="r")
        self.count = int(len(self.ids))

    def top_k(self, query_vec: np.ndarray, k: int = 10) -> list[tuple[int, float]]:
        return _chunked_int8_topk(self.ids, self.vectors, self.row_norms, query_vec, k)


class SemanticSearchIndex:
    """Thread-safe lazy loader for BGE-small-zh-v1.5 ONNX + commercial int8 semantic buckets."""

    def __init__(self, semantic_dir: str | Path, intra_threads: int = 2) -> None:
        self.root = Path(semantic_dir)
        self.intra_threads = max(1, int(intra_threads))
        self._lock = threading.Lock()
        self._loaded = False
        self._tokenizer: Optional[PureBertWordPieceTokenizer] = None
        self._session: Any = None
        self._input_names: set[str] = set()
        self._buckets: dict[str, _Int8Bucket] = {}

    def _model_paths(self) -> tuple[Optional[Path], Optional[Path]]:
        model_candidates = [
            self.root / "bge-small-zh-v1.5" / "model_quantized.onnx",
            self.root / "model_quantized.onnx",
            self.root / "bge-small-zh-v1.5" / "model.onnx",
        ]
        vocab_candidates = [
            self.root / "bge-small-zh-v1.5" / "vocab.txt",
            self.root / "vocab.txt",
        ]
        m = next((p for p in model_candidates if p.is_file()), None)
        v = next((p for p in vocab_candidates if p.is_file()), None)
        return m, v

    def is_ready(self) -> bool:
        if ort is None or not self.root.is_dir():
            return False
        m, v = self._model_paths()
        if m is None or v is None:
            return False
        return any(
            (self.root / fname).is_file()
            for fname in (
                "aeyoome_famous_lines_bge_small_int8.npz",
                "aeyoome_classic_passages_bge_small_int8.npz",
                "aeyoome_curated50k_poems_bge_small_int8.npz",
                "full602k_mmap/vectors.npy",
            )
        )

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            if ort is None:
                raise RuntimeError("onnxruntime is not installed")
            m_path, v_path = self._model_paths()
            if m_path is None or v_path is None:
                raise FileNotFoundError(f"BGE ONNX or vocab.txt missing under {self.root}")
            self._tokenizer = PureBertWordPieceTokenizer(v_path)
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = self.intra_threads
            opts.inter_op_num_threads = 1
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            self._session = ort.InferenceSession(
                str(m_path), sess_options=opts, providers=["CPUExecutionProvider"]
            )
            self._input_names = {i.name for i in self._session.get_inputs()}

            mapping = {
                "famous_lines": "aeyoome_famous_lines_bge_small_int8.npz",
                "classic_passages": "aeyoome_classic_passages_bge_small_int8.npz",
                "poems": "aeyoome_curated50k_poems_bge_small_int8.npz",
            }
            for key, fname in mapping.items():
                p = self.root / fname
                if p.is_file():
                    self._buckets[key] = _Int8Bucket(p)

            mmap_dir = self.root / "full602k_mmap"
            if (mmap_dir / "vectors.npy").is_file():
                full_bucket = _MmapInt8Bucket(mmap_dir)
                self._buckets["full_works"] = full_bucket
                if os.getenv("WENWEN_SEMANTIC_FULL_MMAP", "").strip() == "1":
                    self._buckets["poems"] = full_bucket
            self._loaded = True

    def encode_query(self, query: str) -> np.ndarray:
        self._ensure_loaded()
        assert self._tokenizer is not None and self._session is not None
        input_ids, attention_mask, token_type_ids = self._tokenizer.encode(
            BGE_QUERY_PREFIX + query.strip(), max_length=128
        )
        feeds = {"input_ids": input_ids, "attention_mask": attention_mask}
        if "token_type_ids" in self._input_names:
            feeds["token_type_ids"] = token_type_ids
        out = self._session.run(None, feeds)[0]
        vec = np.asarray(out[0, 0], dtype=np.float32) if out.ndim == 3 else np.asarray(out[0], dtype=np.float32)
        norm = float(np.linalg.norm(vec))
        return vec / max(norm, 1e-8)

    def search(
        self,
        query: str,
        *,
        scope: str = "all",
        limit: int = 8,
        works_db: Optional[Path] = None,
        imagery_mart_db: Optional[Path] = None,
        classics_mart_db: Optional[Path] = None,
        license_profile: str = "commercial",
        hub_base_url: str = "https://aeyoome.com",
        snapshot_version: str = "",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        q = (query or "").strip()
        if not q:
            return make_response(
                "error",
                {"message": "请输入想查找的意境、主题或白话描述"},
                [],
                ["query 不能为空"],
                t0,
                license_profile=license_profile,
                snapshot_version=snapshot_version,
            )
        sc_norm = (scope or "all").strip().lower()
        if sc_norm not in VALID_SCOPES:
            sc_norm = "all"
        top_n = max(1, min(int(limit or 8), 20))

        self._ensure_loaded()
        q_vec = self.encode_query(q)
        target_buckets = (
            [k for k in ("famous_lines", "poems", "classic_passages") if k in self._buckets]
            if sc_norm == "all"
            else ([sc_norm] if sc_norm in self._buckets else [])
        )
        if not target_buckets:
            return make_response(
                "not_found",
                {"query": q, "scope": sc_norm, "items": []},
                [],
                ["未配置对应的语义向量索引"],
                t0,
                license_profile=license_profile,
                snapshot_version=snapshot_version,
            )

        raw_hits: list[tuple[str, int, float]] = []
        per_bucket = top_n if len(target_buckets) == 1 else max(4, (top_n + 1) // 2 + 2)
        for bname in target_buckets:
            for rid, score in self._buckets[bname].top_k(q_vec, k=per_bucket):
                raw_hits.append((bname, rid, score))

        raw_hits.sort(key=lambda x: -x[2])
        selected = raw_hits[:top_n]

        # Hydrate metadata from readonly commercial marts
        fam_map: dict[int, dict[str, Any]] = {}
        cls_map: dict[int, dict[str, Any]] = {}
        wrk_map: dict[int, dict[str, Any]] = {}

        fam_ids = [rid for b, rid, _ in selected if b == "famous_lines"]
        if fam_ids and imagery_mart_db and imagery_mart_db.exists():
            with readonly_conn(imagery_mart_db) as con:
                ph = ",".join("?" for _ in fam_ids)
                for r in con.execute(
                    f"SELECT id, line_text, anchor_id, author, work_title FROM famous_lines WHERE id IN ({ph})",
                    fam_ids,
                ).fetchall():
                    fam_map[int(r["id"])] = dict(r)

        cls_ids = [rid for b, rid, _ in selected if b == "classic_passages"]
        if cls_ids and classics_mart_db and classics_mart_db.exists():
            with readonly_conn(classics_mart_db) as con:
                ph = ",".join("?" for _ in cls_ids)
                for r in con.execute(
                    f"SELECT id, book_title, author, category, chapter_title, content FROM classic_passages WHERE id IN ({ph})",
                    cls_ids,
                ).fetchall():
                    cls_map[int(r["id"])] = dict(r)

        wrk_ids = [rid for b, rid, _ in selected if b in ("poems", "full_works")]
        if wrk_ids and works_db and works_db.exists():
            with readonly_conn(works_db) as con:
                ph = ",".join("?" for _ in wrk_ids)
                for r in con.execute(
                    f"SELECT id, figure_id, author, title, dynasty, content FROM works WHERE id IN ({ph})",
                    wrk_ids,
                ).fetchall():
                    wrk_map[int(r["id"])] = dict(r)

        items: list[dict[str, Any]] = []
        locators: list[dict[str, Any]] = []
        for bname, rid, score in selected:
            if bname == "famous_lines" and rid in fam_map:
                row = fam_map[rid]
                text_val = str(row.get("line_text") or "")
                items.append({
                    "kind": "famous_line",
                    "id": rid,
                    "score": round(score, 4),
                    "author": row.get("author") or "",
                    "title": row.get("work_title") or "",
                    "text": text_val,
                    "anchor_id": row.get("anchor_id") or "",
                })
                if row.get("anchor_id"):
                    locators.append(
                        build_locator(
                            db="wenwen_imagery_mart",
                            table="famous_lines",
                            record_id=str(rid),
                            anchor_id=str(row["anchor_id"]),
                            source_label=f"{row.get('author') or ''}《{row.get('work_title') or ''}》",
                            excerpt=text_val[:120],
                            entity_type="figure",
                            hub_base_url=hub_base_url,
                        )
                    )
            elif bname == "classic_passages" and rid in cls_map:
                row = cls_map[rid]
                snippet = " ".join(str(row.get("content") or "").split())[:220]
                items.append({
                    "kind": "classic_passage",
                    "id": rid,
                    "score": round(score, 4),
                    "book_title": row.get("book_title") or "",
                    "chapter_title": row.get("chapter_title") or "",
                    "author": row.get("author") or "",
                    "category": row.get("category") or "",
                    "text": snippet,
                })
                locators.append(
                    build_locator(
                        db="wenwen_classics_mart",
                        table="classic_passages",
                        record_id=str(rid),
                        anchor_id=str(rid),
                        source_label=f"《{row.get('book_title') or ''}》{row.get('chapter_title') or ''}",
                        excerpt=snippet[:120],
                        entity_type="classic",
                        hub_base_url=hub_base_url,
                    )
                )
            elif bname in ("poems", "full_works") and rid in wrk_map:
                row = wrk_map[rid]
                snippet = " ".join(str(row.get("content") or "").split())[:180]
                items.append({
                    "kind": "poem",
                    "work_id": rid,
                    "score": round(score, 4),
                    "dynasty": row.get("dynasty") or "",
                    "author": row.get("author") or "",
                    "title": row.get("title") or "",
                    "text": snippet,
                    "evidence_url": f"{hub_base_url.rstrip('/')}/gallery/work/{rid}?utm_source=wenwen_mcp",
                })
                locators.append(
                    build_locator(
                        db="wenwen_mart_a",
                        table="works",
                        record_id=str(rid),
                        anchor_id=str(rid),
                        source_label=f"[{row.get('dynasty') or ''}] {row.get('author') or ''}《{row.get('title') or ''}》",
                        excerpt=snippet[:120],
                        entity_type="work",
                        hub_base_url=hub_base_url,
                    )
                )

        return make_response(
            "ok" if items else "not_found",
            {
                "query": q,
                "scope": sc_norm,
                "model": "BAAI/bge-small-zh-v1.5 (int8)",
                "items": items,
            },
            locators[:8],
            ["语义相似度检索仅供意境选句参考，引文真伪核查请使用 verify_quote。"],
            t0,
            license_profile=license_profile,
            snapshot_version=snapshot_version,
        )
