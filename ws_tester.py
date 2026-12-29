"""
WebSocket 批量发包 GUI 工具
============================
- 第 1 框：粘贴 WSS 握手 HTTP 请求（GET /xxx HTTP/1.1 + headers）
- 第 2~N 框：粘贴 WS 消息体，上方输入框指定发送次数
- 支持 3~6 个文本框，可动态增删
- 智能识别消息格式：JSON / Hex / 纯文本
- 可选上游代理（兼容你现有的 mitmproxy_B:9999 链路）

依赖：
    pip install websocket-client

运行：
    python ws_tester.py
"""

import json
import os
import re
import sys
import time
import threading
from datetime import datetime
from urllib.parse import urlparse

import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox

try:
    import websocket
except ImportError:
    print("缺少依赖，请先执行：  pip install websocket-client", file=sys.stderr)
    raise


MIN_BOXES = 2          # 至少 1 握手 + 1 消息
MAX_BOXES = 6
DEFAULT_BOXES = 3

# 文本框高度：普通 / 展开
TEXT_HEIGHT_NORMAL   = 6
TEXT_HEIGHT_EXPANDED = 28

# ============================================================
# 字体配置 - 默认值（可在"配置 → 字体设置"里调整并持久化）
# ============================================================
DEFAULT_FONTS = {
    'ui_family':   'Microsoft YaHei UI',
    'mono_family': 'Consolas',
    'ui_size':     14,        # 普通 UI 文字
    'label_size':  14,        # Label / LabelFrame 标题
    'btn_size':    14,        # 按钮
    'mono_size':   15,        # 文本框等宽字体（粘 JSON / hex）
    'log_size':    14,        # 日志区
    'log_position':    'right',  # 日志面板位置：'right' 或 'bottom'
    'window_geometry': '',       # 保存的窗口尺寸+位置，空=使用默认
    'sash_pos':        -1,       # 保存的分隔条位置，-1=自动按比例
}

# 配置文件位置（和脚本同目录）
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ws_tester_config.json')


def load_config():
    cfg = dict(DEFAULT_FONTS)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                cfg.update(json.load(f))
        except Exception:
            pass
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[!] 保存配置失败: {e}", file=sys.stderr)


