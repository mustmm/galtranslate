"""译文质量检查（QA）：漏译、控制符/占位符、残留假名、长度异常、术语一致性。"""
from __future__ import annotations

from collections import Counter

from .glossary import merged_glossary_lookup
from .translator import active_entry, validate_translation
from .util import KANA_RE, has_kana, has_jp, now_str


def _where(u: dict) -> str:
    meta = u.get("meta") or {}
    bits = [u.get("file") or ""]
    if meta.get("map"):
        bits.append(str(meta["map"]))
    if meta.get("event_id"):
        bits.append(f"ev{meta['event_id']}")
    if meta.get("page") is not None:
        bits.append(f"p{meta['page']}")
    if meta.get("command_index") is not None:
        bits.append(f"cmd{meta['command_index']}")
    if meta.get("system_key"):
        bits.append(f"msg:{meta['system_key']}")
    if meta.get("plugin"):
        bits.append(f"{meta['plugin']}:{meta.get('param')}")
    if meta.get("db_id") is not None:
        bits.append(f"#{meta['db_id']}:{meta.get('field')}")
    return ":".join(str(b) for b in bits if b)


def _clip(s: str, n: int = 220) -> str:
    s = s or ""
    s = s.replace("\r", "")
    return s if len(s) <= n else s[:n] + "…"


def run_qa(units: list[dict], store: dict, glossary: dict) -> dict:
    issues: list[dict] = []
    total = 0
    translated = 0
    missing = 0
    failed = 0
    glossary_pairs = [(jp, zh) for jp, zh in merged_glossary_lookup(glossary) if len(jp) >= 2 and jp != zh]
    by_code: Counter = Counter()

    for u in units:
        src = u.get("source") or ""
        if not has_jp(src):
            continue
        total += 1
        e = store.get(u.get("id"))
        uid = u.get("id")

        def add(code, severity, message):
            by_code[code] += 1
            issues.append({
                "uid": uid, "file": u.get("file"), "where": _where(u), "kind": u.get("kind"),
                "severity": severity, "code": code, "message": message,
                "source": _clip(src), "translation": _clip((e or {}).get("translation") or ""),
            })

        if not isinstance(e, dict) or e.get("source_hash") != u.get("src_hash"):
            missing += 1
            continue
        if e.get("status") == "failed" or not (e.get("translation") or "").strip():
            failed += 1
            add("failed", "error", "上次翻译失败：" + str(e.get("error") or "无译文")[:180])
            continue
        if not active_entry(e, u):
            missing += 1
            continue
        translated += 1
        tr = e["translation"]

        ok, reason = validate_translation(src, tr)
        if not ok:
            add("control" if "占位符" in reason or "控制符" in reason or "⟦" in reason else "untranslated",
                "error", reason)

        # 残留假名（去掉受保护 token 后再判断）
        from .util import PROTECT_RE
        plain = PROTECT_RE.sub("", tr)
        if KANA_RE.search(plain):
            add("leftover_kana", "warning", "译文仍含假名：" + "".join(sorted(set(KANA_RE.findall(plain))))[:30])

        # 长度异常
        if len(src) >= 10:
            if len(tr) > len(src) * 4 + 40:
                add("length_long", "warning", f"译文异常偏长（原文 {len(src)} 字 → 译文 {len(tr)} 字）")
            elif len(tr) < len(src) * 0.18 and len(tr) < 6:
                add("length_short", "warning", f"译文疑似过短（原文 {len(src)} 字 → 译文 {len(tr)} 字）")

        # 术语一致性（只提示，不改写）
        if glossary_pairs:
            for jp, zh in glossary_pairs:
                if jp in src and zh not in tr and jp not in tr:
                    add("term_check", "info", f"术语「{jp}」建议译为「{zh}」")
                    break

    summary = {
        "time": now_str(),
        "total": total,
        "translated": translated,
        "missing": missing,
        "failed": failed,
        "errors": sum(1 for i in issues if i["severity"] == "error"),
        "warnings": sum(1 for i in issues if i["severity"] == "warning"),
        "infos": sum(1 for i in issues if i["severity"] == "info"),
        "by_code": dict(by_code),
    }
    return {"summary": summary, "issues": issues}


def format_qa_report(report: dict, max_lines: int = 600) -> str:
    s = report["summary"]
    lines = [
        "JGame Localizer 质量报告",
        f"时间: {s['time']}",
        f"待译条目: {s['total']}  已有译文: {s['translated']}  未翻译: {s['missing']}  失败: {s['failed']}",
        f"问题: 错误 {s['errors']}  警告 {s['warnings']}  提示 {s['infos']}",
        "分类: " + (", ".join(f"{k}={v}" for k, v in sorted(s["by_code"].items())) or "无"),
        "",
    ]
    shown = 0
    for i in report["issues"]:
        if i["severity"] == "info":
            continue
        lines.append(f"[{i['severity']}][{i['code']}] {i['where']} | {i['message']}")
        lines.append(f"   原文: {i['source']}")
        lines.append(f"   译文: {i['translation']}")
        shown += 1
        if shown >= max_lines:
            lines.append(f"…（其余 {len(report['issues']) - shown} 条略）")
            break
    return "\n".join(lines) + "\n"
