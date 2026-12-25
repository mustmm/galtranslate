"""通用工具：文本检测、控制符保护/还原、原子写入、哈希。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time

# 日文假名（含半角片假名）与汉字（不含 ・ ー ゛ ゜ 等标点/长音符，避免中文译名误报）
KANA_RE = re.compile(r"[\u3041-\u3096\u309d\u309e\u30a1-\u30fa\u30fd\u30fe\u31f0-\u31ff\uff66-\uff9f]")
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
JP_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")

# 受保护的片段：RPG Maker 控制符、插件标签、%1/_name 占位符、真实换行
_PROTECT_PATTERNS = [
    r"\\[A-Za-z]+\[[^\]]*\]",                 # \C[3] \I[65] \N[1] \aatk[1]
    # 插件/标签保护：仅保护不含日文的尖括号标签（<WordWrap>、<\V[501]> 等）。
    # 含日文的尖括号内容是可见的说话人名字框（如 <街道の旅人A>），必须交给模型翻译。
    r"<[^<>\n\u3040-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]{1,80}>",
    r"\\[A-Za-z]+",                           # \n \fr \G \P
    r"\\[{}.|!<>^$\\]",                       # \{ \} \. \| \! \> \< \^ \$ \\
    r"%[0-9]+",
    r"%[A-Za-z]",
    r"_[A-Za-z][A-Za-z0-9_]*",                # 插件占位符 _name _num _actor
    r"\r\n|\n|\r",                             # 换行
]
PROTECT_RE = re.compile("|".join(_PROTECT_PATTERNS))
TOKEN_RE = re.compile(r"⟦(\d+)⟧")


def sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def has_jp(text) -> bool:
    return isinstance(text, str) and bool(JP_RE.search(text))


def has_kana(text) -> bool:
    return isinstance(text, str) and bool(KANA_RE.search(text))


def needs_translation(text) -> bool:
    """是否作为待译条目：含日文假名或汉字。"""
    return has_jp(text)


def mask_text(text: str):
    """把控制符/标签/占位符/换行替换为 ⟦n⟧，返回 (masked, tokens)。"""
    tokens: list[str] = []

    def repl(m):
        tokens.append(m.group(0))
        return f"⟦{len(tokens) - 1}⟧"

    masked = PROTECT_RE.sub(repl, text)
    return masked, tokens


def unmask_text(masked: str, tokens: list[str]) -> str:
    """把 ⟦n⟧ 还原；未知编号保持原样（由校验逻辑报错）。"""
    def repl(m):
        idx = int(m.group(1))
        if 0 <= idx < len(tokens):
            return tokens[idx]
        return m.group(0)

    return TOKEN_RE.sub(repl, masked)


def token_counts(text: str) -> dict:
    out: dict[str, int] = {}
    for m in TOKEN_RE.finditer(text or ""):
        k = m.group(0)
        out[k] = out.get(k, 0) + 1
    return out


def tokens_ok(source_masked: str, translated_masked: str) -> bool:
    """译文中的占位符数量/编号必须与原文完全一致。"""
    return token_counts(source_masked) == token_counts(translated_masked)


def parse_json_loose(content: str):
    """解析模型输出的 JSON（容忍 ```json 代码围栏和前后缀文字）。"""
    if content is None:
        raise ValueError("空响应")
    s = content.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    try:
        return json.loads(s)
    except Exception:
        pass
    # 从第一个 { 到最后一个 }
    a = s.find("{")
    b = s.rfind("}")
    if a >= 0 and b > a:
        frag = s[a:b + 1]
        try:
            return json.loads(frag)
        except Exception:
            # 去掉尾随逗号再试
            frag2 = re.sub(r",\s*([}\]])", r"\1", frag)
            return json.loads(frag2)
    a = s.find("[")
    b = s.rfind("]")
    if a >= 0 and b > a:
        return json.loads(s[a:b + 1])
    raise ValueError("响应不是合法 JSON: " + s[:200])


def atomic_write_text(path: str, text: str, encoding: str = "utf-8"):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path: str, obj, indent: int = 1):
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=indent))


def read_json(path: str, default=None):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def safe_filename(name: str, max_len: int = 60) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name).strip(" .")
    return (name or "game")[:max_len]


def slug_for_game(game_dir: str, title: str) -> str:
    """项目目录名：可读标题 + 路径哈希，避免中文/特殊字符问题。"""
    h = hashlib.sha1(os.path.normcase(os.path.abspath(game_dir)).encode("utf-8")).hexdigest()[:6]
    ascii_part = re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_").lower()[:24]
    if not ascii_part:
        ascii_part = "game"
    return f"{ascii_part}_{h}"


def count_cjk_or_kana(s: str) -> int:
    return len(JP_RE.findall(s or ""))
