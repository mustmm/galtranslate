"""游戏引擎识别。"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field


@dataclass
class EngineInfo:
    engine: str = "unknown"          # rpgmv | rpgmz | rpgxp | rpgvxace | livemaker | unity | unknown
    label: str = "未识别"
    game_dir: str = ""
    title: str = ""
    data_dir: str = ""               # 数据目录（JSON 所在）
    js_dir: str = ""
    exe: str = ""
    supported: bool = False
    detail: str = ""
    meta: dict = field(default_factory=dict)


def _read_package_title(path: str) -> str:
    try:
        import json
        with open(path, "r", encoding="utf-8-sig") as f:
            d = json.load(f)
        return str(d.get("window", {}).get("title") or d.get("name") or "")
    except Exception:
        return ""


def detect_engine(game_dir: str) -> EngineInfo:
    game_dir = os.path.abspath(game_dir)
    info = EngineInfo(game_dir=game_dir, title=os.path.basename(game_dir.rstrip("\\/")))
    if not os.path.isdir(game_dir):
        info.detail = "目录不存在"
        return info

    # RPG Maker MV
    www = os.path.join(game_dir, "www")
    if os.path.isfile(os.path.join(www, "data", "System.json")) and (
        os.path.isfile(os.path.join(www, "js", "rpg_core.js"))
        or os.path.isfile(os.path.join(www, "js", "plugins.js"))
    ):
        info.engine = "rpgmv"
        info.label = "RPG Maker MV"
        info.supported = True
        info.data_dir = os.path.join(www, "data")
        info.js_dir = os.path.join(www, "js")
        info.title = _read_package_title(os.path.join(game_dir, "package.json")) or info.title
        info.exe = _find_exe(game_dir)
        info.detail = "静态数据补丁（data/*.json、plugins.js 参数）"
        return info

    # RPG Maker MZ
    js = os.path.join(game_dir, "js")
    if os.path.isfile(os.path.join(game_dir, "data", "System.json")) and (
        os.path.isfile(os.path.join(js, "rmmz_core.js")) or os.path.isfile(os.path.join(js, "rmmz_managers.js"))
    ):
        info.engine = "rpgmz"
        info.label = "RPG Maker MZ"
        info.supported = True
        info.data_dir = os.path.join(game_dir, "data")
        info.js_dir = js
        info.title = _read_package_title(os.path.join(game_dir, "package.json")) or info.title
        info.exe = _find_exe(game_dir)
        info.detail = "静态数据补丁（data/*.json、js/plugins.js 参数）"
        return info

    # RPG Maker XP/VX（RGSSAD v1/v2）
    rgssad = None
    for name in ("Game.rgss3a", "Game.rgss2a", "Game.rgssad"):
        p = os.path.join(game_dir, name)
        if os.path.isfile(p):
            rgssad = p
            break
    if rgssad:
        if os.path.basename(rgssad).lower() == "game.rgss3a":
            info.engine = "rpgvxace"
            info.label = "RPG Maker VX Ace (RGSS3A)"
            info.supported = False
            info.exe = _find_exe(game_dir)
            info.meta["rgssad"] = rgssad
            info.detail = "RGSS3A (v3) 归档尚未支持；当前 RGSS 管线仅支持 XP/VX 的 RGSSAD v1/v2"
            return info
        info.engine = "rpgxp"
        info.label = "RPG Maker XP/VX (RGSSAD)"
        info.supported = True
        info.exe = _find_exe(game_dir)
        info.meta["rgssad"] = rgssad
        info.detail = "RGSSAD v1/v2 归档解析 + Ruby Marshal 数据补丁（XP 实测，VX 未单独实测）"
        return info

    # LiveMaker（仅识别，尚未接入文本管线）
    live_dll = os.path.join(game_dir, "live.dll")
    exes = [f for f in os.listdir(game_dir) if f.lower().endswith(".exe")]
    liveish = os.path.isfile(live_dll) or any(f.lower().startswith("live") for f in exes) or _has_extension(game_dir, ".lsb")
    if liveish and exes:
        info.engine = "livemaker"
        info.label = "LiveMaker"
        info.supported = False
        info.exe = os.path.join(game_dir, _pick_livemaker_exe(exes, game_dir))
        info.detail = "已识别；LiveMaker 文本为 CP932 双字节编码，中文显示需要编码/字体层方案，提取/回写与补丁尚未接入"
        return info

    # Unity
    if os.path.isfile(os.path.join(game_dir, "GameAssembly.dll")) or _has_extension(game_dir, "_Data"):
        info.engine = "unity"
        info.label = "Unity (IL2CPP)"
        info.supported = False
        info.detail = "当前版本聚焦 RPG Maker 与 LiveMaker；Unity 文本不在本工具数据管线内"
        return info

    info.detail = "未找到 RPG Maker / LiveMaker 特征文件"
    return info


def _has_extension(directory: str, suffix: str) -> bool:
    suffix = suffix.lower()
    for name in os.listdir(directory):
        if name.lower().endswith(suffix):
            return True
    return False


def _pick_livemaker_exe(exes: list[str], game_dir: str) -> str:
    # 通常主程序体积最大；优先排除常见安装器/卸载器名字
    bad = re.compile(r"(unins|setup|install|vcredist|dxsetup|config|launcher)", re.I)
    cand = [f for f in exes if not bad.search(f)]
    if not cand:
        cand = exes

    def size(f: str) -> int:
        try:
            return os.path.getsize(os.path.join(game_dir, f))
        except OSError:
            return 0

    cand.sort(key=size, reverse=True)
    return cand[0]


def _find_exe(game_dir: str) -> str:
    exes = [f for f in os.listdir(game_dir) if f.lower().endswith(".exe")]
    if not exes:
        return ""
    exes.sort(key=lambda f: os.path.getsize(os.path.join(game_dir, f)), reverse=True)
    return os.path.join(game_dir, exes[0])