# ============================================================
# 主应用
# ============================================================
class WSTesterApp:
    def __init__(self, root):
        self.root = root
        self.root.title("WS 批量发包工具")
        self.root.minsize(900, 700)

        self.cfg = load_config()
        self.style = ttk.Style(root)
        self._apply_fonts()

        # 恢复上次保存的窗口尺寸/位置
        geo = self.cfg.get('window_geometry', '')
        if geo:
            try:
                self.root.geometry(geo)
            except Exception:
                self.root.geometry("1380x1050")
        else:
            self.root.geometry("1380x1050")

        self.boxes = []        # 每个 box = {'frame', 'count_var', 'text', 'fmt_label'}
        self.ws = None
        self.send_thread = None
        self.stop_recv = None
        self._active_stop_events = []   # 并发模式下每个连接的 stop event
        self._running_lock = threading.Lock()
        self._running_count = 0

        self._build_menubar()
        self._build_top()
        self._build_body()

        # 默认 3 框
        for _ in range(DEFAULT_BOXES):
            self._add_box()

        # 关闭窗口时停掉后台线程
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------ 字体应用 ------------------------------
    def _font(self, kind):
        """根据 kind 返回字体元组：ui / label / btn / mono / log"""
        c = self.cfg
        if kind == 'ui':    return (c['ui_family'], c['ui_size'])
        if kind == 'label': return (c['ui_family'], c['label_size'], 'bold')
        if kind == 'btn':   return (c['ui_family'], c['btn_size'], 'bold')
        if kind == 'mono':  return (c['mono_family'], c['mono_size'])
        if kind == 'log':   return (c['mono_family'], c['log_size'])
        return (c['ui_family'], c['ui_size'])

    def _apply_fonts(self):
        """把当前 self.cfg 应用到所有 ttk 控件 + 已存在的 Text 控件"""
        s = self.style
        s.configure('.',                     font=self._font('ui'))
        s.configure('TButton',               font=self._font('btn'), padding=(12, 8))
        s.configure('TLabel',                font=self._font('ui'))
        s.configure('TEntry',                font=self._font('ui'))
        s.configure('TSpinbox',              font=self._font('ui'))
        s.configure('TLabelframe.Label',     font=self._font('label'))
        s.configure('TMenubutton',           font=self._font('ui'))
        s.configure('TCheckbutton',          font=self._font('ui'))

        # 已构建的文本框 / 日志区也即时刷新
        if hasattr(self, 'log_text'):
            self.log_text.configure(font=self._font('log'))
        if hasattr(self, 'boxes'):
            for b in self.boxes:
                if b.get('text') is not None:
                    b['text'].configure(font=self._font('mono'))

    # ------------------------------ 菜单栏 ------------------------------
    def _build_menubar(self):
        menubar = tk.Menu(self.root, font=self._font('ui'))
        self.root.config(menu=menubar)

        # 配置菜单
        cfg_menu = tk.Menu(menubar, tearoff=0, font=self._font('ui'))
        menubar.add_cascade(label="配置", menu=cfg_menu)
        cfg_menu.add_command(label="字体设置...", command=self._open_font_settings)
        cfg_menu.add_separator()
        cfg_menu.add_command(label="字体大小 +2", command=lambda: self._bump_font(+2))
        cfg_menu.add_command(label="字体大小 -2", command=lambda: self._bump_font(-2))
        cfg_menu.add_separator()
        cfg_menu.add_command(label="恢复默认", command=self._reset_font)
        cfg_menu.add_separator()
        pos_menu = tk.Menu(cfg_menu, tearoff=0, font=self._font('ui'))
        cfg_menu.add_cascade(label="日志面板位置", menu=pos_menu)
        pos_menu.add_command(label="▶ 右侧（默认）", command=lambda: self._switch_log_position('right'))
        pos_menu.add_command(label="▼ 底部", command=lambda: self._switch_log_position('bottom'))
        cfg_menu.add_separator()
        cfg_menu.add_command(label="💾 保存当前布局", command=self._save_layout)
        cfg_menu.add_command(label="↺ 重置布局", command=self._reset_layout)

        # 帮助菜单
        help_menu = tk.Menu(menubar, tearoff=0, font=self._font('ui'))
        menubar.add_cascade(label="帮助", menu=help_menu)
        help_menu.add_command(label="使用说明", command=self._show_help)
        help_menu.add_command(label="关于", command=self._show_about)

    def _bump_font(self, delta):
        """所有字号同步 +/- delta，下限 8，上限 32"""
        for key in ('ui_size', 'label_size', 'btn_size', 'mono_size', 'log_size'):
            self.cfg[key] = max(8, min(32, self.cfg[key] + delta))
        self._apply_fonts()
        save_config(self.cfg)

    def _reset_font(self):
        self.cfg.update(DEFAULT_FONTS)
        self._apply_fonts()
        save_config(self.cfg)
        messagebox.showinfo("已恢复", "字体已恢复默认")

    def _open_font_settings(self):
        FontSettingsDialog(self.root, self.cfg, on_apply=self._on_cfg_apply)

    def _on_cfg_apply(self, new_cfg):
        self.cfg.update(new_cfg)
        self._apply_fonts()
        save_config(self.cfg)

    def _show_help(self):
        messagebox.showinfo(
            "使用说明",
            "1. 第 1 框：粘贴 WSS 握手 HTTP 请求（GET /xxx HTTP/1.1 + headers）\n"
            "2. 第 2~N 框：粘贴 WS 消息体，上方『发送次数』指定发多少次\n"
            "3. 智能识别格式：JSON / Hex / 纯文本\n"
            "4. 走 mitmproxy_B 转换时：在上游代理填 http://127.0.0.1:9999\n"
            "5. 直连时：上游代理留空，消息体用 hex\n\n"
            "字体设置：菜单 → 配置 → 字体设置..."
        )

    def _show_about(self):
        messagebox.showinfo(
            "关于",
            "WS 批量发包工具\n\n"
            "用于快速发起 WebSocket 连接并按指定次数批量发送消息。\n"
            "适用于 PB 协议的渗透测试 / 压力测试场景。"
        )

    # ------------------------------ UI 构建 ------------------------------
    def _build_top(self):
        # ── 第一行：框管理 + 状态 + 发送按钮 ──
        row1 = ttk.Frame(self.root, padding=(12, 10, 12, 6))
        row1.pack(fill='x')

        ttk.Button(row1, text="+ 加框", command=self._add_box, width=8).pack(side='left', padx=4)
        ttk.Button(row1, text="- 减框", command=self._remove_box, width=8).pack(side='left', padx=4)
        ttk.Button(row1, text="清日志", command=self._clear_log, width=8).pack(side='left', padx=4)

        self.send_btn = ttk.Button(row1, text="▶ 发送", command=self._on_send_click)
        self.send_btn.pack(side='right', padx=8)

        self.status_label = ttk.Label(row1, text="就绪")
        self.status_label.pack(side='right', padx=12)

        # ── 分隔线 ──
        ttk.Separator(self.root, orient='horizontal').pack(fill='x', padx=12)

        # ── 第二行：上游代理设置 ──
        row2 = ttk.Frame(self.root, padding=(12, 6, 12, 10))
        row2.pack(fill='x')

        ttk.Label(row2, text="上游代理(可选):").pack(side='left')
        self.proxy_var = tk.StringVar(value="")
        self.proxy_entry = ttk.Entry(row2, textvariable=self.proxy_var,
                                     width=32, font=self._font('ui'))
        self.proxy_entry.pack(side='left', padx=8, fill='x', expand=True)
        ttk.Label(row2, text="格式 http://host:port",
                  foreground='gray').pack(side='left', padx=4)

        # ── 分隔线 ──
        ttk.Separator(self.root, orient='horizontal').pack(fill='x', padx=12)

        # ── 第三行：并发设置 ──
        row3 = ttk.Frame(self.root, padding=(12, 6, 12, 8))
        row3.pack(fill='x')

        self.concurrent_var = tk.BooleanVar(value=False)
        cb = ttk.Checkbutton(row3, text="并发", variable=self.concurrent_var,
                             command=self._on_concurrent_toggle)
        cb.pack(side='left')

        ttk.Label(row3, text="连接数:").pack(side='left', padx=(12, 4))
        self.concurrent_count_var = tk.StringVar(value='10')
        self.concurrent_spin = ttk.Spinbox(
            row3, from_=2, to=500, width=6,
            textvariable=self.concurrent_count_var, font=self._font('ui'))
        self.concurrent_spin.pack(side='left')
        self.concurrent_spin.config(state='disabled')

        ttk.Label(row3, text="个 WS 同时握手，每个连接按次数独立发送",
                  foreground='gray').pack(side='left', padx=8)

    # ------------------------------ 主体布局 ------------------------------
    def _build_body(self):
        """用 PanedWindow 把消息框区（左/上）和日志区（右/下）组合起来"""
        log_pos = self.cfg.get('log_position', 'right')
        orient = tk.HORIZONTAL if log_pos == 'right' else tk.VERTICAL

        ttk.Separator(self.root, orient='horizontal').pack(fill='x', padx=12)

        self.paned = tk.PanedWindow(self.root, orient=orient,
                                    sashwidth=6, sashpad=2,
                                    bg='#b0b0b0', relief='flat')
        self.paned.pack(fill='both', expand=True, padx=6, pady=(30, 6))

        # 消息框面板（左/上）
        self.boxes_outer = ttk.LabelFrame(
            self.paned, text="文本框 (#1 = 握手；#2+ = 消息)", padding=4)
        self._build_boxes_area(self.boxes_outer)
        self.paned.add(self.boxes_outer, stretch='always',
                       minsize=400 if log_pos == 'right' else 300)

        # 日志面板（右/下）
        self.log_outer = ttk.LabelFrame(
            self.paned, text="日志  (Ctrl+F 搜索)", padding=4)
        self._build_log(self.log_outer)
        self.paned.add(self.log_outer, stretch='always',
                       minsize=260 if log_pos == 'right' else 150)

        # 等窗口完成布局后再设置分隔条位置
        self.root.after(150, self._set_initial_sash)

    def _set_initial_sash(self):
        try:
            saved = self.cfg.get('sash_pos', -1)
            is_right = self.cfg.get('log_position', 'right') == 'right'
            if isinstance(saved, (int, float)) and saved > 0:
                # 恢复上次保存的位置
                if is_right:
                    self.paned.sash_place(0, int(saved), 0)
                else:
                    self.paned.sash_place(0, 0, int(saved))
            else:
                # 按默认比例放置
                if is_right:
                    w = self.paned.winfo_width()
                    if w > 10:
                        self.paned.sash_place(0, int(w * 0.62), 0)
                else:
                    h = self.paned.winfo_height()
                    if h > 10:
                        self.paned.sash_place(0, 0, int(h * 0.58))
        except Exception:
            pass

    def _build_boxes_area(self, parent):
        canvas = tk.Canvas(parent, height=540, highlightthickness=0)
        scrollbar = ttk.Scrollbar(parent, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)

        self.boxes_frame = ttk.Frame(canvas)
        self._canvas = canvas
        canvas_window = canvas.create_window((0, 0), window=self.boxes_frame, anchor='nw')

        def _on_frame_configure(event):
            canvas.configure(scrollregion=canvas.bbox('all'))
        self.boxes_frame.bind('<Configure>', _on_frame_configure)

        def _on_canvas_configure(event):
            canvas.itemconfig(canvas_window, width=event.width)
        canvas.bind('<Configure>', _on_canvas_configure)

        canvas.pack(side='left', fill='both', expand=True)
        scrollbar.pack(side='right', fill='y')

        # 鼠标滚轮（仅鼠标悬停在 canvas 上时生效，不影响日志区滚动）
        def _on_mousewheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), 'units')
        canvas.bind('<Enter>', lambda e: canvas.bind_all('<MouseWheel>', _on_mousewheel))
        canvas.bind('<Leave>', lambda e: canvas.unbind_all('<MouseWheel>'))

    def _build_log(self, parent):
        # ── 搜索栏（默认隐藏，Ctrl+F 唤出） ──────────────────────
        self.find_bar = ttk.Frame(parent)
        # 默认不 pack
        self.find_var = tk.StringVar()
        self.find_case_var = tk.BooleanVar(value=False)

        ttk.Label(self.find_bar, text="搜索:").pack(side='left', padx=(0, 4))
        self.find_entry = ttk.Entry(self.find_bar, textvariable=self.find_var,
                                    width=30, font=self._font('ui'))
        self.find_entry.pack(side='left', padx=2)
        ttk.Button(self.find_bar, text="◀ 上一个",
                   command=lambda: self._find(-1), width=10).pack(side='left', padx=2)
        ttk.Button(self.find_bar, text="下一个 ▶",
                   command=lambda: self._find(+1), width=10).pack(side='left', padx=2)
        ttk.Checkbutton(self.find_bar, text="区分大小写",
                        variable=self.find_case_var,
                        command=self._refresh_find_highlights).pack(side='left', padx=6)
        self.find_status = ttk.Label(self.find_bar, text="", foreground='#666')
        self.find_status.pack(side='left', padx=8)
        ttk.Button(self.find_bar, text="✕ 关闭",
                   command=self._hide_find, width=8).pack(side='right', padx=2)

        # 实时高亮（输入变化触发）
        self.find_var.trace_add('write', lambda *a: self._refresh_find_highlights())

        # 快捷键
        self.find_entry.bind('<Return>',       lambda e: self._find(+1))
        self.find_entry.bind('<Shift-Return>', lambda e: self._find(-1))
        self.find_entry.bind('<Escape>',       lambda e: self._hide_find())

        # ── 日志文本框 ─────────────────────────────────────
        self.log_text = scrolledtext.ScrolledText(
            parent, height=12, wrap='word', font=self._font('log'))
        self.log_text.pack(fill='both', expand=True)

        # 颜色 tag
        self.log_text.tag_config('info', foreground='#0a6e3a')
        self.log_text.tag_config('send', foreground='#0050b0')
        self.log_text.tag_config('recv', foreground='#9b2d8a')
        self.log_text.tag_config('err',  foreground='#c0392b')
        self.log_text.tag_config('dim',  foreground='#888888')
        # 搜索高亮：所有匹配淡黄、当前匹配橙色
        self.log_text.tag_config('match', background='#fff3a3')
        self.log_text.tag_config('match_current', background='#ff9933', foreground='black')

        # 只读：禁止输入但保留选中/复制
        self.log_text.configure(state='disabled', cursor='arrow')

        # Ctrl+F：日志区有焦点时 / 全局都可触发
        self.log_text.bind('<Control-f>', lambda e: self._show_find())
        self.root.bind('<Control-f>',     lambda e: self._show_find())

        # 搜索状态
        self._find_matches = []      # [(start_idx, end_idx), ...]
        self._find_current = -1      # 当前命中下标

    # ------------------------------ 搜索 ------------------------------
    def _show_find(self):
        if not self.find_bar.winfo_ismapped():
            self.find_bar.pack(fill='x', pady=(0, 4), before=self.log_text)
        self.find_entry.focus_set()
        self.find_entry.selection_range(0, 'end')
        # 如果日志区当前有选中文本，自动填进搜索框
        try:
            sel = self.log_text.get('sel.first', 'sel.last')
            if sel and '\n' not in sel and len(sel) < 100:
                self.find_var.set(sel)
                self.find_entry.selection_range(0, 'end')
        except tk.TclError:
            pass
        return 'break'

    def _hide_find(self):
        self.find_bar.pack_forget()
        self.log_text.tag_remove('match', '1.0', 'end')
        self.log_text.tag_remove('match_current', '1.0', 'end')
        self._find_matches = []
        self._find_current = -1
        self.log_text.focus_set()

    def _refresh_find_highlights(self):
        """根据搜索框内容，找出所有匹配并高亮（淡黄）"""
        needle = self.find_var.get()
        self.log_text.tag_remove('match', '1.0', 'end')
        self.log_text.tag_remove('match_current', '1.0', 'end')
        self._find_matches = []
        self._find_current = -1

        if not needle:
            self.find_status.config(text="")
            return

        # 收集所有匹配
        nocase = not self.find_case_var.get()
        pos = '1.0'
        while True:
            pos = self.log_text.search(needle, pos, stopindex='end', nocase=nocase)
            if not pos:
                break
            end = f"{pos}+{len(needle)}c"
            self._find_matches.append((pos, end))
            self.log_text.tag_add('match', pos, end)
            pos = end

        n = len(self._find_matches)
        if n == 0:
            self.find_status.config(text="无匹配", foreground='#c0392b')
        else:
            self.find_status.config(text=f"{n} 个匹配", foreground='#0a6e3a')
            # 自动定位到第一个
            self._find_current = 0
            self._mark_current()

    def _mark_current(self):
        """把当前命中切到橙色并滚动到可见"""
        if not self._find_matches or self._find_current < 0:
            return
        self.log_text.tag_remove('match_current', '1.0', 'end')
        start, end = self._find_matches[self._find_current]
        self.log_text.tag_add('match_current', start, end)
        self.log_text.see(start)
        n = len(self._find_matches)
        self.find_status.config(
            text=f"{self._find_current + 1}/{n}", foreground='#0a6e3a')

    def _find(self, direction):
        """direction = +1 下一个，-1 上一个；不存在则刷新一次重找"""
        if not self._find_matches:
            self._refresh_find_highlights()
            return
        n = len(self._find_matches)
        self._find_current = (self._find_current + direction) % n
        self._mark_current()

    # ------------------------------ Box 增删 ------------------------------
    def _add_box(self):
        idx = len(self.boxes)
        if idx >= MAX_BOXES:
            messagebox.showinfo("已达上限", f"最多 {MAX_BOXES} 个框")
            return

        is_conn = (idx == 0)
        title = f"#{idx + 1}  [握手]" if is_conn else f"#{idx + 1}  [消息]"
        box_frame = ttk.LabelFrame(self.boxes_frame, text=title, padding=6)
        box_frame.pack(fill='x', pady=4, padx=3)

        header = ttk.Frame(box_frame)
        header.pack(fill='x', pady=(0, 4))

        count_var = None
        fmt_label = None
        if is_conn:
            ttk.Label(
                header,
                text="粘贴完整 WSS 握手请求（含 GET 行和 Host / Origin / User-Agent 等头部）",
                foreground='#444').pack(side='left')
        else:
            ttk.Label(header, text="发送次数:").pack(side='left')
            count_var = tk.StringVar(value='1')
            spin = ttk.Spinbox(header, from_=0, to=10000, width=8,
                               textvariable=count_var, font=self._font('ui'))
            spin.pack(side='left', padx=6)
            ttk.Label(header, text="(空数 = 0 = 跳过此框)", foreground='gray').pack(side='left', padx=4)
            fmt_label = ttk.Label(header, text="格式: -", foreground='#888')
            fmt_label.pack(side='right')

        text = scrolledtext.ScrolledText(box_frame, height=TEXT_HEIGHT_NORMAL,
                                         wrap='word', font=self._font('mono'))
        text.pack(fill='x', pady=3)

        # ── 角标放大按钮：贴在 Text 右上角，融入背景 ──
        text_bg = text.cget('background')   # 拿到 Text 当前底色（一般是白色）
        expand_btn = tk.Label(text, text='⛶', bg=text_bg, fg='#aaa',
                              cursor='hand2', font=('Segoe UI Symbol', 24),
                              padx=2, pady=0)
        # x=-22 给 ScrolledText 自带的滚动条让位，避免压到滚动条
        expand_btn.place(relx=1.0, rely=0.0, x=-22, y=2, anchor='ne')

        def _hover_in(e, b=expand_btn):  b.config(fg='#1a73e8')
        def _hover_out(e, b=expand_btn, i=idx):
            b.config(fg='#1a73e8' if self.boxes[i].get('expanded') else '#aaa')

        expand_btn.bind('<Enter>',    _hover_in)
        expand_btn.bind('<Leave>',    _hover_out)
        expand_btn.bind('<Button-1>', lambda e, i=idx: self._toggle_expand(i))

        # 占位提示
        if is_conn:
            placeholder = (
                "示例：\n"
                "GET /wss HTTP/1.1\n"
                "Host: games-wss-test.demo.com\n"
                "Upgrade: websocket\n"
                "Origin: http://downloaded-game\n"
                "User-Agent: Mozilla/5.0 ..."
            )
        else:
            placeholder = (
                "粘贴消息体（自动识别）：\n"
                '  • JSON  形如  {"msg_no":17,"payload":{...}}\n'
                "  • Hex   形如  0a08...  (可带空格)\n"
                "  • 其他文本将按 UTF-8 直接发送"
            )
        text.insert('1.0', placeholder)
        text.tag_add('placeholder', '1.0', 'end')
        text.tag_config('placeholder', foreground='#aaa')

        def _on_focus_in(e, tw=text):
            if 'placeholder' in tw.tag_names('1.0'):
                tw.delete('1.0', 'end')
                tw.tag_remove('placeholder', '1.0', 'end')

        text.bind('<FocusIn>', _on_focus_in)

        # 实时显示格式识别结果（仅 msg 框）
        if not is_conn:
            def _on_text_change(event=None, tw=text, lbl=fmt_label):
                content = tw.get('1.0', 'end').strip()
                if 'placeholder' in tw.tag_names('1.0') or not content:
                    lbl.config(text="格式: -")
                    return
                _, fmt = self._parse_payload(content)
                lbl.config(text=f"格式: {fmt}")
            text.bind('<KeyRelease>', _on_text_change)

        self.boxes.append({
            'frame': box_frame,
            'count_var': count_var,
            'text': text,
            'fmt_label': fmt_label,
            'expand_btn': expand_btn,
            'expanded': False,
        })
        self._update_status()

    def _remove_box(self):
        if len(self.boxes) <= MIN_BOXES:
            messagebox.showinfo("已是下限", f"至少 {MIN_BOXES} 个框")
            return
        last = self.boxes.pop()
        last['frame'].destroy()
        self._update_status()

    def _update_status(self):
        self.status_label.config(text=f"共 {len(self.boxes)} 框")

    # ------------------------------ 放大/收起 ------------------------------
    def _toggle_expand(self, idx):
        """点击某个框的放大角标：展开它，同时收起其它已展开的框（互斥）"""
        if idx < 0 or idx >= len(self.boxes):
            return
        target = self.boxes[idx]
        want_expand = not target['expanded']

        # 先全部收起（角标恢复灰色）
        for b in self.boxes:
            if b['expanded']:
                b['text'].configure(height=TEXT_HEIGHT_NORMAL)
                b['expand_btn'].configure(fg='#aaa')
                b['expanded'] = False

        # 再决定是否把 target 展开（角标变蓝）
        if want_expand:
            target['text'].configure(height=TEXT_HEIGHT_EXPANDED)
            target['expand_btn'].configure(fg='#1a73e8')
            target['expanded'] = True
            self.root.after(50, lambda: self._scroll_to_box(idx))

    def _scroll_to_box(self, idx):
        """把指定 box 滚动到 canvas 可视区顶部"""
        try:
            box = self.boxes[idx]
            self._canvas.update_idletasks()
            # box 在 boxes_frame 内的 y 坐标
            y = box['frame'].winfo_y()
            total = self.boxes_frame.winfo_height()
            if total > 0:
                frac = max(0.0, min(1.0, y / total))
                self._canvas.yview_moveto(frac)
        except Exception:
            pass

    # ------------------------------ 日志 ------------------------------
    def _clear_log(self):
        self.log_text.configure(state='normal')
        self.log_text.delete('1.0', 'end')
        self.log_text.configure(state='disabled')

    def _log(self, msg, tag=None):
        ts = datetime.now().strftime('%H:%M:%S.%f')[:-3]
        self.log_text.configure(state='normal')
        self.log_text.insert('end', f"[{ts}] {msg}\n", tag if tag else '')
        self.log_text.see('end')
        self.log_text.configure(state='disabled')

    def _log_safe(self, msg, tag=None):
        self.root.after(0, lambda m=msg, t=tag: self._log(m, t))

    # ------------------------------ 解析 ------------------------------
    def _parse_handshake(self, raw):
        """解析 HTTP 握手请求 → (url, headers_list)"""
        lines = [ln for ln in raw.strip().splitlines() if ln.strip()]
        if not lines:
            raise ValueError("握手请求为空")

        first = lines[0].split()
        if len(first) < 2 or first[0].upper() != 'GET':
            raise ValueError(f"首行格式错误：{lines[0]}")
        path = first[1]

        headers = {}
        for line in lines[1:]:
            if ':' not in line:
                continue
            k, v = line.split(':', 1)
            headers[k.strip()] = v.strip()

        host = headers.get('Host')
        if not host:
            raise ValueError("缺少 Host 头")

        upgrade = headers.get('Upgrade', '').lower()
        if upgrade != 'websocket':
            raise ValueError(f"Upgrade 头不是 websocket: {upgrade!r}")

        # 端口判断 scheme
        if ':' in host:
            _, port = host.rsplit(':', 1)
            scheme = 'wss' if port in ('443',) else 'ws'
            # 80/8080/8888 等默认明文；用户可手动改
            if port in ('443',):
                scheme = 'wss'
            elif port in ('80', '8080', '8888', '9999'):
                scheme = 'ws'
            else:
                scheme = 'wss'
        else:
            scheme = 'wss'
        url = f"{scheme}://{host}{path}"

        # 过滤掉 websocket-client 会自己生成的握手相关头
        managed = {
            'host', 'upgrade', 'connection',
            'sec-websocket-version', 'sec-websocket-key',
            'sec-websocket-extensions', 'sec-websocket-protocol',
            'content-length',
        }
        custom_headers = [f"{k}: {v}" for k, v in headers.items()
                          if k.lower() not in managed]
        return url, custom_headers

    def _parse_payload(self, raw):
        """返回 (bytes, fmt_name)"""
        text = raw.strip()
        if not text:
            return b'', 'empty'

        # JSON
        if text.startswith('{') or text.startswith('['):
            try:
                import json
                json.loads(text)
                return text.encode('utf-8'), 'JSON'
            except Exception:
                pass  # 落到 fallback

        # Hex（容忍空格 / 换行 / 0x 前缀 / 逗号）
        cleaned = re.sub(r'[\s,]|^0x', '', text, flags=re.IGNORECASE)
        cleaned = cleaned.replace('0x', '')
        if cleaned and len(cleaned) % 2 == 0 and re.fullmatch(r'[0-9a-fA-F]+', cleaned):
            try:
                return bytes.fromhex(cleaned), 'Hex'
            except ValueError:
                pass

        # 默认按文本
        return text.encode('utf-8'), 'Text'

    def _parse_proxy(self, raw):
        """解析代理设置 → (host, port) 或 (None, None)"""
        s = raw.strip()
        if not s:
            return None, None
        if not s.startswith('http://') and not s.startswith('https://'):
            s = 'http://' + s
        u = urlparse(s)
        if not u.hostname or not u.port:
            raise ValueError("代理格式错误，应为 http://host:port")
        return u.hostname, u.port

    # ------------------------------ 并发开关 ------------------------------
    def _on_concurrent_toggle(self):
        enabled = self.concurrent_var.get()
        self.concurrent_spin.config(state='normal' if enabled else 'disabled')

    # ------------------------------ 发送 ------------------------------
    def _on_send_click(self):
        with self._running_lock:
            if self._running_count > 0:
                messagebox.showinfo("运行中", "上一次发送还在进行中")
                return

        # 1. 解析握手
        handshake = self.boxes[0]['text'].get('1.0', 'end')
        if 'placeholder' in self.boxes[0]['text'].tag_names('1.0'):
            messagebox.showerror("缺少握手", "请在第 1 框粘贴 WSS 握手请求")
            return
        try:
            url, headers = self._parse_handshake(handshake)
        except Exception as e:
            messagebox.showerror("握手解析失败", str(e))
            return

        # 2. 解析代理
        try:
            proxy_host, proxy_port = self._parse_proxy(self.proxy_var.get())
        except Exception as e:
            messagebox.showerror("代理设置错误", str(e))
            return

        # 3. 收集消息
        messages = []
        for i, box in enumerate(self.boxes[1:], start=2):
            if 'placeholder' in box['text'].tag_names('1.0'):
                continue
            raw = box['text'].get('1.0', 'end').strip()
            if not raw:
                continue
            try:
                count = int(box['count_var'].get())
                if count < 0:
                    raise ValueError
            except ValueError:
                messagebox.showerror("次数错误", f"第 {i} 框次数填错")
                return
            if count == 0:
                continue
            payload, fmt = self._parse_payload(raw)
            messages.append((i, count, payload, fmt))

        if not messages:
            messagebox.showinfo("无消息", "没有有效的待发消息")
            return

        # 4. 确定连接数
        concurrent = self.concurrent_var.get()
        try:
            n_conns = int(self.concurrent_count_var.get()) if concurrent else 1
            if n_conns < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror("连接数错误", "并发连接数须为正整数")
            return

        if concurrent:
            self._log(f"[*] 并发模式：即将建立 {n_conns} 个连接", 'info')

        # 5. 启动所有连接线程
        self.send_btn.config(state='disabled')
        self._active_stop_events = []
        with self._running_lock:
            self._running_count = n_conns

        for conn_id in range(1, n_conns + 1):
            stop_ev = threading.Event()
            self._active_stop_events.append(stop_ev)
            t = threading.Thread(
                target=self._run_single_connection,
                args=(conn_id, n_conns, url, headers, messages,
                      proxy_host, proxy_port, stop_ev),
                daemon=True,
            )
            t.start()
        self.send_thread = t  # 保留最后一个引用（兼容旧逻辑）

    def _run_single_connection(self, conn_id, total,
                               url, headers, messages,
                               proxy_host, proxy_port, stop_ev):
        """单条 WS 连接的完整生命周期：握手 → 接收 → 发送 → 关闭"""
        pfx = f"[#{conn_id}]" if total > 1 else ""
        ws = None
        try:
            self._log_safe(f"{pfx}[+] 连接 {url}", 'info')
            if proxy_host:
                self._log_safe(f"{pfx}    上游代理: {proxy_host}:{proxy_port}", 'dim')

            connect_kwargs = dict(
                header=headers,
                sslopt={"cert_reqs": 0},
                timeout=10,
            )
            if proxy_host:
                connect_kwargs.update(dict(
                    http_proxy_host=proxy_host,
                    http_proxy_port=proxy_port,
                    proxy_type='http',
                ))

            ws = websocket.create_connection(url, **connect_kwargs)
            self._log_safe(f"{pfx}[+] 握手成功", 'info')

            # 独立接收线程
            recv_t = threading.Thread(
                target=self._recv_loop_conn,
                args=(ws, stop_ev, pfx),
                daemon=True,
            )
            recv_t.start()

            total_sent = 0
            for idx, count, payload, fmt in messages:
                # ── 猛发：把同一框的 count 条消息预先构好帧、拼成一坨，
                #    用一次底层 socket 发送一并送出，让它们尽量挤在同一个
                #    TCP 段里几乎同时到达服务端，最大化条件竞争窗口。
                #    注意：发送过程不打日志（日志会拖慢发包节奏），只在
                #    发完后打一条汇总。
                sent_ok = False
                try:
                    blob = b''.join(
                        websocket.ABNF.create_frame(
                            payload, websocket.ABNF.OPCODE_BINARY).format()
                        for _ in range(count)
                    )
                    ws.sock.sendall(blob)
                    total_sent += count
                    sent_ok = True
                    self._log_safe(
                        f"{pfx}[>] 第{idx}框 一次性批量发 {count} 条 "
                        f"({fmt}, 单条 {len(payload)}B / 合计 {len(blob)}B)", 'send')
                except Exception as e:
                    # 回退：底层发送不可用时逐条发（仍不做节流）
                    self._log_safe(
                        f"{pfx}[>] 第{idx}框 批量发失败({type(e).__name__})，改逐条发 {count} 条",
                        'send')
                    for _ in range(count):
                        ws.send_binary(payload)
                        total_sent += 1

                # 框与框之间保留间隔：确保上一步（如握手/鉴权/上一类消息）
                # 处理完成后，再进行下一步——这是有意为之，不要去掉。
                time.sleep(0.4)

            self._log_safe(f"{pfx}[*] 发完（共 {total_sent} 条），等 3s 收尾…", 'info')
            time.sleep(3)
        except Exception as e:
            self._log_safe(f"{pfx}[!] 异常: {type(e).__name__}: {e}", 'err')
        finally:
            try:
                stop_ev.set()
                if ws:
                    ws.close()
                    self._log_safe(f"{pfx}[+] 连接已关闭", 'info')
            except Exception:
                pass
            # 全部线程跑完时恢复按钮
            with self._running_lock:
                self._running_count -= 1
                remaining = self._running_count
            if remaining == 0:
                if hasattr(self, 'send_btn'):
                    self.root.after(0, lambda: self.send_btn.config(state='normal'))

    def _recv_loop_conn(self, ws, stop_ev, pfx=''):
        """独立于 self.ws 的接收循环，每个并发连接一个实例"""
        while not stop_ev.is_set():
            try:
                ws.settimeout(0.5)
                data = ws.recv()
                if data is None or data == '':
                    continue
                self._log_recv(data, pfx)
            except websocket.WebSocketTimeoutException:
                continue
            except websocket.WebSocketConnectionClosedException:
                self._log_safe(f"{pfx}[<] 连接被对端关闭", 'err')
                return
            except Exception as e:
                if not stop_ev.is_set():
                    self._log_safe(f"{pfx}[<] 接收异常: {type(e).__name__}: {e}", 'err')
                return

    def _recv_loop(self):
        """兼容旧单连接路径（保留以防外部引用）"""
        self._recv_loop_conn(self.ws, self.stop_recv)

    def _log_recv(self, data, pfx=''):
        if isinstance(data, bytes):
            preview_hex = data[:128].hex()
            self._log_safe(
                f"{pfx}[<] 二进制 {len(data)}B  hex={preview_hex}{'...' if len(data) > 128 else ''}",
                'recv')
            try:
                txt = data.decode('utf-8')
                preview = txt[:400].replace('\n', ' ')
                self._log_safe(f"{pfx}    utf-8: {preview}{'...' if len(txt) > 400 else ''}", 'dim')
            except UnicodeDecodeError:
                pass
        else:
            s = str(data)
            self._log_safe(f"{pfx}[<] 文本 {len(s)}B: {s[:400]}{'...' if len(s) > 400 else ''}", 'recv')

    # ------------------------------ 布局持久化 ------------------------------
    def _save_layout(self):
        """把当前窗口尺寸/位置 + 分隔条位置写入配置"""
        self.cfg['window_geometry'] = self.root.geometry()
        try:
            x, y = self.paned.sash_coord(0)
            is_right = self.cfg.get('log_position', 'right') == 'right'
            self.cfg['sash_pos'] = x if is_right else y
        except Exception:
            pass
        save_config(self.cfg)
        messagebox.showinfo("已保存", "当前布局已保存，下次启动时自动恢复。")

    def _reset_layout(self):
        """清除已保存的窗口/分隔条布局，恢复默认"""
        self.cfg['window_geometry'] = ''
        self.cfg['sash_pos'] = -1
        save_config(self.cfg)
        # 立即还原分隔条到默认比例
        self.root.after(0, self._set_initial_sash)
        messagebox.showinfo("已重置", "布局已重置为默认比例，下次启动时使用默认窗口大小。")

    # ------------------------------ 日志位置切换 ------------------------------
    def _switch_log_position(self, pos):
        if self.cfg.get('log_position', 'right') == pos:
            return

        # 保存各框内容
        saved_boxes = []
        for b in self.boxes:
            is_ph = 'placeholder' in b['text'].tag_names('1.0')
            content = '' if is_ph else b['text'].get('1.0', 'end-1c')
            count = b['count_var'].get() if b['count_var'] else None
            saved_boxes.append({'content': content, 'is_placeholder': is_ph, 'count': count})

        # 保存日志内容
        self.log_text.configure(state='normal')
        log_content = self.log_text.get('1.0', 'end-1c')
        self.log_text.configure(state='disabled')

        # 更新配置（切换方向时 sash_pos 已失效，重置为自动）
        self.cfg['log_position'] = pos
        self.cfg['sash_pos'] = -1
        save_config(self.cfg)

        # 销毁旧的 paned window（连同其所有子部件）
        self.paned.destroy()
        self.boxes = []

        # 重建布局
        self._build_body()

        # 恢复消息框
        for s in saved_boxes:
            self._add_box()
        for i, s in enumerate(saved_boxes):
            if not s['is_placeholder']:
                b = self.boxes[i]
                b['text'].delete('1.0', 'end')
                b['text'].tag_remove('placeholder', '1.0', 'end')
                b['text'].insert('1.0', s['content'])
            if s['count'] is not None and self.boxes[i]['count_var']:
                self.boxes[i]['count_var'].set(s['count'])

        # 恢复日志
        if log_content:
            self.log_text.configure(state='normal')
            self.log_text.insert('end', log_content)
            self.log_text.see('end')
            self.log_text.configure(state='disabled')

        self._update_status()

    def _on_close(self):
        try:
            for ev in self._active_stop_events:
                ev.set()
            if self.stop_recv:
                self.stop_recv.set()
            if self.ws:
                self.ws.close()
        except Exception:
            pass
        self.root.destroy()


