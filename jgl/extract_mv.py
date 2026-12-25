"""RPG Maker MV / MZ 文本提取与补丁文件生成。"""
from __future__ import annotations

import copy
import json
import os
import re

from .util import has_jp, sha1

# ---------------------------------------------------------------- extraction

DB_SPECS = {
    "Actors.json": [("name", "name", "actor_name"), ("nickname", "name", "actor_nickname"), ("profile", "text", "actor_profile")],
    "Classes.json": [("name", "name", "class_name")],
    "Skills.json": [
        ("name", "name", "skill_name"),
        ("description", "text", "skill_desc"),
        ("message1", "text", "skill_message1"),
        ("message2", "text", "skill_message2"),
    ],
    "Items.json": [("name", "name", "item_name"), ("description", "text", "item_desc")],
    "Weapons.json": [("name", "name", "weapon_name"), ("description", "text", "weapon_desc")],
    "Armors.json": [("name", "name", "armor_name"), ("description", "text", "armor_desc")],
    "Enemies.json": [("name", "name", "enemy_name")],
    "States.json": [
        ("name", "name", "state_name"),
        ("message1", "text", "state_message1"),
        ("message2", "text", "state_message2"),
        ("message3", "text", "state_message3"),
        ("message4", "text", "state_message4"),
    ],
}

SYSTEM_NAME_LISTS = [("basic", "system_basic"), ("commands", "system_command"), ("params", "system_param")]

_CODE_SNIFF = re.compile(r"\b(var|let|const|function)\s|=>|\)\s*\{|<script|</")


def looks_like_code(value: str) -> bool:
    s = (value or "").strip()
    if not s:
        return True
    if s[0] in "\"'[{":
        return True
    if s.startswith("//") or s.startswith("/*"):
        return True
    if _CODE_SNIFF.search(s[:2000]):
        return True
    if re.search(r"\.(js|css|png|ogg|m4a|wav|jpg|webp)\b", s) and len(s) < 200:
        # 资源名/路径类参数
        if "/" in s or "\\" in s or s.lower().endswith((".js", ".css", ".png", ".ogg")):
            return True
    return False


