"""生成独立汉化补丁（ZIP），以及在游戏目录应用/还原补丁（带备份）。"""
from __future__ import annotations

import json
import os
import shutil
import time
import zipfile

from .translator import active_entry
from .util import atomic_write_text, has_jp, now_str, read_json, safe_filename, sha256_bytes, sha256_file

PATCH_FORMAT = "jgl-patch-v1"
BACKUP_DIRNAME = "_jgl_backup"


class PatchError(Exception):
    pass


# --------------------------------------------------------------------------- build

def build_patch(project, out_path: str | None = None, on_event=None) -> str:
    def emit(t, **kw):
        if on_event:
            try:
                on_event({"type": t, **kw})
            except Exception:
                pass

    accepted = {}
    skipped_failed = 0
    for u in project.units:
        if not has_jp(u.get("source")):
            continue
        e = project.store.get(u.get("id"))
        if active_entry(e, u):
            accepted[u["id"]] = e["translation"]
        elif isinstance(e, dict) and e.get("status") == "failed":
            skipped_failed += 1
    if not accepted:
        raise PatchError("还没有可用的译文，请先完成翻译。")

    emit("step", message=f"正在生成补丁文件（{len(accepted)} 条译文）…")
    extractor = project.extractor
    if extractor is None:
        raise PatchError("当前引擎的补丁生成器尚未接入。")

    def prog(i, total, rel):
        emit("step", message=f"写入副本：{rel}（{i + 1}/{total}）")

    files, stats = extractor.build_patched_files(project.units, accepted, progress=prog)
    if not files:
        raise PatchError("没有生成任何补丁文件（可能译文与原文相同或源文件已变化）。")

    os.makedirs(project.exports_dir, exist_ok=True)
    if not out_path:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(project.exports_dir, f"{safe_filename(project.title)}_{project.engine}_zh_patch_{stamp}.zip")
    out_path = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    info = {
        "format": PATCH_FORMAT,
        "version": 1,
        "title": project.title,
        "engine": project.engine,
        "engine_label": project.engine_label,
        "game_dir_hint": project.game_dir,
        "created": now_str(),
        "translated_units": len(accepted),
        "skipped_failed": skipped_failed,
        "stats": stats,
        "files": {},
    }
    for rel, data in files.items():
        target = os.path.join(project.game_dir, *rel.split("/"))
        info["files"][rel] = {
            "original_sha256": sha256_file(target),
            "patched_sha256": sha256_bytes(data),
            "size": len(data),
        }

    readme = _README_TXT.format(
        title=project.title, engine=project.engine_label, created=info["created"],
        nfiles=len(files), nunits=len(accepted), skipped=skipped_failed,
    )

    tmp = out_path + ".tmp"
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for rel, data in files.items():
            zi = zipfile.ZipInfo("files/" + rel, date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            z.writestr(zi, data)
        z.writestr("patch_info.json", json.dumps(info, ensure_ascii=False, indent=2).encode("utf-8"))
        z.writestr("apply_patch.ps1", _APPLY_PS1.encode("utf-8-sig"))
        z.writestr("apply_patch.bat", _APPLY_BAT.encode("utf-8"))
        z.writestr("restore_patch.ps1", _RESTORE_PS1.encode("utf-8-sig"))
        z.writestr("restore_patch.bat", _RESTORE_BAT.encode("utf-8"))
        z.writestr("README.txt", readme.encode("utf-8-sig"))
    os.replace(tmp, out_path)

    project.meta["last_patch"] = out_path
    project.meta["last_patch_time"] = info["created"]
    project.touch()
    emit("done", path=out_path, files=len(files), stats=stats)
    return out_path


# --------------------------------------------------------------------------- apply (python)

def _safe_rel(rel: str) -> str:
    rel = rel.replace("\\", "/")
    parts = rel.split("/")
    if rel.startswith("/") or any(p in ("", ".", "..") for p in parts):
        raise PatchError(f"补丁包含非法路径: {rel}")
    if ":" in rel:
        raise PatchError(f"补丁包含非法路径: {rel}")
    return rel


def read_patch(zip_path: str) -> tuple[dict, dict[str, bytes]]:
    with zipfile.ZipFile(zip_path, "r") as z:
        names = z.namelist()
        if "patch_info.json" not in names:
            raise PatchError("不是有效的 JGame Localizer 补丁（缺少 patch_info.json）")
        info = json.loads(z.read("patch_info.json").decode("utf-8"))
        if info.get("format") != PATCH_FORMAT:
            raise PatchError("补丁格式版本不兼容")
        files = {}
        for n in names:
            if n.startswith("files/") and not n.endswith("/"):
                files[_safe_rel(n[len("files/"):])] = z.read(n)
    return info, files


def apply_patch_files(game_dir: str, info: dict, files: dict[str, bytes], force: bool = False,
                      on_event=None) -> dict:
    game_dir = os.path.abspath(game_dir)

    def emit(t, **kw):
        if on_event:
            try:
                on_event({"type": t, **kw})
            except Exception:
                pass
    if not os.path.isdir(game_dir):
        raise PatchError(f"游戏目录不存在: {game_dir}")
    meta_files = info.get("files") or {}
    for rel in files:
        if rel not in meta_files:
            raise PatchError(f"patch_info 缺少文件记录: {rel}")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    backup_root = os.path.join(game_dir, BACKUP_DIRNAME)
    backup = os.path.join(backup_root, stamp)
    n = 1
    while os.path.exists(backup):
        backup = os.path.join(backup_root, f"{stamp}_{n}")
        n += 1
    manifest = {"time": now_str(), "title": info.get("title") or "", "files": []}
    applied: list[str] = []
    skipped = 0
    try:
        for rel, data in files.items():
            target = os.path.join(game_dir, *rel.split("/"))
            if not os.path.isfile(target):
                raise PatchError(f"目标文件不存在: {rel}")
            cur_sha = sha256_file(target)
            orig_sha = (meta_files[rel].get("original_sha256") or "").lower()
            patched_sha = (meta_files[rel].get("patched_sha256") or "").lower()
            if cur_sha == patched_sha:
                emit("step", message=f"跳过（已是补丁内容）: {rel}")
                skipped += 1
                continue
            if cur_sha != orig_sha and not force:
                raise PatchError(f"文件版本不匹配（可能游戏已更新或打过其它补丁）: {rel}。确认后可勾选“强制覆盖”。")
            bk = os.path.join(backup, *rel.split("/"))
            os.makedirs(os.path.dirname(bk), exist_ok=True)
            shutil.copy2(target, bk)
            manifest["files"].append({"rel": rel, "original_sha256": cur_sha, "patched_sha256": patched_sha})
            st = os.stat(target)
            tmp = target + ".jgl_tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, target)
            try:
                os.utime(target, (st.st_atime, st.st_mtime))
            except OSError:
                pass
            applied.append(rel)
            emit("step", message=f"已应用: {rel}")
        if applied:
            os.makedirs(backup, exist_ok=True)
            atomic_write_text(os.path.join(backup, "manifest.json"),
                              json.dumps(manifest, ensure_ascii=False, indent=2))
    except Exception:
        for rel in applied:  # 回滚本次已写入的文件
            try:
                shutil.copy2(os.path.join(backup, *rel.split("/")), os.path.join(game_dir, *rel.split("/")))
            except Exception:
                pass
        raise
    return {"applied": len(applied), "skipped": skipped, "backup_dir": backup if applied else ""}


def apply_patch(project, zip_path: str | None = None, force: bool = False, on_event=None) -> dict:
    zip_path = zip_path or project.meta.get("last_patch")
    if not zip_path or not os.path.isfile(zip_path):
        raise PatchError("找不到补丁文件，请先生成补丁。")
    info, files = read_patch(zip_path)
    return apply_patch_files(project.game_dir, info, files, force=force, on_event=on_event)


def list_backups(game_dir: str) -> list[dict]:
    root = os.path.join(os.path.abspath(game_dir), BACKUP_DIRNAME)
    out = []
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root), reverse=True):
        mp = os.path.join(root, name, "manifest.json")
        if os.path.isfile(mp):
            try:
                m = read_json(mp, {}) or {}
            except Exception:
                m = {}
            out.append({"name": name, "path": os.path.join(root, name), "time": m.get("time") or "",
                        "files": len(m.get("files") or []), "title": m.get("title") or ""})
    return out


