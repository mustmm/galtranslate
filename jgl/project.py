"""项目目录与数据存取：项目创建、设置、译文库、术语表、QA 报告。"""
from __future__ import annotations

import os
import re
import shutil
import threading
import time

from .engine import detect_engine
from .extract_mv import MVExtractor
from .extract_xp import XPExtractor
from .glossary import default_glossary, load_glossary, normalize_glossary, save_glossary as _save_glossary
from .qa import format_qa_report, run_qa
from .translator import DEFAULT_SETTINGS, active_entry, translate_units, validate_translation
from .util import atomic_write_json, atomic_write_text, has_jp, now_str, read_json, safe_filename, slug_for_game

PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PROJECTS_ROOT = os.path.join(PACKAGE_DIR, "projects")


class ProjectError(Exception):
    pass


def get_extractor(info):
    if info.engine in ("rpgmv", "rpgmz"):
        return MVExtractor(info.game_dir, info.engine)
    if info.engine == "rpgxp":
        return XPExtractor(info.game_dir, info.engine)
    return None


def _title_from_game_dir(game_dir: str) -> str:
    return os.path.basename(os.path.abspath(game_dir.rstrip("\\/")))


class Project:
    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        self.meta = read_json(os.path.join(self.root, "project.json")) or {}
        self._units = None
        self._store = None
        self._glossary = None
        self._settings = None

    # ---------------------------------------------------------------- paths

    @property
    def settings_path(self): return os.path.join(self.root, "settings.json")
    @property
    def glossary_path(self): return os.path.join(self.root, "glossary.json")
    @property
    def units_path(self): return os.path.join(self.root, "units.json")
    @property
    def store_path(self): return os.path.join(self.root, "translations.json")
    @property
    def qa_json_path(self): return os.path.join(self.root, "qa_report.json")
    @property
    def qa_txt_path(self): return os.path.join(self.root, "qa_report.txt")
    @property
    def exports_dir(self): return os.path.join(self.root, "exports")

    @property
    def slug(self) -> str: return self.meta.get("slug") or os.path.basename(self.root)
    @property
    def title(self) -> str: return self.meta.get("title") or self.slug
    @property
    def game_dir(self) -> str: return self.meta.get("game_dir") or ""
    @property
    def engine(self) -> str: return self.meta.get("engine") or "unknown"
    @property
    def engine_label(self) -> str: return self.meta.get("engine_label") or self.engine

    # ---------------------------------------------------------------- create / list

    @classmethod
    def list_projects(cls, projects_root: str = DEFAULT_PROJECTS_ROOT) -> list[dict]:
        out = []
        if not os.path.isdir(projects_root):
            return out
        for name in sorted(os.listdir(projects_root)):
            p = os.path.join(projects_root, name, "project.json")
            if os.path.isfile(p):
                meta = read_json(p) or {}
                meta["root"] = os.path.join(projects_root, name)
                out.append(meta)
        out.sort(key=lambda m: m.get("updated") or "", reverse=True)
        return out

    @classmethod
    def create(cls, game_dir: str, projects_root: str = DEFAULT_PROJECTS_ROOT,
               on_event=None) -> "Project":
        def emit(t, **kw):
            if on_event:
                try:
                    on_event({"type": t, **kw})
                except Exception:
                    pass
        game_dir = os.path.abspath(game_dir)
        emit("step", message="识别引擎…")
        info = detect_engine(game_dir)
        if not info.supported:
            raise ProjectError(f"暂不支持该游戏：{info.label}（{info.detail}）")
        emit("step", message=f"识别到 {info.label}，提取文本…")
        extractor = get_extractor(info)
        if extractor is None:
            raise ProjectError(f"引擎 {info.label} 的提取器尚未接入")
        units = extractor.extract()
        title = info.title or _title_from_game_dir(game_dir)
        slug = slug_for_game(game_dir, title)
        root = os.path.join(projects_root, slug)
        os.makedirs(os.path.join(root, "_work"), exist_ok=True)
        meta = {
            "slug": slug,
            "game_dir": game_dir,
            "engine": info.engine,
            "engine_label": info.label,
            "title": title,
            "detail": info.detail,
            "exe": info.exe,
            "created": now_str(),
            "updated": now_str(),
            "unit_count": len(units),
            "char_count": sum(len(u.get("source") or "") for u in units),
        }
        atomic_write_json(os.path.join(root, "project.json"), meta, indent=2)
        atomic_write_json(os.path.join(root, "units.json"), {"units": units}, indent=0)
        atomic_write_json(os.path.join(root, "translations.json"), {}, indent=0)
        atomic_write_json(os.path.join(root, "glossary.json"), default_glossary(), indent=2)
        settings = dict(DEFAULT_SETTINGS)
        atomic_write_json(os.path.join(root, "settings.json"), settings, indent=2)
        emit("step", message=f"提取完成：{len(units)} 条文本")
        return cls(root)

    # ---------------------------------------------------------------- lazy data

    @property
    def extractor(self):
        if self.engine in ("rpgmv", "rpgmz"):
            return MVExtractor(self.game_dir, self.engine)
        if self.engine == "rpgxp":
            return XPExtractor(self.game_dir, self.engine)
        return None

    @property
    def units(self) -> list[dict]:
        if self._units is None:
            d = read_json(self.units_path, {"units": []}) or {}
            self._units = d.get("units") if isinstance(d, dict) else d
            if not isinstance(self._units, list):
                self._units = []
        return self._units

    def save_units(self):
        atomic_write_json(self.units_path, {"units": self._units or []}, indent=0)

    @property
    def store(self) -> dict:
        if self._store is None:
            self._store = read_json(self.store_path, {}) or {}
        return self._store

    def save_store(self):
        atomic_write_json(self.store_path, self._store or {}, indent=0)

    @property
    def glossary(self) -> dict:
        if self._glossary is None:
            self._glossary = normalize_glossary(load_glossary(self.glossary_path))
        return self._glossary

    def save_glossary(self, glossary: dict | None = None):
        if glossary is not None:
            self._glossary = normalize_glossary(glossary)
        _save_glossary(self.glossary_path, self.glossary)

    @property
    def settings(self) -> dict:
        if self._settings is None:
            s = dict(DEFAULT_SETTINGS)
            s.update(read_json(self.settings_path, {}) or {})
            self._settings = s
        return self._settings

    def save_settings(self, settings: dict | None = None):
        if settings is not None:
            self._settings = {**DEFAULT_SETTINGS, **settings}
        atomic_write_json(self.settings_path, self._settings, indent=2)

    # ---------------------------------------------------------------- stats

    def stats(self) -> dict:
        units = self.units
        store = self.store
        total = translated = failed = 0
        chars = done_chars = 0
        for u in units:
            if not has_jp(u.get("source")):
                continue
            total += 1
            chars += len(u["source"])
            e = store.get(u["id"])
            if active_entry(e, u):
                translated += 1
                done_chars += len(u["source"])
            elif isinstance(e, dict) and e.get("status") == "failed":
                failed += 1
        pending = [u for u in units if u.get("phase") == "name" and has_jp(u.get("source"))]
        return {
            "total": total, "translated": translated, "failed": failed,
            "missing": total - translated - failed, "chars": chars,
            "translated_chars": done_chars,
            "name_total": len(pending),
        }

    def touch(self):
        self.meta["updated"] = now_str()
        atomic_write_json(os.path.join(self.root, "project.json"), self.meta, indent=2)

    # ---------------------------------------------------------------- translate

    def translate(self, phases=("name", "text"), on_event=None, stop_event: threading.Event | None = None,
                  only_failed: bool = False, limit: int | None = None) -> dict:
        units = self.units
        store = self.store
        glossary = self.glossary
        settings = self.settings
        if only_failed:
            # 只重置 failed，其余由 translate_units 的 active 判断跳过
            for k in [k for k, v in store.items() if isinstance(v, dict) and v.get("status") == "failed"]:
                del store[k]
        saved = {"n": 0}

        def on_saved(st):
            self.save_store()
            saved["n"] += 1

        def wrapped(ev):
            if ev.get("type") == "glossary":
                self.save_glossary()
            if on_event:
                try:
                    on_event(ev)
                except Exception:
                    pass

        try:
            summary = translate_units(
                units, store, glossary, settings, self.title, self.engine_label,
                phases=phases, stop_event=stop_event, on_event=wrapped, on_batch_saved=on_saved, limit=limit,
            )
        finally:
            self.save_store()
            self.save_glossary()
            self.touch()
        return summary

    # ---------------------------------------------------------------- manual edit

    def set_translation(self, uid: str, text: str, status: str = "manual"):
        u = next((x for x in self.units if x["id"] == uid), None)
        if u is None:
            raise KeyError(uid)
        if text is None or not text.strip():
            self.store.pop(uid, None)
        else:
            self.store[uid] = {
                "source_hash": u["src_hash"], "translation": text, "status": status, "updated": now_str(),
            }
        self.save_store()

    def reset_failed(self) -> int:
        n = 0
        for k in list(self.store.keys()):
            if isinstance(self.store[k], dict) and self.store[k].get("status") == "failed":
                del self.store[k]
                n += 1
        if n:
            self.save_store()
        return n

    def repair_invalid(self) -> dict:
        """把控制符校验不通过的机翻/复用旧译文清回待译，供修正后的去重逻辑重译。"""
        n = 0
        kinds: dict = {}
        for u in self.units:
            e = self.store.get(u["id"])
            if not isinstance(e, dict) or not e.get("translation"):
                continue
            if e.get("status") not in ("machine", "reused"):
                continue
            ok, reason = validate_translation(u.get("source") or "", e["translation"])
            if not ok:
                key = reason.split("（")[0]
                kinds[key] = kinds.get(key, 0) + 1
                del self.store[u["id"]]
                n += 1
        if n:
            self.save_store()
        return {"reset": n, "reasons": kinds}

    SPEAKER_TAG_RE = re.compile(r"<[^<>\n]*[\u3040-\u30ff\u3400-\u9fff][^<>\n]*>")

    def repair_speaker_tags(self) -> int:
        """重置含日文尖括号说话人名字（如 <街道の旅人A>）的旧译文，供新保护规则重译。"""
        n = 0
        for u in self.units:
            if u.get("kind") != "dialogue":
                continue
            if not self.SPEAKER_TAG_RE.search(u.get("source") or ""):
                continue
            e = self.store.get(u["id"])
            if isinstance(e, dict) and e.get("status") in ("machine", "reused"):
                del self.store[u["id"]]
                n += 1
        if n:
            self.save_store()
        return n

    # ---------------------------------------------------------------- qa

    def run_qa(self) -> dict:
        report = run_qa(self.units, self.store, self.glossary)
        atomic_write_json(self.qa_json_path, report, indent=1)
        atomic_write_text(self.qa_txt_path, format_qa_report(report))
        return report

    def export_units_for_review(self) -> str:
        """导出 CSV 以便外部软件校对/机翻。"""
        import csv
        path = os.path.join(self.export_dir_safe(), f"{safe_filename(self.title)}_review.csv")
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["id", "file", "kind", "source", "translation", "status"])
            for u in self.units:
                if not has_jp(u.get("source")):
                    continue
                e = self.store.get(u["id"]) or {}
                w.writerow([u["id"], u["file"], u.get("kind"), u["source"],
                            e.get("translation") or "", e.get("status") or ""])
        return path

    def export_dir_safe(self) -> str:
        os.makedirs(self.exports_dir, exist_ok=True)
        return self.exports_dir