# ============================================================
# 字体设置对话框
# ============================================================
class FontSettingsDialog(tk.Toplevel):
    def __init__(self, parent, current_cfg, on_apply):
        super().__init__(parent)
        self.title("字体设置")
        self.geometry("520x460")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.on_apply = on_apply
        self.cfg = dict(current_cfg)
        self.vars = {}

        # 全局放大本对话框字体
        ui_font = (current_cfg['ui_family'], max(12, current_cfg['ui_size']))

        ttk.Label(self, text="字体设置（调完点『应用』即时生效）",
                  font=(current_cfg['ui_family'], max(14, current_cfg['ui_size']), 'bold')
                  ).pack(pady=(14, 10))

        body = ttk.Frame(self, padding=12)
        body.pack(fill='both', expand=True)

        # 字体族
        ttk.Label(body, text="UI 字体族:", font=ui_font).grid(row=0, column=0, sticky='w', pady=5)
        self.vars['ui_family'] = tk.StringVar(value=self.cfg['ui_family'])
        ttk.Entry(body, textvariable=self.vars['ui_family'], width=28, font=ui_font
                  ).grid(row=0, column=1, sticky='w', padx=8)

        ttk.Label(body, text="等宽字体族:", font=ui_font).grid(row=1, column=0, sticky='w', pady=5)
        self.vars['mono_family'] = tk.StringVar(value=self.cfg['mono_family'])
        ttk.Entry(body, textvariable=self.vars['mono_family'], width=28, font=ui_font
                  ).grid(row=1, column=1, sticky='w', padx=8)

        ttk.Separator(body, orient='horizontal').grid(row=2, column=0, columnspan=2, sticky='ew', pady=10)

        # 字号
        labels = [
            ('ui_size',    "普通 UI 文字"),
            ('label_size', "Label / 标题"),
            ('btn_size',   "按钮"),
            ('mono_size',  "文本框（粘 JSON/hex）"),
            ('log_size',   "日志区"),
        ]
        for i, (key, desc) in enumerate(labels):
            row = 3 + i
            ttk.Label(body, text=f"{desc}:", font=ui_font).grid(row=row, column=0, sticky='w', pady=4)
            self.vars[key] = tk.IntVar(value=self.cfg[key])
            ttk.Spinbox(body, from_=8, to=40, width=8, textvariable=self.vars[key],
                        font=ui_font).grid(row=row, column=1, sticky='w', padx=8)

        # 按钮区
        btn_frame = ttk.Frame(self, padding=10)
        btn_frame.pack(fill='x')
        ttk.Button(btn_frame, text="应用", command=self._on_apply, width=10).pack(side='right', padx=4)
        ttk.Button(btn_frame, text="取消", command=self.destroy, width=10).pack(side='right', padx=4)
        ttk.Button(btn_frame, text="恢复默认", command=self._on_reset, width=10).pack(side='left', padx=4)

    def _collect(self):
        out = {}
        for k, v in self.vars.items():
            try:
                out[k] = v.get()
            except tk.TclError:
                out[k] = self.cfg.get(k, DEFAULT_FONTS[k])
        return out

    def _on_apply(self):
        new_cfg = self._collect()
        # 数值合法性检查
        for k in ('ui_size', 'label_size', 'btn_size', 'mono_size', 'log_size'):
            if not isinstance(new_cfg[k], int) or new_cfg[k] < 8 or new_cfg[k] > 40:
                messagebox.showerror("字号错误", f"{k} 必须在 8~40 之间")
                return
        self.on_apply(new_cfg)
        self.destroy()

    def _on_reset(self):
        for k in self.vars:
            self.vars[k].set(DEFAULT_FONTS[k])


# ============================================================
# 入口
# ============================================================
if __name__ == '__main__':
    root = tk.Tk()
    try:
        # Windows 下提升 dpi 缩放清晰度
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    app = WSTesterApp(root)
    root.mainloop()