def restore_backup(game_dir: str, backup_name: str | None = None, on_event=None) -> dict:
    game_dir = os.path.abspath(game_dir)
    root = os.path.join(game_dir, BACKUP_DIRNAME)
    if backup_name:
        bdir = os.path.join(root, backup_name)
    else:
        backups = list_backups(game_dir)
        if not backups:
            raise PatchError("没有可用的备份。")
        bdir = backups[0]["path"]
    mp = os.path.join(bdir, "manifest.json")
    if not os.path.isfile(mp):
        raise PatchError("备份缺少 manifest.json")
    m = read_json(mp, {}) or {}
    n = 0
    for entry in m.get("files") or []:
        rel = _safe_rel(entry["rel"])
        src = os.path.join(bdir, *rel.split("/"))
        if not os.path.isfile(src):
            raise PatchError(f"备份文件缺失: {rel}")
        dst = os.path.join(game_dir, *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        n += 1
        if on_event:
            try:
                on_event({"type": "step", "message": f"已还原: {rel}"})
            except Exception:
                pass
    return {"restored": n, "backup": os.path.basename(bdir)}


# --------------------------------------------------------------------------- scripts

_README_TXT = """JGame Localizer 汉化补丁
作品: {title}
引擎: {engine}
生成时间: {created}
覆盖文件: {nfiles} 个   写入译文: {nunits} 条   未译/失败条目: {skipped}

【内容】
  files/            补丁文件（与原游戏相同的相对目录结构）
  patch_info.json   文件校验信息（SHA256）
  apply_patch.bat   应用补丁（Windows）
  apply_patch.ps1   应用脚本本体
  restore_patch.bat 还原补丁（Windows）
  restore_patch.ps1 还原脚本本体
  README.txt        本说明

【应用方法】
1. 先把整个补丁包解压到任意文件夹（建议先备份游戏目录）。
2. 双击 apply_patch.bat，按提示输入游戏根目录（含 www 或 data 的文件夹）。
   也可以把游戏文件夹直接拖到 apply_patch.bat 上；或者把补丁包解压到游戏根目录后再双击。
3. 脚本会校验每个文件的原始 SHA256，确认版本一致后才覆盖，并把原文件备份到游戏目录的
   _jgl_backup\\<时间>\\ 下。若游戏版本不同会停止并提示，可加 -Force 参数强制覆盖。

【还原方法】
双击 restore_patch.bat，按提示输入游戏根目录；脚本会把最近一次备份还原回去。

【命令行】
powershell -ExecutionPolicy Bypass -File apply_patch.ps1 "D:\\games\\GAME" [-Force]
powershell -ExecutionPolicy Bypass -File restore_patch.ps1 "D:\\games\\GAME" [备份文件夹名]
"""

_APPLY_PS1 = r'''param([string]$GameDir = '', [switch]$Force)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$infoPath = Join-Path $here 'patch_info.json'
if (-not (Test-Path -LiteralPath $infoPath)) { throw 'patch_info.json 不存在，请先完整解压补丁包。' }
$info = Get-Content -LiteralPath $infoPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ([string]::IsNullOrWhiteSpace($GameDir)) {
    if (Test-Path -LiteralPath (Join-Path $here 'www\data\System.json')) { $GameDir = $here }
    elseif (Test-Path -LiteralPath (Join-Path $here 'data\System.json')) { $GameDir = $here }
    else { $GameDir = Read-Host '请输入游戏根目录（包含 www 或 data 的文件夹）' }
}
if (-not (Test-Path -LiteralPath $GameDir)) { throw ("游戏目录不存在: " + $GameDir) }
$GameDir = (Resolve-Path -LiteralPath $GameDir).Path
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$backupRoot = Join-Path $GameDir '_jgl_backup'
$backup = Join-Path $backupRoot $stamp
$k = 1
while (Test-Path -LiteralPath $backup) { $backup = Join-Path $backupRoot ($stamp + '_' + $k); $k++ }
$now = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
$manifest = [ordered]@{ time = $now; title = $info.title; files = @() }
$applied = @()
try {
    foreach ($p in $info.files.PSObject.Properties) {
        $rel = $p.Name
        $entry = $p.Value
        $src = Join-Path $here ('files\' + $rel)
        $target = Join-Path $GameDir $rel
        $targetFull = [System.IO.Path]::GetFullPath($target)
        $rootFull = $GameDir.TrimEnd('\') + '\'
        if (-not $targetFull.StartsWith($rootFull, [System.StringComparison]::OrdinalIgnoreCase)) { throw ('非法路径: ' + $rel) }
        if (-not (Test-Path -LiteralPath $target)) { throw ('目标文件不存在: ' + $rel) }
        if (-not (Test-Path -LiteralPath $src)) { throw ('补丁文件缺失: ' + $rel) }
        $cur = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLower()
        if ($cur -eq ([string]$entry.patched_sha256).ToLower()) { Write-Host ('[跳过] 已是补丁内容: ' + $rel); continue }
        if (($cur -ne ([string]$entry.original_sha256).ToLower()) -and (-not $Force)) {
            throw ('文件版本不匹配: ' + $rel + '  请确认游戏版本，或用 -Force 强制覆盖（会自动备份）。')
        }
        $bk = Join-Path $backup $rel
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $bk) | Out-Null
        Copy-Item -LiteralPath $target -Destination $bk -Force
        $manifest.files += [ordered]@{ rel = $rel; original_sha256 = $cur; patched_sha256 = ([string]$entry.patched_sha256).ToLower() }
        Copy-Item -LiteralPath $src -Destination $target -Force
        $applied += $rel
        Write-Host ('[应用] ' + $rel)
    }
    if ($applied.Count -gt 0) {
        New-Item -ItemType Directory -Force -Path $backup | Out-Null
        $manifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $backup 'manifest.json') -Encoding UTF8
        Write-Host ('完成：应用 ' + $applied.Count + ' 个文件。原文件备份在: ' + $backup)
    } else {
        Write-Host '没有需要应用的文件（均已打过补丁）。'
    }
} catch {
    if ($applied.Count -gt 0) {
        Write-Host '发生错误，正在回滚本次已覆盖的文件…'
        foreach ($rel in $applied) {
            Copy-Item -LiteralPath (Join-Path $backup $rel) -Destination (Join-Path $GameDir $rel) -Force
        }
    }
    throw
}
'''

_RESTORE_PS1 = r'''param([string]$GameDir = '', [string]$Backup = '')
$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($GameDir)) {
    $GameDir = Read-Host '请输入游戏根目录（包含 www 或 data 的文件夹）'
}
if (-not (Test-Path -LiteralPath $GameDir)) { throw ('游戏目录不存在: ' + $GameDir) }
$GameDir = (Resolve-Path -LiteralPath $GameDir).Path
$backupRoot = Join-Path $GameDir '_jgl_backup'
if (-not (Test-Path -LiteralPath $backupRoot)) { throw '没有找到 _jgl_backup 备份目录。' }
if ([string]::IsNullOrWhiteSpace($Backup)) {
    $cand = Get-ChildItem -LiteralPath $backupRoot -Directory | Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'manifest.json') } | Sort-Object Name -Descending
    if (-not $cand) { throw '没有可用的备份。' }
    $Backup = $cand[0].Name
}
$bdir = Join-Path $backupRoot $Backup
$mp = Join-Path $bdir 'manifest.json'
if (-not (Test-Path -LiteralPath $mp)) { throw ('备份不存在或缺少 manifest.json: ' + $bdir) }
$m = Get-Content -LiteralPath $mp -Raw -Encoding UTF8 | ConvertFrom-Json
$n = 0
foreach ($f in $m.files) {
    $rel = [string]$f.rel
    $src = Join-Path $bdir $rel
    if (-not (Test-Path -LiteralPath $src)) { throw ('备份文件缺失: ' + $rel) }
    $dst = Join-Path $GameDir $rel
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
    Copy-Item -LiteralPath $src -Destination $dst -Force
    $n++
    Write-Host ('[还原] ' + $rel)
}
Write-Host ('完成：还原 ' + $n + ' 个文件（备份: ' + $Backup + '）。')
'''

_APPLY_BAT = "@echo off\r\nchcp 65001 >nul\r\npowershell -NoProfile -ExecutionPolicy Bypass -File \"%~dp0apply_patch.ps1\" %*\r\necho.\r\npause\r\n"
_RESTORE_BAT = "@echo off\r\nchcp 65001 >nul\r\npowershell -NoProfile -ExecutionPolicy Bypass -File \"%~dp0restore_patch.ps1\" %*\r\necho.\r\npause\r\n"
