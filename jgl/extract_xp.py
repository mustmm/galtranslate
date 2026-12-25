"""RPG Maker XP（RGSSAD v1/v2 + Ruby Marshal）文本提取与补丁生成。

主要覆盖：
  * 地图事件 / 公共事件中的 101、401（对话、系统提示）与 102（选项）
  * 数据库：Actors/Classes/Skills/Items/Weapons/Armors/Enemies/States 的 @name、@description
  * System：@words（战斗/菜单术语）与 @elements（属性名）

不在范围内（保持原文，README 中说明）：脚本（Scripts.rxdata）里硬编码的字符串、
变量/开关名、公共事件名、敌人组合名等编辑器用文本。
"""
from __future__ import annotations

import os
import re
import zlib

from . import rgssad
from .util import has_jp, sha1

try:
    import rubymarshal.reader as _rm_reader
    from rubymarshal.classes import RubyObject
    from .rubyfix import writes as _rm_writes
except Exception:  # pragma: no cover
    _rm_reader = _rm_writes = None
    RubyObject = ()  # type: ignore

DB_SPECS_XP = {
    "Actors.rxdata": [("@name", "name", "actor_name")],
    "Classes.rxdata": [("@name", "name", "class_name")],
    "Skills.rxdata": [("@name", "name", "skill_name"), ("@description", "text", "skill_desc")],
    "Items.rxdata": [("@name", "name", "item_name"), ("@description", "text", "item_desc")],
    "Weapons.rxdata": [("@name", "name", "weapon_name"), ("@description", "text", "weapon_desc")],
    "Armors.rxdata": [("@name", "name", "armor_name"), ("@description", "text", "armor_desc")],
    "Enemies.rxdata": [("@name", "name", "enemy_name")],
    "States.rxdata": [("@name", "name", "state_name")],
}

SYSTEM_WORDS_KIND = "system_word"
SYSTEM_ELEMENTS_KIND = "system_element"
MAP_RE = re.compile(r"^Data/Map\d+\.rxdata$", re.I)


def _norm_name(name: str) -> str:
    return name.replace("\\", "/")


def _to_text(v) -> str:
    if isinstance(v, bytes):
        try:
            return v.decode("utf-8")
        except UnicodeDecodeError:
            return v.decode("utf-8", "replace")
    return v if isinstance(v, str) else ""


def _is_rubyobj(x) -> bool:
    return RubyObject and isinstance(x, RubyObject)


def step_get(cur, key):
    """统一的路径寻址：RubyObject 的 key 直接存于 .attributes；list 用下标；dict 用键。"""
    if _is_rubyobj(cur):
        return cur.attributes[key]
    return cur[key]


def step_set(cur, key, value):
    if _is_rubyobj(cur):
        cur.attributes[key] = value
    else:
        cur[key] = value


def get_path(obj, path):
    cur = obj
    for p in path:
        cur = step_get(cur, p)
    return cur


def set_path(obj, path, value):
    cur = obj
    for p in path[:-1]:
        cur = step_get(cur, p)
    step_set(cur, path[-1], value)


def uid_for(internal: str, path) -> str:
    return internal + "#" + "/".join(str(p).replace("/", "\\/") for p in path)


