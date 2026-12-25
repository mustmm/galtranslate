"""JGame Localizer 图形界面（tkinter，无第三方 GUI 依赖）。"""
from __future__ import annotations

import os
import threading
import time
import tkinter as tk
import traceback
import queue
from tkinter import ttk, filedialog, messagebox

from . import patch as patch_mod
from . import qa as qa_mod
from .glossary import extract_candidates, merge_candidates, upsert_entry
from .project import Project, ProjectError, DEFAULT_PROJECTS_ROOT
from .translator import LLMClient, active_entry

PAGE_SIZE = 120


def _run_in_thread(fn):
    """兼容旧调用：后台执行并返回线程。"""
    t = threading.Thread(target=fn, daemon=True)
    t.start()
    return t


class App:
    def __init__(self, root: tk.Tk, initial_game: str | None = None):
        self.root = root
        self.root.title("JGame Localizer · 日文游戏汉化助手")
        self.root.geometry("1180x820")
        self.root.minsize(1020, 720)

        self.project: Project | None = None
        self.projects: list[dict] = []
        self.queue: queue.Queue = queue.Queue()
        self._busy = 0
        self._translating = False
        self._stop_event: threading.Event | None = None
        self._done_cbs: dict[str, object] = {}
        self._busy_buttons: list[ttk.Widget] = []
        self.log_widgets: dict[str, tk.Text] = {}
        self.status_var = tk.StringVar(value="就绪")
        self.progress_var = tk.DoubleVar(value=0.0)

        # 校对页运行时数据
        self.review_rows: list[dict] = []
        self.review_page = 0
        self.review_filtered: list[dict] = []
        self.review_uid: str | None = None
        self.backup_map: dict[str, str] = {}

        self._build_style()
        self._build_topbar()
        self._build_notebook()
        self._build_statusbar()

        self._refresh_projects(select_slug=None, auto_first=initial_game is None)
        self.root.after(80, self._poll_queue)
        if initial_game:
            self.root.after(200, lambda: self._create_project_from_dir(initial_game))

    # ------------------------------------------------------------------ style

    def _build_style(self):
        style = ttk.Style(self.root)
        try:
            if "vista" in style.theme_names():
                style.theme_use("vista")
        except Exception:
            pass
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 12, "bold"))
        style.configure("Sub.TLabel", font=("Microsoft YaHei UI", 9))
        style.configure("Hint.TLabel", foreground="#666666")
        style.configure("Treeview", rowheight=24, font=("Microsoft YaHei UI", 9))
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 9, "bold"))

    # ------------------------------------------------------------------ top bar

    def _build_topbar(self):
        frm = ttk.Frame(self.root, padding=(10, 8, 10, 4))
        frm.pack(fill="x")
        ttk.Label(frm, text="当前项目:").pack(side="left")
        self.var_project = tk.StringVar()
        self.cmb_project = ttk.Combobox(frm, textvariable=self.var_project, state="readonly", width=62)
        self.cmb_project.pack(side="left", padx=(6, 6))
        self.cmb_project.bind("<<ComboboxSelected>>", self._on_project_selected)
        btn_refresh_prj = ttk.Button(frm, text="刷新列表", command=lambda: self._refresh_projects())
        btn_refresh_prj.pack(side="left", padx=3)
        btn_new_prj = ttk.Button(frm, text="新建项目（选择游戏目录）…", command=self._choose_game_dir)
        btn_new_prj.pack(side="left", padx=3)
        self._busy_buttons += [self.cmb_project, btn_refresh_prj, btn_new_prj]

    # ------------------------------------------------------------------ status bar

    def _build_statusbar(self):
        bar = ttk.Frame(self.root, padding=(10, 2, 10, 6))
        bar.pack(fill="x", side="bottom")
        ttk.Separator(bar, orient="horizontal").pack(fill="x", pady=(0, 4))
        ttk.Label(bar, textvariable=self.status_var, style="Hint.TLabel", anchor="w").pack(fill="x")

    # ------------------------------------------------------------------ notebook

    def _build_notebook(self):
        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=10, pady=(4, 2))
        self.tab_project = ttk.Frame(self.nb, padding=10)
        self.tab_glossary = ttk.Frame(self.nb, padding=10)
        self.tab_translate = ttk.Frame(self.nb, padding=10)
        self.tab_review = ttk.Frame(self.nb, padding=10)
        self.tab_patch = ttk.Frame(self.nb, padding=10)
        self.nb.add(self.tab_project, text=" ① 项目与 API 设置 ")
        self.nb.add(self.tab_glossary, text=" ② 上下文、人名表、术语表 ")
        self.nb.add(self.tab_translate, text=" ③ 翻译 ")
        self.nb.add(self.tab_review, text=" ④ 校对与 QA ")
        self.nb.add(self.tab_patch, text=" ⑤ 汉化补丁 ")
        self._build_project_tab()
        self._build_glossary_tab()
        self._build_translate_tab()
        self._build_review_tab()
        self._build_patch_tab()

    def _make_text(self, parent, height=8, width=90):
        frm = ttk.Frame(parent)
        txt = tk.Text(frm, height=height, width=width, wrap="word", undo=True,
                      font=("Microsoft YaHei UI", 10))
        sb = ttk.Scrollbar(frm, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        txt.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        frm.rowconfigure(0, weight=1)
        frm.columnconfigure(0, weight=1)
        return frm, txt

    def _log(self, key: str, msg: str, clear: bool = False):
        w = self.log_widgets.get(key)
        if w is None:
            self.status_var.set(msg[:200])
            return
        w.configure(state="normal")
        if clear:
            w.delete("1.0", "end")
        stamp = time.strftime("%H:%M:%S")
        w.insert("end", f"[{stamp}] {msg}\n")
        w.see("end")
        w.configure(state="disabled")

    def _set_text(self, widget: tk.Text, text: str, readonly: bool = True):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        if readonly:
            widget.configure(state="disabled")

    def _get_text(self, widget: tk.Text) -> str:
        return widget.get("1.0", "end-1c")

    # ================================================================== tab 1: project

    def _build_project_tab(self):
        tab = self.tab_project
        info = ttk.LabelFrame(tab, text="项目信息", padding=10)
        info.pack(fill="x")
        self.lbl_title = ttk.Label(info, text="尚未打开项目", style="Title.TLabel")
        self.lbl_title.pack(anchor="w")
        self.lbl_info = ttk.Label(info, text="", style="Sub.TLabel", justify="left")
        self.lbl_info.pack(anchor="w", pady=(4, 0))
        self.lbl_stats = ttk.Label(info, text="", style="Sub.TLabel")
        self.lbl_stats.pack(anchor="w", pady=(4, 0))

        api = ttk.LabelFrame(tab, text="模型 API 设置（OpenAI 兼容接口，默认 DeepSeek）", padding=10)
        api.pack(fill="x", pady=(10, 0))
        self.var_api_base = tk.StringVar()
        self.var_model = tk.StringVar()
        self.var_api_key = tk.StringVar()
        self.var_temp = tk.StringVar()
        self.var_workers = tk.StringVar()
        self.var_batch = tk.StringVar()
        self.var_maxchars = tk.StringVar()
        self.var_timeout = tk.StringVar()
        self.var_think = tk.BooleanVar()
        self.var_autogloss = tk.BooleanVar()
        self.var_dedupe = tk.BooleanVar()
        self.var_skipplugins = tk.BooleanVar()

        r = 0
        ttk.Label(api, text="API 地址（Base URL）").grid(row=r, column=0, sticky="w", pady=3)
        ttk.Entry(api, textvariable=self.var_api_base, width=48).grid(row=r, column=1, sticky="w", padx=6)
        ttk.Label(api, text="例如 https://api.deepseek.com", style="Hint.TLabel").grid(row=r, column=2, sticky="w")
        r += 1
        ttk.Label(api, text="模型名称").grid(row=r, column=0, sticky="w", pady=3)
        ttk.Entry(api, textvariable=self.var_model, width=48).grid(row=r, column=1, sticky="w", padx=6)
        ttk.Label(api, text="例如 deepseek-v4-pro（以服务端 /models 为准）", style="Hint.TLabel").grid(row=r, column=2, sticky="w")
        r += 1
        ttk.Label(api, text="API Key（只保存在本机项目设置中）").grid(row=r, column=0, sticky="w", pady=3)
        keyframe = ttk.Frame(api)
        keyframe.grid(row=r, column=1, sticky="w", padx=6)
        self.ent_key = ttk.Entry(keyframe, textvariable=self.var_api_key, width=38, show="*")
        self.ent_key.pack(side="left")
        self.var_showkey = tk.BooleanVar(value=False)
        ttk.Checkbutton(keyframe, text="显示", variable=self.var_showkey,
                        command=self._toggle_key_show).pack(side="left", padx=6)
        ttk.Label(api, text="仅本次会话内留在内存中，不写日志", style="Hint.TLabel").grid(row=r, column=2, sticky="w")
        r += 1

        num = ttk.Frame(api)
        num.grid(row=r, column=0, columnspan=3, sticky="w", pady=(6, 0))
        for label, var, width in [
            ("温度", self.var_temp, 6), ("并发数", self.var_workers, 6),
            ("每批条数", self.var_batch, 6), ("每批最大字符", self.var_maxchars, 8),
            ("超时(秒)", self.var_timeout, 6),
        ]:
            ttk.Label(num, text=label).pack(side="left", padx=(0, 4))
            ttk.Entry(num, textvariable=var, width=width).pack(side="left", padx=(0, 12))
        r += 1

        opts = ttk.Frame(api)
        opts.grid(row=r, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Checkbutton(opts, text="启用思考模式（更慢更贵；默认关闭）", variable=self.var_think).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(opts, text="翻译后自动把名称沉淀进术语表", variable=self.var_autogloss).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(opts, text="同一文本去重复用译文", variable=self.var_dedupe).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(opts, text="跳过插件参数(plugin_param)", variable=self.var_skipplugins).pack(side="left")
        r += 1

        btns = ttk.Frame(api)
        btns.grid(row=r, column=0, columnspan=3, sticky="w", pady=(10, 0))
        b_save = ttk.Button(btns, text="保存设置", command=lambda: self._save_settings())
        b_save.pack(side="left")
        b_test = ttk.Button(btns, text="测试连接", command=self._test_connection)
        b_test.pack(side="left", padx=8)
        ttk.Label(btns, text="翻译时会自动保存当前设置", style="Hint.TLabel").pack(side="left", padx=8)
        self._busy_buttons += [b_save]

        logfrm, self.txt_project_log = self._make_log_box(tab, "操作日志", height=8)
        logfrm.pack(fill="both", expand=True, pady=(10, 0))

    def _make_log_box(self, parent, title, height=8):
        lf = ttk.LabelFrame(parent, text=title, padding=6)
        inner, txt = self._make_text(lf, height=height)
        inner.pack(fill="both", expand=True)
        txt.configure(state="disabled")
        self.log_widgets[title] = txt
        return lf, txt

    def _toggle_key_show(self):
        self.ent_key.configure(show="" if self.var_showkey.get() else "*")

    def _populate_settings_ui(self):
        p = self.project
        if not p:
            return
        s = p.settings
        self.var_api_base.set(s.get("api_base") or "")
        self.var_model.set(s.get("model") or "")
        self.var_api_key.set(s.get("api_key") or "")
        self.var_temp.set(str(s.get("temperature", 0.3)))
        self.var_workers.set(str(s.get("workers", 4)))
        self.var_batch.set(str(s.get("batch_size", 12)))
        self.var_maxchars.set(str(s.get("max_chars_per_batch", 2000)))
        self.var_timeout.set(str(s.get("timeout", 180)))
        self.var_think.set(bool(s.get("thinking")))
        self.var_autogloss.set(bool(s.get("auto_glossary", True)))
        self.var_dedupe.set(bool(s.get("dedupe", True)))
        self.var_skipplugins.set(bool(s.get("skip_plugins", False)))

    def _save_settings(self, silent: bool = False) -> bool:
        p = self.project
        if p is None:
            return False
        try:
            s = dict(p.settings)
            s.update({
                "api_base": self.var_api_base.get().strip(),
                "model": self.var_model.get().strip(),
                "api_key": self.var_api_key.get().strip(),
                "temperature": float(self.var_temp.get() or 0.3),
                "workers": int(float(self.var_workers.get() or 4)),
                "batch_size": int(float(self.var_batch.get() or 12)),
                "max_chars_per_batch": int(float(self.var_maxchars.get() or 2000)),
                "timeout": int(float(self.var_timeout.get() or 180)),
                "thinking": bool(self.var_think.get()),
                "auto_glossary": bool(self.var_autogloss.get()),
                "dedupe": bool(self.var_dedupe.get()),
                "skip_plugins": bool(self.var_skipplugins.get()),
            })
        except ValueError as e:
            if not silent:
                messagebox.showwarning("数值格式有误", f"请检查数字输入：{e}")
            return False
        if s["workers"] < 1:
            s["workers"] = 1
        if s["batch_size"] < 1:
            s["batch_size"] = 1
        p.save_settings(s)
        self._log("project", "设置已保存（API Key 不写入日志）")
        self.status_var.set("设置已保存")
        return True

    def _test_connection(self):
        p = self.project
        if p is None:
            messagebox.showinfo("提示", "请先选择或新建一个项目。")
            return
        if not self._save_settings():
            return
        settings = dict(p.settings)
        self._run_bg("test", lambda: LLMClient(settings).test())

    def _on_test_done(self, res):
        model = self.project.settings.get("model") if self.project else ""
        self._log("project", f"连接测试成功：{res!r}")
        messagebox.showinfo("连接成功", f"模型「{model}」响应正常：{res}")

    # ------------------------------------------------------------------ project lifecycle

    def _refresh_projects(self, select_slug: str | None = None, auto_first: bool = False):
        cur_slug = self.project.slug if self.project else None
        self.projects = Project.list_projects(DEFAULT_PROJECTS_ROOT)
        vals = []
        for m in self.projects:
            vals.append(f"{m.get('title') or m.get('slug')} · {m.get('engine_label') or m.get('engine')} · {m.get('slug')}")
        self.cmb_project["values"] = vals
        target = select_slug or cur_slug
        if target:
            for i, m in enumerate(self.projects):
                if m.get("slug") == target:
                    self.cmb_project.current(i)
                    self._load_project(m["root"])
                    return
        if auto_first and self.projects:
            self.cmb_project.current(0)
            self._load_project(self.projects[0]["root"])
        elif not self.projects:
            self.var_project.set("")
            self.project = None
            self.lbl_title.configure(text="尚未打开项目")
            self.lbl_info.configure(text="点击上方「新建项目（选择游戏目录）…」创建新项目。")
            self.lbl_stats.configure(text="")

    def _on_project_selected(self, _event=None):
        if self._busy > 0:
            self._select_project_in_combo()
            messagebox.showinfo("提示", "当前有任务在运行，请等待完成后再切换项目。")
            return
        idx = self.cmb_project.current()
        if 0 <= idx < len(self.projects):
            self._load_project(self.projects[idx]["root"])

    def _select_project_in_combo(self):
        if self.project:
            for i, m in enumerate(self.projects):
                if m.get("slug") == self.project.slug:
                    self.cmb_project.current(i)
                    return

    def _load_project(self, root: str):
        try:
            p = Project(root)
        except Exception as e:
            messagebox.showerror("加载失败", str(e))
            return
        self.project = p
        self.review_page = 0
        self.review_uid = None
        self._populate_settings_ui()
        self._populate_glossary_ui()
        self.lbl_title.configure(text=f"{p.title}")
        self.lbl_info.configure(
            text=f"引擎：{p.engine_label}　项目目录：{p.root}\n游戏目录：{p.game_dir}")
        self._update_stats()
        self._refresh_backup_combo()
        self._log("project", f"已加载项目：{p.title}（{p.slug}）")
        self._refresh_review()

    def _choose_game_dir(self):
        if self._busy > 0:
            messagebox.showinfo("提示", "当前有任务在运行，请稍候。")
            return
        d = filedialog.askdirectory(title="选择日文游戏根目录（包含 www 或 data 文件夹）")
        if d:
            self._create_project_from_dir(d)

    def _create_project_from_dir(self, game_dir: str):
        if self._busy > 0:
            messagebox.showinfo("提示", "当前有任务在运行，请稍候。")
            return
        self._log("project", f"新建项目：{game_dir}", clear=True)

        def emit(ev):
            try:
                msg = ev.get("message") or ev.get("type") or ""
                self.queue.put(("log", "project", str(msg)))
            except Exception:
                pass

        self._run_bg("create", lambda: Project.create(game_dir, DEFAULT_PROJECTS_ROOT, on_event=emit),
                     on_done=self._on_created)

    def _on_created(self, res: Project):
        self._log("project", f"项目创建完成：{res.root}")
        self.project = res
        self._refresh_projects(select_slug=res.slug)
        messagebox.showinfo("完成", f"项目已创建：{res.title}\n条目 {len(res.units)} 条，请前往「上下文、人名表、术语表」页继续。")

    def _update_stats(self):
        p = self.project
        if not p:
            return
        st = p.stats()
        text = (f"条目 {st['total']}（约 {st['chars']} 字）　已译 {st['translated']}　失败 {st['failed']}　"
                f"未译 {st['missing']}")
        self.lbl_stats.configure(text=text)
        self.lbl_translate_stats.configure(text=text) if hasattr(self, "lbl_translate_stats") else None

    # ================================================================== tab 2: glossary

    def _build_glossary_tab(self):
        tab = self.tab_glossary
        ctx = ttk.LabelFrame(tab, text="游戏上下文与文风要求（每批请求都会发送给模型；最多取前 6000 字）", padding=8)
        ctx.pack(fill="x")
        inner, self.txt_context = self._make_text(ctx, height=6)
        inner.pack(fill="x")
        ctxbtn = ttk.Frame(tab)
        ctxbtn.pack(fill="x", pady=(6, 4))
        b_ctx = ttk.Button(ctxbtn, text="保存上下文与术语表", command=self._save_glossary_from_ui)
        b_ctx.pack(side="left")
        b_cand = ttk.Button(ctxbtn, text="从游戏文本提取候选（人名/片假名词）", command=self._gen_candidates)
        b_cand.pack(side="left", padx=8)
        ttk.Label(ctxbtn, text="提示：只有填写了译名的条目会发送给模型；未填译名的角色请自译并保持前后一致。",
                  style="Hint.TLabel").pack(side="left", padx=8)

        tables = ttk.Frame(tab)
        tables.pack(fill="both", expand=True)
        tables.columnconfigure(0, weight=1)
        tables.rowconfigure(0, weight=1)
        tables.rowconfigure(1, weight=1)
        self.tree_chars, self.frm_chars = self._make_glossary_table(tables, "人名 / 角色名对照表（characters）", 5)
        self.frm_chars.grid(row=0, column=0, sticky="nsew")
        self.tree_terms, self.frm_terms = self._make_glossary_table(tables, "术语对照表（terms）", 8)
        self.frm_terms.grid(row=1, column=0, sticky="nsew", pady=(8, 0))

    def _make_glossary_table(self, parent, title, height):
        frm = ttk.LabelFrame(parent, text=title, padding=6)
        tree = ttk.Treeview(frm, columns=("jp", "zh", "note"), show="headings", height=height)
        for col, text, width in [("jp", "日文原文", 240), ("zh", "中文译名", 240), ("note", "备注", 300)]:
            tree.heading(col, text=text)
            tree.column(col, width=width, anchor="w")
        sb = ttk.Scrollbar(frm, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        frm.columnconfigure(0, weight=1)
        frm.rowconfigure(0, weight=1)

        ef = ttk.Frame(frm)
        ef.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Label(ef, text="日文").pack(side="left")
        e_jp = ttk.Entry(ef, width=24)
        e_jp.pack(side="left", padx=(4, 10))
        ttk.Label(ef, text="译名").pack(side="left")
        e_zh = ttk.Entry(ef, width=24)
        e_zh.pack(side="left", padx=(4, 10))
        ttk.Label(ef, text="备注").pack(side="left")
        e_note = ttk.Entry(ef, width=26)
        e_note.pack(side="left", padx=(4, 10))

        # 保存控件引用并绑定事件（用 tree 名字区分）
        tree._jgl_entries = (e_jp, e_zh, e_note)
        tree.bind("<<TreeviewSelect>>", lambda ev, t=tree: self._on_glossary_select(t))
        tree.bind("<Double-1>", lambda ev, t=tree: self._on_glossary_select(t))

        btn_add = ttk.Button(ef, text="添加/更新", command=lambda t=tree: self._glossary_upsert_from_ui(t))
        btn_add.pack(side="left")
        btn_del = ttk.Button(ef, text="删除选中", command=lambda t=tree: self._glossary_delete_from_ui(t))
        btn_del.pack(side="left", padx=6)
        return tree, frm

    def _populate_glossary_ui(self):
        p = self.project
        if not p:
            return
        g = p.glossary
        self._set_text(self.txt_context, g.get("context") or "", readonly=False)
        self._fill_glossary_tree(self.tree_chars, g.get("characters") or [])
        self._fill_glossary_tree(self.tree_terms, g.get("terms") or [])

    def _fill_glossary_tree(self, tree: ttk.Treeview, entries: list[dict]):
        tree.delete(*tree.get_children())
        for i, e in enumerate(entries):
            tree.insert("", "end", iid=str(i), values=(e.get("jp", ""), e.get("zh", ""), e.get("note", "")))

    def _section_for_tree(self, tree: ttk.Treeview) -> str:
        return "characters" if tree is self.tree_chars else "terms"

    def _on_glossary_select(self, tree: ttk.Treeview):
        sel = tree.selection()
        if not sel:
            return
        try:
            idx = int(sel[0])
        except ValueError:
            return
        section = self._section_for_tree(tree)
        entries = self.project.glossary.get(section) or []
        if 0 <= idx < len(entries):
            e = entries[idx]
            w_jp, w_zh, w_note = tree._jgl_entries
            for w, v in ((w_jp, e.get("jp", "")), (w_zh, e.get("zh", "")), (w_note, e.get("note", ""))):
                w.delete(0, "end")
                w.insert(0, v)

    def _glossary_upsert_from_ui(self, tree: ttk.Treeview):
        p = self.project
        if not p:
            return
        w_jp, w_zh, w_note = tree._jgl_entries
        jp, zh, note = w_jp.get().strip(), w_zh.get().strip(), w_note.get().strip()
        if not jp:
            messagebox.showinfo("提示", "请填写日文原文。")
            return
        section = self._section_for_tree(tree)
        upsert_entry(p.glossary, section, jp, zh, note, overwrite=True)
        p.save_glossary()
        self._fill_glossary_tree(tree, p.glossary.get(section) or [])
        self.status_var.set(f"已更新条目：{jp} → {zh}")

    def _glossary_delete_from_ui(self, tree: ttk.Treeview):
        p = self.project
        if not p:
            return
        sel = tree.selection()
        if not sel:
            return
        section = self._section_for_tree(tree)
        entries = p.glossary.get(section) or []
        idxs = sorted((int(s) for s in sel), reverse=True)
        for i in idxs:
            if 0 <= i < len(entries):
                entries.pop(i)
        p.save_glossary()
        self._fill_glossary_tree(tree, entries)
        messagebox.showinfo("已删除", f"已从术语表中删除 {len(idxs)} 条。")

    def _save_glossary_from_ui(self):
        p = self.project
        if not p:
            return
        p.glossary["context"] = self._get_text(self.txt_context).strip()
        p.save_glossary()
        self.status_var.set("上下文与术语表已保存")

    def _gen_candidates(self):
        p = self.project
        if not p:
            return
        cand = extract_candidates(p.units)
        added = merge_candidates(p.glossary, cand)
        p.save_glossary()
        self._populate_glossary_ui()
        messagebox.showinfo("候选已加入", f"新增 {added} 条候选（人名 {len(cand['characters'])}，术语 {len(cand['terms'])}）。\n请为有用的候选项填写中文译名，空译名不会发送给模型。")

    # ================================================================== tab 3: translate

    def _build_translate_tab(self):
        tab = self.tab_translate
        top = ttk.LabelFrame(tab, text="翻译进度", padding=8)
        top.pack(fill="x")
        self.lbl_translate_stats = ttk.Label(top, text="")
        self.lbl_translate_stats.pack(anchor="w")
        self.pb = ttk.Progressbar(top, variable=self.progress_var, maximum=100, mode="determinate")
        self.pb.pack(fill="x", pady=6)
        self.var_progress_text = tk.StringVar(value="尚未开始")
        ttk.Label(top, textvariable=self.var_progress_text, style="Sub.TLabel").pack(anchor="w")

        opts = ttk.LabelFrame(tab, text="选项", padding=8)
        opts.pack(fill="x", pady=(8, 0))
        self.var_phase_name = tk.BooleanVar(value=True)
        self.var_phase_text = tk.BooleanVar(value=True)
        self.var_only_failed = tk.BooleanVar(value=False)
        self.var_limit = tk.StringVar()
        ttk.Checkbutton(opts, text="名称阶段（人名、道具/技能名、系统术语等，优先级高）", variable=self.var_phase_name).pack(side="left")
        ttk.Checkbutton(opts, text="文本阶段（对话、说明、地点名等）", variable=self.var_phase_text).pack(side="left", padx=12)
        ttk.Checkbutton(opts, text="仅重试失败条目", variable=self.var_only_failed).pack(side="left", padx=12)
        ttk.Label(opts, text="本次条数上限(留空=全部)").pack(side="left", padx=(12, 4))
        ttk.Entry(opts, textvariable=self.var_limit, width=8).pack(side="left")
        ttk.Label(opts, text="（并发/批量/温度/思考模式等在「项目与 API 设置」页修改）", style="Hint.TLabel").pack(side="left", padx=10)

        btns = ttk.Frame(tab)
        btns.pack(fill="x", pady=(8, 0))
        self.btn_trans_start = ttk.Button(btns, text="开始翻译", command=self._start_translate)
        self.btn_trans_start.pack(side="left")
        self.btn_trans_stop = ttk.Button(btns, text="停止", command=self._stop_translate, state="disabled")
        self.btn_trans_stop.pack(side="left", padx=8)
        b_stats = ttk.Button(btns, text="刷新统计", command=self._on_refresh_stats)
        b_stats.pack(side="left", padx=8)
        self._busy_buttons += [self.btn_trans_start, b_stats]

        logfrm, self.txt_translate_log = self._make_log_box(tab, "翻译", height=16)
        logfrm.pack(fill="both", expand=True, pady=(8, 0))

    def _on_refresh_stats(self):
        self._update_stats()
        self._refresh_review()

    def _start_translate(self):
        p = self.project
        if p is None:
            messagebox.showinfo("提示", "请先选择或新建项目。")
            return
        if self._translating:
            return
        if not self._save_settings():
            return
        if not str(p.settings.get("api_key") or "").strip():
            messagebox.showwarning("缺少 API Key", "请先在「项目与 API 设置」页填写 API Key 并保存。")
            self.nb.select(self.tab_project)
            return
        phases = tuple(x for x, on in (("name", self.var_phase_name.get()), ("text", self.var_phase_text.get())) if on)
        if not phases:
            messagebox.showinfo("提示", "请至少勾选一个翻译阶段。")
            return
        limit_txt = self.var_limit.get().strip()
        limit = None
        if limit_txt:
            try:
                limit = int(limit_txt)
                if limit <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showwarning("提示", "条数上限应为正整数，留空表示全部。")
                return
        only_failed = bool(self.var_only_failed.get())
        self._translating = True
        self._stop_event = threading.Event()
        self.btn_trans_stop.configure(state="normal")
        self.progress_var.set(0)
        self.var_progress_text.set("正在准备批次…")
        self._log("translate", f"开始翻译：阶段={phases} 仅失败={only_failed} 上限={limit}", clear=True)

        def work():
            return p.translate(phases=phases, on_event=lambda ev: self.queue.put(("tevent", ev)),
                               stop_event=self._stop_event, only_failed=only_failed, limit=limit)

        self._run_bg("translate", work, on_done=self._on_translate_done)

    def _stop_translate(self):
        if self._stop_event is not None:
            self._stop_event.set()
            self._log("translate", "已请求停止：等待正在进行的批次结束…")
            self.status_var.set("正在停止翻译…")

    def _on_translate_event(self, ev: dict):
        t = ev.get("type")
        if t == "start":
            self._log("translate", f"本次待译 {ev.get('pending')} 条（项目共 {ev.get('total')} 条）")
        elif t == "batches":
            total = max(1, int(ev.get("batches") or 1))
            self.pb.configure(maximum=total)
            self.progress_var.set(0)
            self.var_progress_text.set(f"共 {total} 批，工作项 {ev.get('work')}，复用 {ev.get('reused')}，并发 {ev.get('workers')}")
            self._log("translate", f"分批：{total} 批，工作项 {ev.get('work')}，复用 {ev.get('reused')}，并发 {ev.get('workers')}")
        elif t == "batch":
            done, total = ev.get("done", 0), ev.get("total", 1)
            self.progress_var.set(done)
            self.var_progress_text.set(f"{done}/{total} 批　本批 ok={ev.get('batch_ok', 0)} fail={ev.get('batch_fail', 0)}　累计 ok={ev.get('ok', 0)} failed={ev.get('failed', 0)}")
            self._log("translate", f"{done}/{total} 批 | 本批 ok={ev.get('batch_ok', 0)} fail={ev.get('batch_fail', 0)} | 累计 ok={ev.get('ok', 0)} fail={ev.get('failed', 0)}")
            self._update_stats()
        elif t == "progress":
            if ev.get("note"):
                self._log("translate", f"{ev.get('note')}：{ev.get('done')}/{ev.get('total')}")
        elif t == "glossary":
            self._log("translate", f"自动向术语表补充 {ev.get('added')} 条")
        # done 事件由 _on_translate_done 统一处理

    def _on_translate_done(self, res: dict):
        self._translating = False
        self.btn_trans_stop.configure(state="disabled")
        res = res or {}
        fatal = res.get("fatal_error") or ""
        line = (f"完成：本次待译 {res.get('pending', '?')}，成功 {res.get('ok', '?')}，失败 {res.get('failed', '?')}，"
                f"复用 {res.get('reused', '?')}，取消 {bool(res.get('cancelled'))}，批数 {res.get('batches', '?')}")
        self._log("translate", line)
        self.var_progress_text.set(("已停止（取消）　" if res.get("cancelled") else "已完成　") + line)
        self._update_stats()
        self._refresh_review()
        if fatal:
            self._log("translate", f"致命错误：{fatal}")
            messagebox.showerror("翻译中断", f"发生致命错误（如 API 鉴权/Key/模型名问题）：\n{fatal[:800]}")
        else:
            messagebox.showinfo("翻译完成", line)
        self.status_var.set("翻译结束")

    # ================================================================== tab 4: review & QA

    def _build_review_tab(self):
        tab = self.tab_review
        top = ttk.Frame(tab)
        top.pack(fill="x")
        b_qa = ttk.Button(top, text="运行 QA 质量检查", command=self._run_qa)
        b_qa.pack(side="left")
        b_csv = ttk.Button(top, text="导出校对用 CSV", command=self._export_csv)
        b_csv.pack(side="left", padx=8)
        ttk.Label(top, text="筛选").pack(side="left", padx=(8, 4))
        self.var_filter = tk.StringVar(value="全部")
        cmb_filter = ttk.Combobox(top, textvariable=self.var_filter, values=["全部", "待翻译", "失败", "已翻译"],
                                  state="readonly", width=8)
        cmb_filter.pack(side="left")
        cmb_filter.bind("<<ComboboxSelected>>", lambda e: self._refresh_review(reset_page=True))
        ttk.Label(top, text="搜索").pack(side="left", padx=(10, 4))
        self.var_search = tk.StringVar()
        ent_search = ttk.Entry(top, textvariable=self.var_search, width=22)
        ent_search.pack(side="left")
        ent_search.bind("<Return>", lambda e: self._refresh_review(reset_page=True))
        b_find = ttk.Button(top, text="筛选", command=lambda: self._refresh_review(reset_page=True))
        b_find.pack(side="left", padx=6)
        self._busy_buttons += [b_qa, b_csv]

        mid = ttk.Frame(tab)
        mid.pack(fill="both", expand=True, pady=(8, 0))
        self.tree_review = ttk.Treeview(mid, columns=("seq", "file", "kind", "status", "source", "translation"),
                                        show="headings", height=14, selectmode="browse")
        for col, text, width in [("seq", "#", 48), ("file", "文件", 150), ("kind", "类型", 110),
                                 ("status", "状态", 80), ("source", "原文（日）", 280), ("translation", "译文（中）", 300)]:
            self.tree_review.heading(col, text=text)
            self.tree_review.column(col, width=width, anchor="w")
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.tree_review.yview)
        self.tree_review.configure(yscrollcommand=sb.set)
        self.tree_review.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tree_review.bind("<<TreeviewSelect>>", self._on_review_select)

        pager = ttk.Frame(tab)
        pager.pack(fill="x", pady=(4, 0))
        b_prev = ttk.Button(pager, text="← 上一页", command=lambda: self._review_page_delta(-1))
        b_prev.pack(side="left")
        b_next = ttk.Button(pager, text="下一页 →", command=lambda: self._review_page_delta(1))
        b_next.pack(side="left", padx=6)
        self.lbl_review_page = ttk.Label(pager, text="")
        self.lbl_review_page.pack(side="left", padx=8)

        edit = ttk.LabelFrame(tab, text="编辑所选条目", padding=6)
        edit.pack(fill="x", pady=(6, 0))
        left = ttk.Frame(edit)
        left.pack(side="left", fill="both", expand=True)
        ttk.Label(left, text="原文（只读）").pack(anchor="w")
        f1, self.txt_rev_src = self._make_text(left, height=4, width=50)
        f1.pack(fill="x")
        self.txt_rev_src.configure(state="disabled")
        right = ttk.Frame(edit)
        right.pack(side="left", fill="both", expand=True, padx=(8, 0))
        ttk.Label(right, text="译文（可修改，支持换行）").pack(anchor="w")
        f2, self.txt_rev_tr = self._make_text(right, height=4, width=50)
        f2.pack(fill="x")
        btns = ttk.Frame(right)
        btns.pack(fill="x", pady=(4, 0))
        b_save_tr = ttk.Button(btns, text="保存译文（标记为人工校对）", command=self._save_review_translation)
        b_save_tr.pack(side="left")
        b_clear_tr = ttk.Button(btns, text="清空译文", command=self._clear_review_translation)
        b_clear_tr.pack(side="left", padx=8)

        qa_box = ttk.LabelFrame(tab, text="QA 报告", padding=6)
        qa_box.pack(fill="both", expand=True, pady=(6, 0))
        self.lbl_qa_summary = ttk.Label(qa_box, text="尚未运行 QA")
        self.lbl_qa_summary.pack(anchor="w")
        q_inner, self.txt_qa = self._make_text(qa_box, height=8)
        q_inner.pack(fill="both", expand=True, pady=(4, 0))
        self.txt_qa.configure(state="disabled")

    def _review_status_of(self, u: dict) -> str:
        e = self.project.store.get(u["id"])
        if active_entry(e, u):
            return e.get("status") or "translated"
        if isinstance(e, dict) and e.get("status") == "failed":
            return "failed"
        return "missing"

    def _refresh_review(self, reset_page: bool = False, keep_uid: str | None = None):
        p = self.project
        if not p or not hasattr(self, "tree_review"):
            return
        if reset_page:
            self.review_page = 0
        flt = self.var_filter.get() if hasattr(self, "var_filter") else "全部"
        q = (self.var_search.get() or "").strip().lower() if hasattr(self, "var_search") else ""
        rows = []
        for u in p.units:
            st = self._review_status_of(u)
            if flt == "待翻译" and st != "missing":
                continue
            if flt == "失败" and st != "failed":
                continue
            if flt == "已翻译" and st not in ("machine", "manual", "reused", "refined"):
                continue
            if q:
                tr = (p.store.get(u["id"]) or {}).get("translation") or ""
                blob = f"{u.get('source','')}\n{tr}\n{u.get('kind','')}\n{u.get('file','')}".lower()
                if q not in blob:
                    continue
            rows.append(u)
        self.review_filtered = rows
        pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
        self.review_page = min(max(0, self.review_page), pages - 1)
        start = self.review_page * PAGE_SIZE
        end = min(len(rows), start + PAGE_SIZE)
        self.tree_review.delete(*self.tree_review.get_children())
        status_text = {"manual": "人工", "machine": "机翻", "reused": "复用", "refined": "润色", "failed": "失败", "missing": "未译"}
        for idx in range(start, end):
            u = rows[idx]
            st = self._review_status_of(u)
            tr = (p.store.get(u["id"]) or {}).get("translation") or ""
            err = (p.store.get(u["id"]) or {}).get("error") or ""
            short_file = u.get("file", "").split("/")[-1]
            src_short = (u.get("source") or "").replace("\n", " ⏎ ")[:90]
            tr_short = (tr or ("错误: " + err if st == "failed" else "")).replace("\n", " ⏎ ")[:110]
            self.tree_review.insert("", "end", iid=str(idx),
                                    values=(idx + 1, short_file, u.get("kind", ""), status_text.get(st, st), src_short, tr_short))
        self.lbl_review_page.configure(text=f"第 {self.review_page + 1}/{pages} 页　共 {len(rows)} 条　显示 {start + 1}-{end}")
        if keep_uid:
            for idx in range(start, end):
                if rows[idx]["id"] == keep_uid:
                    self.tree_review.selection_set(str(idx))
                    self.tree_review.see(str(idx))
                    break

    def _review_page_delta(self, d: int):
        self.review_page += d
        self._refresh_review()

    def _on_review_select(self, _event=None):
        sel = self.tree_review.selection()
        if not sel:
            return
        try:
            idx = int(sel[0])
        except ValueError:
            return
        if not (0 <= idx < len(self.review_filtered)):
            return
        u = self.review_filtered[idx]
        self.review_uid = u["id"]
        self._set_text(self.txt_rev_src, u.get("source") or "", readonly=True)
        e = self.project.store.get(u["id"]) or {}
        self._set_text(self.txt_rev_tr, e.get("translation") or "", readonly=False)

    def _save_review_translation(self):
        p = self.project
        if not p or not self.review_uid:
            messagebox.showinfo("提示", "请先在列表中选择一个条目。")
            return
        text = self._get_text(self.txt_rev_tr)
        if not text.strip():
            messagebox.showinfo("提示", "译文为空。如需删除译文请使用「清空译文」。")
            return
        u = next((x for x in p.units if x["id"] == self.review_uid), None)
        if u is None:
            return
        # 校验占位符（只提示，不强制阻止保存）
        from .translator import validate_translation
        ok, reason = validate_translation(u.get("source") or "", text)
        if not ok and not messagebox.askyesno("质检提醒", f"该译文存在格式问题：{reason}\n仍然保存吗？"):
            return
        uid = self.review_uid
        p.set_translation(uid, text, status="manual")
        self._update_stats()
        self._refresh_review(keep_uid=uid)

    def _clear_review_translation(self):
        p = self.project
        if not p or not self.review_uid:
            return
        if not messagebox.askyesno("确认", "清空该条目的译文？"):
            return
        uid = self.review_uid
        p.set_translation(uid, "", status="manual")
        self._update_stats()
        self._refresh_review(keep_uid=uid)

    def _run_qa(self):
        p = self.project
        if not p:
            return
        self.status_var.set("正在运行 QA…")
        self.lbl_qa_summary.configure(text="QA 运行中…")
        self._run_bg("qa", p.run_qa)

    def _on_qa_done(self, rep: dict):
        s = rep.get("summary") or {}
        self.lbl_qa_summary.configure(
            text=f"QA 完成：错误 {s.get('errors', 0)}　警告 {s.get('warnings', 0)}　提示 {s.get('infos', 0)}　"
                 f"未译 {s.get('missing', 0)}　失败 {s.get('failed', 0)}　已有译文 {s.get('translated', 0)} / {s.get('total', 0)}")
        self._set_text(self.txt_qa, qa_mod.format_qa_report(rep, max_lines=600), readonly=True)
        self.status_var.set("QA 完成")

    def _export_csv(self):
        p = self.project
        if not p:
            return
        try:
            path = p.export_units_for_review()
        except Exception as e:
            messagebox.showerror("导出失败", str(e))
            return
        messagebox.showinfo("已导出", f"校对 CSV 已导出：\n{path}")

    # ================================================================== tab 5: patch

    def _build_patch_tab(self):
        tab = self.tab_patch
        info = ttk.LabelFrame(tab, text="汉化补丁（独立 ZIP：解压后双击 apply_patch.bat 即可应用到游戏；自带备份与还原脚本）", padding=8)
        info.pack(fill="x")
        self.lbl_patch_info = ttk.Label(info, text="尚无补丁", justify="left")
        self.lbl_patch_info.pack(anchor="w")

        btns = ttk.Frame(tab)
        btns.pack(fill="x", pady=(8, 0))
        b_build = ttk.Button(btns, text="生成汉化补丁 ZIP", command=self._build_patch)
        b_build.pack(side="left")
        b_apply = ttk.Button(btns, text="选择补丁并应用到游戏…", command=self._apply_patch)
        b_apply.pack(side="left", padx=8)
        b_view = ttk.Button(btns, text="查看备份", command=self._show_backups)
        b_view.pack(side="left", padx=8)
        ttk.Label(btns, text="还原备份").pack(side="left", padx=(12, 4))
        self.var_backup = tk.StringVar()
        self.cmb_backup = ttk.Combobox(btns, textvariable=self.var_backup, state="readonly", width=46)
        self.cmb_backup.pack(side="left")
        b_restore = ttk.Button(btns, text="还原所选备份", command=self._restore_backup)
        b_restore.pack(side="left", padx=8)
        self._busy_buttons += [b_build, b_apply, b_view, self.cmb_backup, b_restore]

        tips = ttk.LabelFrame(tab, text="说明", padding=8)
        tips.pack(fill="x", pady=(8, 0))
        ttk.Label(tips, justify="left", text=(
            "· 补丁只包含已经完成（机翻/人工校对/复用）的条目；失败的条目不会写入。\n"
            "· 补丁 ZIP 内包含 files/（覆盖文件）、patch_info.json（SHA256 校验）、apply_patch.bat / restore_patch.bat 与 README。\n"
            "· 应用补丁前会校验游戏文件是否为同一版本（原始 SHA256 匹配），并把原文件备份到游戏目录 _jgl_backup/；应用失败会自动回滚。\n"
            "· 在其他电脑/存档上使用：把补丁 ZIP 解压后运行其中脚本即可，按提示选择游戏根目录。\n"
            "· 建议先在副本游戏目录或先做好整个游戏目录的备份上验证补丁。"
        )).pack(anchor="w")

        logfrm, self.txt_patch_log = self._make_log_box(tab, "补丁", height=14)
        logfrm.pack(fill="both", expand=True, pady=(8, 0))

    def _refresh_backup_combo(self):
        p = self.project
        if not p:
            return
        try:
            backups = patch_mod.list_backups(p.game_dir)
        except Exception:
            backups = []
        vals = []
        self.backup_map = {}
        for b in backups:
            label = f"{b['name']}  ({b['time']})  {b['files']} 个文件"
            vals.append(label)
            self.backup_map[label] = b["name"]
        self.cmb_backup["values"] = vals
        if vals:
            self.cmb_backup.current(0)
        else:
            self.var_backup.set("")
        last = p.meta.get("last_patch") or ""
        if last and os.path.isfile(last):
            self.lbl_patch_info.configure(
                text=f"上次补丁：{last}\n生成时间：{p.meta.get('last_patch_time') or ''}　备份数：{len(backups)}")
        else:
            self.lbl_patch_info.configure(text=f"尚无补丁　备份数：{len(backups)}")

    def _build_patch(self):
        p = self.project
        if p is None:
            return
        if self._busy > 0:
            messagebox.showinfo("提示", "当前有任务在运行，请稍候。")
            return
        self._log("patch", "开始生成补丁…", clear=True)

        def emit(ev):
            try:
                if ev.get("message"):
                    self.queue.put(("log", "patch", str(ev["message"])))
            except Exception:
                pass

        self._run_bg("build", lambda: patch_mod.build_patch(p, on_event=emit), on_done=self._on_build_done)

    def _on_build_done(self, path: str):
        self._log("patch", f"补丁已生成：{path}")
        self._refresh_backup_combo()
        if self.project:
            self.lbl_patch_info.configure(text=f"上次补丁：{path}")
        messagebox.showinfo("补丁已生成", f"汉化补丁 ZIP 已生成：\n{path}\n\n可先解压并双击 apply_patch.bat 应用到游戏；脚本会自动备份。")

    def _apply_patch(self):
        p = self.project
        if p is None:
            return
        if self._busy > 0:
            messagebox.showinfo("提示", "当前有任务在运行，请稍候。")
            return
        exp_dir = p.exports_dir
        init = exp_dir if os.path.isdir(exp_dir) else p.root
        zp = filedialog.askopenfilename(title="选择汉化补丁 ZIP", initialdir=init,
                                        filetypes=[("汉化补丁 ZIP", "*.zip"), ("所有文件", "*.*")])
        if not zp:
            return
        if not messagebox.askyesno("确认应用补丁",
                                   f"将把补丁写入游戏目录：\n{p.game_dir}\n\n补丁会先校验原始文件并把原文件备份到 _jgl_backup/，是否继续？"):
            return

        def emit(ev):
            try:
                if ev.get("message"):
                    self.queue.put(("log", "patch", str(ev["message"])))
            except Exception:
                pass

        self._log("patch", f"应用补丁：{zp}", clear=True)
        self._run_bg("apply", lambda: patch_mod.apply_patch(p, zp, force=False, on_event=emit), on_done=self._on_apply_done)

    def _on_apply_done(self, res: dict):
        line = f"补丁已应用：写入 {res.get('applied', 0)} 个文件，跳过 {res.get('skipped', 0)} 个，备份目录 {res.get('backup_dir') or '（无需备份）'}"
        self._log("patch", line)
        self._refresh_backup_combo()
        messagebox.showinfo("已完成", line + "\n\n现在可以启动游戏验证效果；如需还原，可在本页「还原所选备份」。")

    def _show_backups(self):
        p = self.project
        if not p:
            return
        backups = patch_mod.list_backups(p.game_dir)
        if not backups:
            messagebox.showinfo("备份", "游戏目录中还没有本工具创建的备份。")
            return
        lines = [f"{b['name']}  {b['time']}  {b['files']} 个文件" for b in backups[:30]]
        messagebox.showinfo("备份列表（最新在前）", "\n".join(lines))

    def _restore_backup(self):
        p = self.project
        if p is None:
            return
        if self._busy > 0:
            messagebox.showinfo("提示", "当前有任务在运行，请稍候。")
            return
        label = self.var_backup.get().strip()
        name = self.backup_map.get(label) or None
        if not name:
            backups = patch_mod.list_backups(p.game_dir)
            if not backups:
                messagebox.showinfo("备份", "游戏目录中还没有本工具创建的备份。")
                return
            name = backups[0]["name"]
        if not messagebox.askyesno("确认还原", f"将用备份「{name}」还原游戏文件，是否继续？"):
            return

        def emit(ev):
            try:
                if ev.get("message"):
                    self.queue.put(("log", "patch", str(ev["message"])))
            except Exception:
                pass

        self._log("patch", f"还原备份：{name}", clear=True)
        self._run_bg("restore", lambda: patch_mod.restore_backup(p.game_dir, name, on_event=emit), on_done=self._on_restore_done)

    def _on_restore_done(self, res: dict):
        line = f"已还原 {res.get('restored', 0)} 个文件（备份：{res.get('backup')}）"
        self._log("patch", line)
        self._refresh_backup_combo()
        messagebox.showinfo("还原完成", line)

    # ================================================================== background & queue

    def _run_bg(self, tag: str, fn, on_done=None):
        self._busy += 1
        self._sync_busy()
        if on_done is not None:
            self._done_cbs[tag] = on_done

        def target():
            try:
                res = fn()
                self.queue.put(("done", tag, res))
            except Exception:
                self.queue.put(("error", tag, traceback.format_exc()))

        threading.Thread(target=target, daemon=True, name=f"jgl-bg-{tag}").start()

    def _sync_busy(self):
        state = "disabled" if self._busy > 0 else "normal"
        for w in self._busy_buttons:
            try:
                if w is self.cmb_project:
                    w.configure(state="disabled" if self._busy > 0 else "readonly")
                else:
                    w.configure(state=state)
            except Exception:
                pass

    def _poll_queue(self):
        try:
            while True:
                item = self.queue.get_nowait()
                kind = item[0]
                if kind == "log":
                    self._log(item[1], item[2])
                elif kind == "tevent":
                    self._on_translate_event(item[1])
                elif kind == "done":
                    tag, res = item[1], item[2]
                    self._busy = max(0, self._busy - 1)
                    self._sync_busy()
                    cb = self._done_cbs.pop(tag, None)
                    try:
                        if cb is not None:
                            cb(res)
                    except Exception:
                        traceback.print_exc()
                        messagebox.showerror("界面错误", traceback.format_exc()[-1200:])
                elif kind == "error":
                    tag, tb = item[1], item[2]
                    self._busy = max(0, self._busy - 1)
                    self._sync_busy()
                    self._done_cbs.pop(tag, None)
                    tail = tb.strip().splitlines()[-1] if tb.strip() else "未知错误"
                    if tag == "translate":
                        self._translating = False
                        self.btn_trans_stop.configure(state="disabled")
                        self.var_progress_text.set("翻译出错：" + tail[:200])
                        self._log("translate", f"错误：{tail[:300]}")
                        messagebox.showerror("翻译出错", tail[:800])
                    elif tag == "test":
                        self._log("project", f"连接测试失败：{tail[:200]}")
                        messagebox.showerror("连接失败", tail[:800])
                    elif tag == "create":
                        self._log("project", f"新建项目失败：{tail[:300]}")
                        messagebox.showerror("新建项目失败", tail[:1000])
                    elif tag in ("build", "apply", "restore"):
                        self._log("patch", f"操作失败：{tail[:300]}")
                        messagebox.showerror("补丁操作失败", tail[:1200])
                    elif tag == "qa":
                        self.status_var.set("QA 失败")
                        self.lbl_qa_summary.configure(text="QA 失败：" + tail[:200])
                        messagebox.showerror("QA 失败", tail[:800])
                    else:
                        messagebox.showerror("操作失败", tail[:800])
        except queue.Empty:
            pass
        self.root.after(80, self._poll_queue)


def main(argv: list[str] | None = None):
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    initial_game = argv[0] if argv else None
    root = tk.Tk()
    app = App(root, initial_game=initial_game)
    root.mainloop()


if __name__ == "__main__":
    main()
