"""术语表 / 人名表 / 上下文 的读取、候选提取与提示词片段。"""
from __future__ import annotations

import re

from .util import has_kana, read_json, atomic_write_json

CHARACTER_KINDS = {
    "actor_name", "actor_nickname", "speaker_name", "name_change", "nickname_change",
}

KATAKANA_RUN = re.compile(r"[\u30a1-\u30f6\u30fc]{3,}")
KATAKANA_STOPWORDS = {
    "アタシ", "アンタ", "テメェ", "オマエ", "キモチ", "キモチイイ", "スッキリ", "ビクビク",
    "カワイイ", "スケベ", "エッチ", "ガマン", "カッコ", "チュー", "ハァハァ", "アアア",
    "ウウウ", "オオオ", "エエエ", "ンンン", "フフフ", "ヘヘヘ", "ハハハ", "ッッッ",
}
_SMALL_KANA = set("ーッァィゥェォャュョヮヵヶ")
_CTRL_SNIFF = re.compile(r"\\[A-Za-z]+\[|<[^<>]+>|%[0-9A-Za-z]|_[A-Za-z][A-Za-z0-9_]*")


def default_glossary() -> dict:
    return {"context": "", "characters": [], "terms": []}


def load_glossary(path: str) -> dict:
    g = read_json(path, None)
    if not isinstance(g, dict):
        return default_glossary()
    g.setdefault("context", "")
    g.setdefault("characters", [])
    g.setdefault("terms", [])
    return g


def save_glossary(path: str, glossary: dict):
    atomic_write_json(path, glossary, indent=2)


def _clean_entry(e) -> dict:
    if not isinstance(e, dict):
        return {"jp": "", "zh": "", "note": ""}
    return {"jp": str(e.get("jp", "")).strip(), "zh": str(e.get("zh", "")).strip(), "note": str(e.get("note", "")).strip()}


def normalize_glossary(g: dict) -> dict:
    return {
        "context": str(g.get("context") or ""),
        "characters": [_clean_entry(e) for e in g.get("characters") or [] if str(e.get("jp", "")).strip()],
        "terms": [_clean_entry(e) for e in g.get("terms") or [] if str(e.get("jp", "")).strip()],
    }


def find_entry(glossary: dict, section: str, jp: str):
    for e in glossary.get(section) or []:
        if e.get("jp") == jp:
            return e
    return None


def upsert_entry(glossary: dict, section: str, jp: str, zh: str, note: str = "", overwrite: bool = False):
    jp = (jp or "").strip()
    if not jp:
        return False
    e = find_entry(glossary, section, jp)
    if e is not None:
        if zh and (overwrite or not e.get("zh")):
            e["zh"] = zh.strip()
            if note:
                e["note"] = note.strip()
            return True
        return False
    glossary.setdefault(section, []).append({"jp": jp, "zh": (zh or "").strip(), "note": (note or "").strip()})
    return True


def extract_candidates(units: list[dict], max_chars: int = 80, max_terms: int = 60) -> dict:
    """从文本里提出人名候选与高频片假名词候选（只填原文，译名留给用户/AI 填写）。"""
    chars: dict[str, int] = {}
    katakana: dict[str, int] = {}
    for u in units:
        src = u.get("source") or ""
        if u["kind"] in CHARACTER_KINDS:
            v = src.strip()
            if 0 < len(v) <= 16 and not _CTRL_SNIFF.search(v) and not re.search(r"[0-9０-９]", v):
                chars[v] = chars.get(v, 0) + 1
        if u.get("phase") == "text":
            for m in KATAKANA_RUN.finditer(src):
                w = m.group(0)
                if len(w) > 14 or w in KATAKANA_STOPWORDS:
                    continue
                if len(set(w)) <= 1 or all(c in _SMALL_KANA for c in w):
                    continue
                katakana[w] = katakana.get(w, 0) + 1
    char_sorted = sorted(chars.items(), key=lambda kv: (-kv[1], kv[0]))[:max_chars]
    term_sorted = sorted(
        [(w, c) for w, c in katakana.items() if c >= 2 and w not in chars],
        key=lambda kv: (-kv[1], kv[0]),
    )[:max_terms]
    return {
        "characters": [{"jp": w, "zh": "", "note": "", "count": c} for w, c in char_sorted],
        "terms": [{"jp": w, "zh": "", "note": "", "count": c} for w, c in term_sorted],
    }


def merge_candidates(glossary: dict, candidates: dict) -> int:
    """把候选中尚未出现的条目追加进术语表（不带 count 字段）。返回新增数。"""
    added = 0
    for section in ("characters", "terms"):
        for c in candidates.get(section) or []:
            jp = c.get("jp")
            if jp and find_entry(glossary, section, jp) is None:
                glossary.setdefault(section, []).append({"jp": jp, "zh": "", "note": ""})
                added += 1
    return added


def format_table(entries: list[dict], limit: int) -> list[str]:
    """只把已填写译名的条目送进提示词，最多 limit 条，避免候选空条目占用上下文。"""
    lines = []
    for e in entries:
        if len(lines) >= limit:
            break
        jp, zh, note = (e.get("jp") or "").strip(), (e.get("zh") or "").strip(), (e.get("note") or "").strip()
        if not jp or not zh:
            continue
        line = f"- 「{jp}」 → 「{zh}」"
        if note:
            line += f"（{note}）"
        lines.append(line)
    return lines


def glossary_prompt_block(glossary: dict, max_chars: int = 150, max_terms: int = 350) -> str:
    glossary = normalize_glossary(glossary)
    parts: list[str] = []
    ctx = glossary["context"].strip()
    if ctx:
        parts.append("【游戏上下文与文风要求】\n" + ctx[:6000])
    char_lines = format_table(glossary["characters"], max_chars)
    if char_lines:
        parts.append("【人名/角色名对照表】\n以下译名必须严格使用（未列出译名的角色名请自译并保持前后一致）：\n" + "\n".join(char_lines))
    term_lines = format_table(glossary["terms"], max_terms)
    if term_lines:
        parts.append("【术语对照表】\n以下专有名词/术语译名必须严格使用（未列出译名的术语请自译并保持前后一致）：\n" + "\n".join(term_lines))
    return "\n\n".join(parts)


def merged_glossary_lookup(glossary: dict) -> list[tuple[str, str]]:
    """返回 (日文, 中文) 列表，供 QA 检查术语一致性。人名为先。"""
    out = []
    for section in ("characters", "terms"):
        for e in glossary.get(section) or []:
            jp, zh = (e.get("jp") or "").strip(), (e.get("zh") or "").strip()
            if jp and zh:
                out.append((jp, zh))
    return out
