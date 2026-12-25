"""JGame Localizer 命令行入口（与 GUI 共用同一套 jgl 核心）。

用法示例：
  python scripts/cli.py detect "D:\\Game\\某游戏"
  python scripts/cli.py create "D:\\Game\\某游戏"
  python scripts/cli.py info <项目目录或slug>
  python scripts/cli.py glossary-candidates <项目>
  python scripts/cli.py translate <项目> --phases name,text --workers 4
  python scripts/cli.py qa <项目>
  python scripts/cli.py build-patch <项目>
  python scripts/cli.py apply <项目> [--force]
  python scripts/cli.py restore <项目>
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

from jgl import patch as patch_mod
from jgl.engine import detect_engine
from jgl.glossary import extract_candidates, merge_candidates
from jgl.project import DEFAULT_PROJECTS_ROOT, Project, ProjectError


def resolve_project(arg: str) -> Project:
    if os.path.isdir(arg) and os.path.isfile(os.path.join(arg, "project.json")):
        return Project(arg)
    cand = os.path.join(DEFAULT_PROJECTS_ROOT, arg)
    if os.path.isfile(os.path.join(cand, "project.json")):
        return Project(cand)
    for m in Project.list_projects():
        if m.get("slug") == arg or m.get("root", "").endswith(os.sep + arg):
            return Project(m["root"])
    raise SystemExit(f"找不到项目: {arg}")


def cmd_detect(a):
    info = detect_engine(a.game_dir)
    for k, v in info.__dict__.items():
        print(f"{k}: {v}")


def cmd_create(a):
    try:
        p = Project.create(a.game_dir, on_event=lambda e: print("·", e.get("message")))
    except ProjectError as e:
        raise SystemExit(str(e))
    print(f"项目已创建: {p.root}")
    print(f"标题: {p.title}  引擎: {p.engine_label} 条目: {len(p.units)}")


def cmd_projects(a):
    for m in Project.list_projects():
        print(f"{m.get('slug')} | {m.get('engine_label')} | {m.get('title')} | {m.get('game_dir')}")


def cmd_info(a):
    p = resolve_project(a.project)
    st = p.stats()
    print(f"项目: {p.slug}\n标题: {p.title}\n引擎: {p.engine_label}\n游戏目录: {p.game_dir}")
    print(f"单位: {len(p.units)}  待译: {st['total']}  已译: {st['translated']}  失败: {st['failed']}  未译: {st['missing']}")
    print(f"字符: {st['translated_chars']}/{st['chars']}")


def cmd_candidates(a):
    p = resolve_project(a.project)
    cand = extract_candidates(p.units)
    added = merge_candidates(p.glossary, cand)
    p.save_glossary()
    print(f"新增候选 {added} 条（人名 {len(cand['characters'])} 候选，片假名词 {len(cand['terms'])} 候选）")
    print("人名候选:", "、".join(c["jp"] for c in cand["characters"][:40]))
    print("术语候选:", "、".join(c["jp"] for c in cand["terms"][:40]))


def cmd_glossary_set(a):
    p = resolve_project(a.project)
    from jgl.glossary import upsert_entry
    ok = upsert_entry(p.glossary, a.section, a.jp, a.zh, a.note or "", overwrite=True)
    p.save_glossary()
    print("已保存" if ok else "未保存（日文为空？）")


def cmd_setting(a):
    from jgl.translator import DEFAULT_SETTINGS
    p = resolve_project(a.project)
    s = dict(p.settings)
    args = list(a.kv)
    pairs = []
    if len(args) == 2 and "=" not in args[0] and "=" not in args[1]:
        pairs.append((args[0], args[1]))
    else:
        for kv in args:
            if "=" not in kv:
                print(f"参数格式应为 key=value（或 key value 成对）：{kv}")
                return
            k, _, v = kv.partition("=")
            pairs.append((k, v))
    for k, v in pairs:
        k = k.strip()
        if k not in DEFAULT_SETTINGS:
            print(f"未知设置项：{k}（可用：{', '.join(sorted(DEFAULT_SETTINGS))}）")
            return
        v = v.strip()
        low = v.lower()
        if low in ("true", "false"):
            val = low == "true"
        else:
            try:
                val = int(v)
            except ValueError:
                try:
                    val = float(v)
                except ValueError:
                    val = v
        s[k] = val
    p.save_settings(s)
    print("已保存设置（密钥不显示）")


def cmd_translate(a):
    p = resolve_project(a.project)
    phases = tuple(x.strip() for x in a.phases.split(",") if x.strip())
    stop = threading.Event()
    t0 = time.time()

    def on_event(ev):
        t = ev.get("type")
        if t == "start":
            print(f"[开始] 本次待译 {ev.get('pending')} 条（限 {a.limit}）", flush=True)
        elif t == "batches":
            print(f"[分批] {ev.get('batches')} 批，工作项 {ev.get('work')}，复用 {ev.get('reused')}，并发 {ev.get('workers')}", flush=True)
        elif t == "batch":
            line = (f"[{time.strftime('%H:%M:%S')}] {ev.get('done')}/{ev.get('total')} 批 | "
                    f"本批 ok={ev.get('batch_ok')} fail={ev.get('batch_fail')} | 累计 ok={ev.get('ok')} fail={ev.get('failed')}")
            print(line, flush=True)
            if a.verbose and ev.get("batch_fail"):
                print("   [失败批次]", flush=True)
        elif t == "glossary":
            print(f"[术语表] 自动补充 {ev.get('added')} 条", flush=True)
        elif t == "done":
            print(f"[完成] {ev.get('summary')} 用时 {time.time() - t0:.1f}s", flush=True)
        elif t == "progress":
            print(f"[复用] {ev.get('done')}/{ev.get('total')}", flush=True)

    try:
        p.translate(phases=phases, on_event=on_event, stop_event=stop, only_failed=a.only_failed, limit=a.limit)
    except Exception as e:
        print(f"翻译中止: {type(e).__name__}: {e}", flush=True)
        raise SystemExit(1)


def cmd_qa(a):
    p = resolve_project(a.project)
    rep = p.run_qa()
    s = rep["summary"]
    print(f"总 {s['total']} | 已译 {s['translated']} | 未译 {s['missing']} | 失败 {s['failed']} | 错误 {s['errors']} | 警告 {s['warnings']} | 提示 {s['infos']}")
    print("分类:", s["by_code"])
    print("报告:", p.qa_txt_path)


def cmd_repair(a):
    p = resolve_project(a.project)
    r = p.repair_invalid()
    print(f"已清回待译 {r['reset']} 条 | 原因: {r['reasons']}")


def cmd_repair_speakers(a):
    p = resolve_project(a.project)
    n = p.repair_speaker_tags()
    print(f"已重置含日文尖括号说话人名的对话译文 {n} 条为待译")


def cmd_export_csv(a):
    p = resolve_project(a.project)
    print(p.export_units_for_review())


def cmd_build_patch(a):
    p = resolve_project(a.project)
    try:
        out = patch_mod.build_patch(p, a.out, on_event=lambda e: print("·", e.get("message", "")) if e.get("type") == "step" else None)
    except patch_mod.PatchError as e:
        raise SystemExit(str(e))
    print("补丁已生成:", out)


def cmd_apply(a):
    p = resolve_project(a.project)
    try:
        res = patch_mod.apply_patch(p, a.patch, force=a.force, on_event=lambda e: print("·", e.get("message")))
    except patch_mod.PatchError as e:
        raise SystemExit(f"应用失败: {e}")
    print(f"应用完成: {res}")


def cmd_restore(a):
    p = resolve_project(a.project)
    try:
        res = patch_mod.restore_backup(p.game_dir, a.backup, on_event=lambda e: print("·", e.get("message")))
    except patch_mod.PatchError as e:
        raise SystemExit(f"还原失败: {e}")
    print(f"还原完成: {res}")


def cmd_backups(a):
    p = resolve_project(a.project)
    for b in patch_mod.list_backups(p.game_dir):
        print(f"{b['name']} | {b['time']} | {b['files']} 文件 | {b['title']}")


def main():
    ap = argparse.ArgumentParser(prog="jgl")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("detect"); p.add_argument("game_dir"); p.set_defaults(fn=cmd_detect)
    p = sub.add_parser("create"); p.add_argument("game_dir"); p.set_defaults(fn=cmd_create)
    p = sub.add_parser("projects"); p.set_defaults(fn=cmd_projects)
    p = sub.add_parser("info"); p.add_argument("project"); p.set_defaults(fn=cmd_info)
    p = sub.add_parser("glossary-candidates"); p.add_argument("project"); p.set_defaults(fn=cmd_candidates)
    p = sub.add_parser("glossary-set"); p.add_argument("project")
    p.add_argument("--section", choices=["characters", "terms"], required=True)
    p.add_argument("--jp", required=True); p.add_argument("--zh", required=True); p.add_argument("--note", default="")
    p.set_defaults(fn=cmd_glossary_set)
    p = sub.add_parser("set-setting"); p.add_argument("project"); p.add_argument("kv", nargs="+"); p.set_defaults(fn=cmd_setting)
    p = sub.add_parser("translate"); p.add_argument("project")
    p.add_argument("--phases", default="name,text"); p.add_argument("--limit", type=int, default=None)
    p.add_argument("--only-failed", action="store_true"); p.add_argument("--verbose", action="store_true")
    p.set_defaults(fn=cmd_translate)
    p = sub.add_parser("qa"); p.add_argument("project"); p.set_defaults(fn=cmd_qa)
    p = sub.add_parser("repair-invalid"); p.add_argument("project"); p.set_defaults(fn=cmd_repair)
    p = sub.add_parser("repair-speakers"); p.add_argument("project"); p.set_defaults(fn=cmd_repair_speakers)
    p = sub.add_parser("export-csv"); p.add_argument("project"); p.set_defaults(fn=cmd_export_csv)
    p = sub.add_parser("build-patch"); p.add_argument("project"); p.add_argument("--out", default=None); p.set_defaults(fn=cmd_build_patch)
    p = sub.add_parser("apply"); p.add_argument("project"); p.add_argument("--patch", default=None); p.add_argument("--force", action="store_true"); p.set_defaults(fn=cmd_apply)
    p = sub.add_parser("restore"); p.add_argument("project"); p.add_argument("--backup", default=None); p.set_defaults(fn=cmd_restore)
    p = sub.add_parser("backups"); p.add_argument("project"); p.set_defaults(fn=cmd_backups)

    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