class XPExtractor:
    """RPG Maker XP (RGSS) 提取与回写。"""

    def __init__(self, game_dir: str, engine: str = "rpgxp"):
        self.game_dir = os.path.abspath(game_dir)
        self.engine = engine
        self.archive_rel, self.archive_path, self.version = self._find_archive(self.game_dir)
        if self.archive_path is None:
            raise FileNotFoundError("找不到 Game.rgssad / Game.rgss2a / Game.rgss3a")

    @staticmethod
    def _find_archive(game_dir: str):
        for name, ver in (("Game.rgssad", 1), ("Game.rgss2a", 2), ("Game.rgss3a", 3)):
            p = os.path.join(game_dir, name)
            if os.path.isfile(p):
                return name, p, ver
        return "", None, 0

    # ------------------------------------------------------------ extraction

    def _read_entries(self):
        return rgssad.read_archive(self.archive_path)

    def extract(self) -> list[dict]:
        entries = self._read_entries()
        by_norm = {}
        for idx, (name, data) in enumerate(entries):
            by_norm[_norm_name(name)] = (name, data)
        units: list[dict] = []
        seen: set[str] = set()

        def add(internal: str, path, value, kind, phase, group, meta=None):
            text = _to_text(value)
            if not has_jp(text):
                return
            uid = uid_for(internal, path)
            if uid in seen:
                return
            seen.add(uid)
            units.append({
                "id": uid,
                "file": self.archive_rel,
                "path": [internal] + list(path),
                "source": text,
                "src_hash": sha1(text),
                "kind": kind,
                "phase": phase,
                "group": group,
                "meta": meta or {},
            })

        def walk_list_file(internal, obj, base_path, group, meta):
            """遍历事件命令列表（地图/公共事件/战斗部队通用）。"""
            if _is_rubyobj(obj):
                cmds = obj.attributes.get("@list") or []
            else:
                cmds = obj or []
            for i, cmd in enumerate(cmds):
                if not _is_rubyobj(cmd):
                    continue
                code = cmd.attributes.get("@code")
                params = cmd.attributes.get("@parameters")
                if not isinstance(params, list):
                    continue
                pbase = base_path + ["@list", i, "@parameters"] if not base_path or base_path[-1] != "@list" else base_path + [i, "@parameters"]
                # 地图/公共事件事件的 base_path 已指向 list 本身
                if base_path and base_path[-1] == "@list":
                    pbase = base_path + [i, "@parameters"]
                m = dict(meta)
                m["command_index"] = i
                if code in (101, 401) and params and isinstance(params[0], (bytes, str)):
                    add(internal, pbase + [0], params[0],
                        "dialogue" if code == 401 else "message_101", "text", group, m)
                elif code == 102 and params and isinstance(params[0], list):
                    for j, c in enumerate(params[0]):
                        add(internal, pbase + [0, j], c, "choice", "text", group + ":choice",
                            {**m, "choice_index": j})

        # ---- maps
        for internal in sorted(by_norm):
            if not MAP_RE.match(internal):
                continue
            try:
                obj = _rm_reader.loads(by_norm[internal][1])
            except Exception:
                continue
            if not _is_rubyobj(obj):
                continue
            events = obj.attributes.get("@events")
            if not isinstance(events, dict):
                continue
            for ev_id, ev in events.items():
                if not _is_rubyobj(ev):
                    continue
                ev_name = _to_text(ev.attributes.get("@name") or b"")
                pages = ev.attributes.get("@pages") or []
                for pi, pg in enumerate(pages):
                    if not _is_rubyobj(pg):
                        continue
                    base = ["@events", ev_id, "@pages", pi, "@list"]
                    meta = {"map_file": internal, "event_id": ev_id, "event_name": ev_name, "page": pi}
                    group = f"{internal}:ev{ev_id}:p{pi}"
                    walk_list_file(internal, pg.attributes.get("@list") or [], base, group, meta)

        # ---- database
        for fn, specs in DB_SPECS_XP.items():
            internal = "Data/" + fn
            if internal not in by_norm:
                continue
            try:
                arr = _rm_reader.loads(by_norm[internal][1])
            except Exception:
                continue
            if not isinstance(arr, list):
                continue
            for idx, obj in enumerate(arr):
                if not _is_rubyobj(obj):
                    continue
                for field, phase, kind in specs:
                    v = obj.attributes.get(field)
                    if not isinstance(v, bytes):
                        continue
                    meta = {"db_id": idx, "field": field.lstrip("@")}
                    if fn == "Actors.rxdata" and field == "@name":
                        meta["is_character_name"] = True
                    group = f"{fn}:{phase}:{field}"
                    add(internal, [idx, field], v, kind, phase, group, meta)

        # ---- common events（有对话命令的补译）
        internal = "Data/CommonEvents.rxdata"
        if internal in by_norm:
            try:
                arr = _rm_reader.loads(by_norm[internal][1])
            except Exception:
                arr = None
            if isinstance(arr, list):
                for idx, ce in enumerate(arr):
                    if not _is_rubyobj(ce):
                        continue
                    ce_name = _to_text(ce.attributes.get("@name") or b"")
                    walk_list_file(internal, ce.attributes.get("@list") or [],
                                   [idx, "@list"], f"{internal}:ce{idx}", {"common_event_id": idx, "common_event_name": ce_name})

        # ---- troops（有对话命令的补译）
        internal = "Data/Troops.rxdata"
        if internal in by_norm:
            try:
                arr = _rm_reader.loads(by_norm[internal][1])
            except Exception:
                arr = None
            if isinstance(arr, list):
                for idx, tr in enumerate(arr):
                    if not _is_rubyobj(tr):
                        continue
                    for pi, pg in enumerate(tr.attributes.get("@pages") or []):
                        if not _is_rubyobj(pg):
                            continue
                        walk_list_file(internal, pg.attributes.get("@list") or [],
                                       [idx, "@pages", pi, "@list"],
                                       f"{internal}:troop{idx}:p{pi}", {"troop_id": idx, "page": pi})

        # ---- System：@words、@elements
        internal = "Data/System.rxdata"
        if internal in by_norm:
            try:
                sy = _rm_reader.loads(by_norm[internal][1])
            except Exception:
                sy = None
            if _is_rubyobj(sy):
                words = sy.attributes.get("@words")
                if _is_rubyobj(words):
                    for key in list(words.attributes.keys()):
                        v = words.attributes.get(key)
                        if isinstance(v, bytes):
                            add(internal, ["@words", key], v, SYSTEM_WORDS_KIND, "text", "system:words",
                                {"system_key": key})
                els = sy.attributes.get("@elements")
                if isinstance(els, list):
                    for i, v in enumerate(els):
                        if isinstance(v, bytes):
                            add(internal, ["@elements", i], v, SYSTEM_ELEMENTS_KIND, "name", "system:elements",
                                {"index": i})

        return units

    # ------------------------------------------------------------ build patch

    def build_patched_files(self, units: list[dict], accepted: dict[str, str], progress=None) -> tuple[dict, dict]:
        """把译文写回 Game.rgssad（只重写发生变化的内部数据文件），返回 {archive_name: bytes} + 统计。"""
        entries = self._read_entries()
        idx_norm = {_norm_name(name): i for i, (name, _data) in enumerate(entries)}
        by_internal: dict[str, list[dict]] = {}
        for u in units:
            p = u.get("path") or []
            if not p:
                continue
            by_internal.setdefault(p[0], []).append(u)

        stats = {"files": 0, "applied": 0, "stale": 0, "missing_source": 0, "skipped_files": 0}
        total = len(by_internal)
        for fi, (internal, u_list) in enumerate(by_internal.items()):
            if progress:
                progress(fi, total, internal)
            i = idx_norm.get(internal)
            if i is None:
                stats["skipped_files"] += 1
                continue
            wanted = [u for u in u_list if accepted.get(u["id"]) not in (None, u["source"]) and str(accepted.get(u["id"])).strip()]
            if not wanted:
                continue
            try:
                obj = _rm_reader.loads(entries[i][1])
            except Exception:
                stats["skipped_files"] += 1
                continue
            changed = 0
            for u in wanted:
                tr = accepted[u["id"]]
                try:
                    cur = get_path(obj, u["path"][1:])
                except Exception:
                    stats["missing_source"] += 1
                    continue
                cur_text = _to_text(cur)
                if cur_text != u["source"]:
                    stats["stale"] += 1
                    continue
                if not isinstance(tr, str) or not tr.strip() or tr == u["source"]:
                    continue
                try:
                    set_path(obj, u["path"][1:], tr.encode("utf-8"))
                except Exception:
                    stats["missing_source"] += 1
                    continue
                changed += 1
            if changed:
                try:
                    data = _rm_writes(obj)
                except Exception:
                    stats["skipped_files"] += 1
                    continue
                entries[i] = (entries[i][0], data)
                stats["files"] += 1
                stats["applied"] += changed

        if not stats["files"]:
            return {}, stats
        archive = rgssad.build_archive(entries, self.version)
        return {self.archive_rel: archive}, stats