class MVExtractor:
    """MV/MZ 共用提取器。engine in {'rpgmv','rpgmz'}。"""

    def __init__(self, game_dir: str, engine: str):
        self.game_dir = os.path.abspath(game_dir)
        self.engine = engine
        if engine == "rpgmv":
            self.data_rel = "www/data"
            self.js_rel = "www/js"
        else:
            self.data_rel = "data"
            self.js_rel = "js"
        self.data_dir = os.path.join(self.game_dir, *self.data_rel.split("/"))
        self.js_dir = os.path.join(self.game_dir, *self.js_rel.split("/"))

    # ------------------------------------------------------------ units

    def extract(self) -> list[dict]:
        units: list[dict] = []
        seen_ids: set[str] = set()

        def add(file_rel, path, value, kind, phase, group, meta=None):
            if not isinstance(value, str) or not has_jp(value):
                return
            uid = uid_for(file_rel, path)
            if uid in seen_ids:
                return
            seen_ids.add(uid)
            units.append({
                "id": uid,
                "file": file_rel,
                "path": path,
                "source": value,
                "src_hash": sha1(value),
                "kind": kind,
                "phase": phase,
                "group": group,
                "meta": meta or {},
            })

        data_dir = self.data_dir

        # --- actors / classes / skills / items / weapons / armors / enemies / states
        for fn, specs in DB_SPECS.items():
            p = os.path.join(data_dir, fn)
            if not os.path.isfile(p):
                continue
            arr = self._load_json(p)
            if not isinstance(arr, list):
                continue
            file_rel = f"{self.data_rel}/{fn}"
            for idx, obj in enumerate(arr):
                if not isinstance(obj, dict):
                    continue
                for field, phase, kind in specs:
                    v = obj.get(field)
                    if not has_jp(v):
                        continue
                    meta = {"db_id": idx, "field": field}
                    if fn == "Actors.json" and field == "name":
                        meta["is_character_name"] = True
                    add(file_rel, [idx, field], v, kind, phase, f"db:{fn}:{phase}:{field}", meta)

        # --- System.json
        sp = os.path.join(data_dir, "System.json")
        if os.path.isfile(sp):
            sysj = self._load_json(sp)
            file_rel = f"{self.data_rel}/System.json"
            if isinstance(sysj.get("gameTitle"), str):
                add(file_rel, ["gameTitle"], sysj.get("gameTitle"), "system_title", "name", "system:title")
            terms = sysj.get("terms") or {}
            for key, kind in SYSTEM_NAME_LISTS:
                for i, v in enumerate(terms.get(key) or []):
                    add(file_rel, ["terms", key, i], v, kind, "name", f"system:{key}")
            for mk, mv in (terms.get("messages") or {}).items():
                add(file_rel, ["terms", "messages", mk], mv, "system_message", "text", "system:messages",
                    {"system_key": mk})

        # --- MapInfos
        mp = os.path.join(data_dir, "MapInfos.json")
        if os.path.isfile(mp):
            arr = self._load_json(mp)
            file_rel = f"{self.data_rel}/MapInfos.json"
            for idx, obj in enumerate(arr if isinstance(arr, list) else []):
                if isinstance(obj, dict):
                    add(file_rel, [idx, "name"], obj.get("name"), "map_name", "name", "mapinfos", {"map_id": idx})

        # --- Maps
        for fn in sorted(os.listdir(data_dir)):
            if not re.fullmatch(r"Map\d+\.json", fn):
                continue
            p = os.path.join(data_dir, fn)
            try:
                obj = self._load_json(p)
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            file_rel = f"{self.data_rel}/{fn}"
            add(file_rel, ["displayName"], obj.get("displayName"), "map_display_name", "name", f"map:{fn}")
            events = obj.get("events") or []
            for ev_i, ev in enumerate(events):
                if not isinstance(ev, dict):
                    continue
                for pg_i, page in enumerate(ev.get("pages") or []):
                    if not isinstance(page, dict):
                        continue
                    meta = {
                        "map": fn,
                        "event_id": ev_i,
                        "event_name": ev.get("name") or "",
                        "page": pg_i,
                    }
                    group = f"{fn}:ev{ev_i}:p{pg_i}"
                    self._walk_commands(units, add, file_rel, page.get("list") or [],
                                        ["events", ev_i, "pages", pg_i, "list"], group, meta)

        # --- Troops (battle event messages)
        tp = os.path.join(data_dir, "Troops.json")
        if os.path.isfile(tp):
            arr = self._load_json(tp)
            file_rel = f"{self.data_rel}/Troops.json"
            for tr_i, tr in enumerate(arr if isinstance(arr, list) else []):
                if not isinstance(tr, dict):
                    continue
                for pg_i, page in enumerate(tr.get("pages") or []):
                    if not isinstance(page, dict):
                        continue
                    meta = {"troop_id": tr_i, "troop_name": tr.get("name") or "", "page": pg_i}
                    group = f"Troops.json:tr{tr_i}:p{pg_i}"
                    self._walk_commands(units, add, file_rel, page.get("list") or [],
                                        [tr_i, "pages", pg_i, "list"], group, meta)

        # --- CommonEvents
        cp = os.path.join(data_dir, "CommonEvents.json")
        if os.path.isfile(cp):
            arr = self._load_json(cp)
            file_rel = f"{self.data_rel}/CommonEvents.json"
            for ce_i, ce in enumerate(arr if isinstance(arr, list) else []):
                if not isinstance(ce, dict):
                    continue
                add(file_rel, [ce_i, "name"], ce.get("name"), "common_event_name", "name",
                    f"common_events:names", {"common_event_id": ce_i})
                meta = {"common_event_id": ce_i, "common_event_name": ce.get("name") or ""}
                self._walk_commands(units, add, file_rel, ce.get("list") or [],
                                    [ce_i, "list"], f"CommonEvents.json:ce{ce_i}", meta)

        # --- plugins.js parameters
        pj = os.path.join(self.js_dir, "plugins.js")
        if os.path.isfile(pj):
            units.extend(self._extract_plugin_params(pj))

        return units

    def _load_json(self, path: str):
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)

    def _walk_commands(self, units, add, file_rel, commands, cmd_base, group, meta):
        if not isinstance(commands, list):
            return
        for i, cmd in enumerate(commands):
            if not isinstance(cmd, dict):
                continue
            code = cmd.get("code")
            p = cmd.get("parameters") or []
            pre = list(cmd_base) + [i, "parameters"]
            m = dict(meta)
            m["command_index"] = i
            if code == 101 and len(p) > 4 and isinstance(p[4], str):
                # MZ 的说话人名字段（MV 插件也可能用到第 5 个参数）
                add(file_rel, pre + [4], p[4], "speaker_name", "name", group + ":speaker", {**m, "is_character_name": True})
            elif code in (401, 405):
                kind = "dialogue" if code == 401 else "scroll_text"
                add(file_rel, pre + [0], p[0] if p else None, kind, "text", group, m)
            elif code == 102:
                choices = p[0] if p and isinstance(p[0], list) else []
                for j, c in enumerate(choices):
                    add(file_rel, pre + [0, j], c, "choice", "text", group + ":choice", {**m, "choice_index": j})
            elif code in (320, 324):
                add(file_rel, pre + [0], p[0] if p else None,
                    "name_change" if code == 320 else "nickname_change", "name", group + ":setname", m)
            elif code == 325:
                for j in (0, 1):
                    add(file_rel, pre + [j], p[j] if len(p) > j else None, "profile_change", "text",
                        group + ":setprofile", m)

    def _extract_plugin_params(self, plugins_js: str) -> list[dict]:
        with open(plugins_js, "r", encoding="utf-8-sig") as f:
            raw = f.read()
        start, end = _plugins_array_span(raw)
        if start < 0:
            return []
        arr = json.loads(raw[start:end + 1])
        file_rel = f"{self.js_rel}/plugins.js"
        units = []
        for idx, plugin in enumerate(arr):
            if not isinstance(plugin, dict):
                continue
            name = plugin.get("name") or f"plugin{idx}"
            params = plugin.get("parameters") or {}
            if not isinstance(params, dict):
                continue
            for key, value in params.items():
                if not isinstance(value, str) or not has_jp(value):
                    continue
                if looks_like_code(value):
                    continue
                path = ["$plugins", idx, "parameters", key]
                uid = uid_for(file_rel, path)
                units.append({
                    "id": uid,
                    "file": file_rel,
                    "path": path,
                    "source": value,
                    "src_hash": sha1(value),
                    "kind": "plugin_param",
                    "phase": "text",
                    "group": f"plugin:{name}",
                    "meta": {"plugin": name, "param": key},
                })
        return units

    # ------------------------------------------------------------ build patch files

    def build_patched_files(self, units: list[dict], accepted: dict[str, str], progress=None) -> tuple[dict, dict]:
        """把译文写回副本。accepted: uid -> 最终译文。返回 (files{rel:bytes}, stats)。"""
        by_file: dict[str, list[dict]] = {}
        for u in units:
            by_file.setdefault(u["file"], []).append(u)

        out: dict[str, bytes] = {}
        stats = {"files": 0, "applied": 0, "stale": 0, "missing_source": 0, "skipped_files": 0, "plugins_applied": 0}
        total = len(by_file)
        for fi, (file_rel, file_units) in enumerate(by_file.items()):
            if progress:
                progress(fi, total, file_rel)
            target = os.path.join(self.game_dir, *file_rel.split("/"))
            if not os.path.isfile(target):
                stats["skipped_files"] += 1
                continue
            if file_rel.endswith("plugins.js"):
                self._build_plugins_js(target, file_units, accepted, out, file_rel, stats)
                continue
            try:
                obj = self._load_json(target)
            except Exception:
                stats["skipped_files"] += 1
                continue
            original = copy.deepcopy(obj)
            changed = 0
            for u in file_units:
                tr = accepted.get(u["id"])
                if tr is None:
                    continue
                cur = get_path(obj, u["path"])
                if cur is None:
                    stats["missing_source"] += 1
                    continue
                if cur != u["source"]:
                    stats["stale"] += 1
                    continue
                if not isinstance(tr, str) or not tr.strip():
                    continue
                if tr == u["source"]:
                    continue
                set_path(obj, u["path"], tr)
                changed += 1
            # MV: locale -> zh-CN 让引擎自动切到中文系统字体 (SimHei)
            if file_rel.endswith("System.json") and isinstance(obj, dict):
                locale = obj.get("locale")
                if self.engine == "rpgmv" and isinstance(locale, str) and locale.lower().startswith("ja") and changed:
                    obj["locale"] = "zh-CN"
                elif isinstance(locale, str) and locale.lower().startswith("ja") and changed and str(obj.get("locale")) != "zh-CN":
                    # MZ 也写 zh-CN（部分插件据此判断中文）
                    obj["locale"] = "zh-CN"
            if changed:
                data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                out[file_rel] = data
                stats["files"] += 1
                stats["applied"] += changed
        return out, stats

    def _build_plugins_js(self, target: str, file_units: list[dict], accepted: dict[str, str], out: dict, file_rel: str, stats: dict):
        with open(target, "r", encoding="utf-8-sig") as f:
            raw = f.read()
        start, end = _plugins_array_span(raw)
        if start < 0:
            stats["skipped_files"] += 1
            return
        try:
            arr = json.loads(raw[start:end + 1])
        except Exception:
            stats["skipped_files"] += 1
            return
        changed = 0
        for u in file_units:
            tr = accepted.get(u["id"])
            if tr is None or tr == u["source"] or not str(tr).strip():
                continue
            path = u["path"]
            _, idx, _, key = path[0], path[1], path[2], path[3]
            if idx >= len(arr) or not isinstance(arr[idx], dict):
                continue
            params = arr[idx].get("parameters") or {}
            cur = params.get(key)
            if cur != u["source"]:
                stats["stale"] += 1
                continue
            params[key] = tr
            changed += 1
        if changed:
            body = ",\n".join(json.dumps(p, ensure_ascii=False, separators=(",", ":")) for p in arr)
            new_raw = raw[:start] + "[\n" + body + "\n]" + raw[end + 1:]
            out[file_rel] = new_raw.encode("utf-8")
            stats["files"] += 1
            stats["applied"] += changed
            stats["plugins_applied"] += changed


# ---------------------------------------------------------------- helpers

def _plugins_array_span(raw: str):
    m = re.search(r"var\s+\$plugins\s*=", raw)
    if not m:
        return -1, -1
    start = raw.find("[", m.end())
    if start < 0:
        return -1, -1
    # 从末尾找最后一个 ]（$plugins 是文件最后一个表达式）
    end = raw.rfind("]")
    if end <= start:
        return -1, -1
    return start, end


def uid_for(file_rel: str, path) -> str:
    return file_rel + "#" + "/".join(str(p).replace("/", "\\/") for p in path)


def get_path(obj, path):
    cur = obj
    for p in path:
        try:
            cur = cur[p]
        except (KeyError, IndexError, TypeError):
            return None
    return cur


def set_path(obj, path, value):
    cur = obj
    for p in path[:-1]:
        cur = cur[p]
    cur[path[-1]] = value
