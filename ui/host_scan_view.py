# -*- coding: utf-8 -*-
"""网段存活扫描面板：16×16 自适应网格 + 点击存活 IP 的深度扫描详情。

- 网格随窗口宽度自动铺满：16 列等分 Canvas 宽度，格子高度按列宽等比算
  （接近正方形），窗口变宽变窄都重排，不再挤在左上角一小块
- 每格显示 IP 末位：未扫描=灰、存活=绿、离线=红、扫描中=蓝
- 右侧详情：主机信息卡 + 服务徽章矩阵（开放绿✓ / 关闭灰✗）+ 端口列表
- 点击存活格 → on_pick(ip, ttl) 回调，由主窗口在后台线程跑深度扫描
线程约束：所有方法只在主线程调用（数据由主窗口投递）。
"""
import tkinter as tk
import ttkbootstrap as ttk
from ttkbootstrap.dialogs import Messagebox
from ttkbootstrap.tooltip import ToolTip

from ui import theme as ui_theme

GRID_COLS = 16
CELL_PAD = 2
MIN_CELL_W = 44
MIN_CELL_H = 30

# 详情面板展示的常见服务徽章（顺序固定，参考运维看板习惯）
BADGE_SERVICES = [
    (22, "SSH"), (3389, "RDP"), (5900, "VNC"), (21, "FTP"),
    (23, "Telnet"), (512, "Rlogin"), (80, "HTTP"), (443, "HTTPS"),
    (445, "SMB"), (3306, "MySQL"), (6379, "Redis"), (8080, "8080"),
]


class HostScanView(object):
    def __init__(self, master, p=None, font_family="Microsoft YaHei UI"):
        self.p = dict(p or {})
        self.font = (font_family, 9)
        self.font_small = (font_family, 8)
        self.frame = tk.Frame(master, bg=self.p.get("app", "#0a1120"))
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)

        # 顶部：图例与进度
        head = tk.Frame(self.frame, bg=self.p.get("app", "#0a1120"))
        head.grid(row=0, column=0, sticky="ew", padx=8, pady=(6, 4))
        self.head = head
        self.count_label = tk.Label(head, text="尚未扫描", font=self.font,
                                    bg=self.p.get("app", "#0a1120"),
                                    fg=self.p.get("text_secondary", "#a8bad2"))
        self.count_label.pack(side="left")
        # 导出按钮放最右：整份扫描结果（含深度扫描信息）存 xlsx/csv
        self.export_btn = ttk.Button(head, text="导出结果",
                                     bootstyle="secondary-outline",
                                     command=self._on_export)
        self.export_btn.pack(side="right")
        # SMB 探测开关：开启后深度扫描附带 SMB(445) 取机器名/域/系统版本
        # 状态配色：关=灰（secondary），开=红（danger），一眼可辨
        self.smb_enabled = False
        self.smb_btn = ttk.Button(head, text="SMB探测：关",
                                  bootstyle="secondary",
                                  command=self._on_toggle_smb)
        self.smb_btn.pack(side="right", padx=(0, 8))
        ToolTip(self.smb_btn, text="开启后深度扫描会通过 SMB(445) 探测"
                                   "机器名/域/系统版本（Windows 主机很准）",
                delay=400)
        # 图例：彩色 ■ 字形做色标（10x10 小 Frame 色块在高 DPI 下几乎
        # 看不见，用户反馈找不到图例），加「图例：」标题方便定位。
        # 注意：ttkbootstrap 会把 tk 构造参数里的 bg/fg 覆盖成主题默认色，
        # 必须创建后 configure() 才生效（实测构造 fg=#34d399 变 #ffffff）
        legend_title = tk.Label(head, text="图例：", font=self.font_small)
        legend_title.pack(side="left", padx=(18, 0))
        legend_title.configure(bg=self.p.get("app", "#0a1120"),
                               fg=self.p.get("text_muted", "#7b8fac"))
        self._legend_title = legend_title
        self._legend_labels = []
        for text, color in (("存活", "#34d399"), ("离线", "#f87171"),
                            ("未扫描", "#64748b"), ("扫描中", "#22d3ee")):
            chip = tk.Label(head, text="■", font=(font_family, 11))
            chip.pack(side="left", padx=(10, 3))
            chip.configure(bg=self.p.get("app", "#0a1120"), fg=color)
            lbl = tk.Label(head, text=text, font=self.font_small)
            lbl.pack(side="left")
            lbl.configure(bg=self.p.get("app", "#0a1120"),
                          fg=self.p.get("text_secondary", "#a8bad2"))
            self._legend_labels.append((chip, lbl))
        self.on_pick = None

        # 主体：左网格（可滚动） + 右详情，按 2:1 分配整块宽度
        # （左占 2 份、右占 1 份，随窗口缩放，不再固定 340px）。
        # 用 pack 布局：右侧先 pack 定宽，左侧拿走剩余全部宽度。
        # grid 的 minsize 会被内部徽章请求宽度覆盖，实测把网格挤到 309px。
        body = tk.Frame(self.frame, bg=self.p.get("app", "#0a1120"))
        body.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        self.body = body
        self._body_w = 0

        left = tk.Frame(body, bg=self.p.get("app", "#0a1120"))
        left.pack(side="left", fill="both", expand=True)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(left, bg=self.p.get("app", "#0a1120"),
                                highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vbar = ttk.Scrollbar(left, orient="vertical",
                                  command=self.canvas.yview)
        self.vbar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.grid_frame = tk.Frame(self.canvas, bg=self.p.get("app", "#0a1120"))
        for c in range(GRID_COLS):
            self.grid_frame.columnconfigure(c, weight=1, uniform="cell")
        self._win = self.canvas.create_window((0, 0), window=self.grid_frame,
                                              anchor="nw")
        self.grid_frame.bind("<Configure>", self._on_grid_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        # 右侧占整块 1/3（左侧 pack expand 拿走其余 2/3）。
        # pack_propagate(False)：徽章内容不许反向撑大这一列；
        # 宽度在 body <Configure> 里按比例动态设。
        right = tk.Frame(body, bg=self.p.get("panel", "#0f1a2d"),
                         width=340)
        right.pack(side="right", fill="y", padx=(10, 0))
        right.pack_propagate(False)
        self.right = right
        body.bind("<Configure>", self._on_body_configure)
        tk.Label(right, text="主机详情", font=(font_family, 10, "bold"),
                 bg=self.p.get("panel", "#0f1a2d"),
                 fg=self.p.get("text", "#edf3fb")).pack(anchor="w", padx=10, pady=(10, 6))

        # 主机信息卡（结构化字段，不再是纯文本）
        info_card = tk.Frame(right, bg=self.p.get("surface", "#142138"))
        info_card.pack(fill="x", padx=10, pady=(0, 8))
        self.info_vars = {}
        for key, label in (("ip", "目标"), ("os", "OS 类型"),
                           ("vendor", "厂商/型号"), ("hostname", "主机名")):
            row = tk.Frame(info_card, bg=self.p.get("surface", "#142138"))
            row.pack(fill="x", padx=8, pady=2)
            tk.Label(row, text=label + "：", font=self.font_small, width=9,
                     anchor="w", bg=self.p.get("surface", "#142138"),
                     fg=self.p.get("text_muted", "#7b8fac")).pack(side="left")
            v = tk.StringVar(value="-")
            tk.Label(row, textvariable=v, font=self.font, anchor="w",
                     bg=self.p.get("surface", "#142138"),
                     fg=self.p.get("text", "#edf3fb")).pack(side="left", fill="x", expand=True)
            self.info_vars[key] = v

        # 服务徽章矩阵（参考运维看板：图标 + 名称，开放绿✓/关闭灰✗）
        tk.Label(right, text="常用服务", font=(font_family, 9, "bold"),
                 bg=self.p.get("panel", "#0f1a2d"),
                 fg=self.p.get("text_secondary", "#a8bad2")).pack(anchor="w", padx=10, pady=(2, 4))
        badges = tk.Frame(right, bg=self.p.get("panel", "#0f1a2d"))
        badges.pack(fill="x", padx=10)
        self.badge_widgets = {}
        for i, (port, name) in enumerate(BADGE_SERVICES):
            r, c = divmod(i, 4)
            cell = tk.Frame(badges, bg=self.p.get("surface", "#142138"),
                            padx=4, pady=3)
            cell.grid(row=r, column=c, padx=2, pady=2, sticky="ew")
            badges.columnconfigure(c, weight=1)
            top = tk.Frame(cell, bg=self.p.get("surface", "#142138"))
            top.pack(fill="x")
            tk.Label(top, text="●", font=(font_family, 8),
                     bg=self.p.get("surface", "#142138"),
                     fg=self.p.get("text_muted", "#7b8fac")).pack(side="left")
            tk.Label(top, text=name, font=self.font_small,
                     bg=self.p.get("surface", "#142138"),
                     fg=self.p.get("text", "#edf3fb")).pack(side="left", padx=(3, 0))
            mark = tk.Label(cell, text="✗", font=(font_family, 11, "bold"),
                            bg=self.p.get("surface", "#142138"),
                            fg=self.p.get("text_muted", "#7b8fac"))
            mark.pack(anchor="w")
            self.badge_widgets[port] = (cell, mark)
            ToolTip(cell, text="%s (%d)" % (name, port), delay=400)

        # 端口列表（滚动文本）
        tk.Label(right, text="开放端口", font=(font_family, 9, "bold"),
                 bg=self.p.get("panel", "#0f1a2d"),
                 fg=self.p.get("text_secondary", "#a8bad2")).pack(anchor="w", padx=10, pady=(10, 4))
        self.detail = tk.Text(right, wrap="word", height=8,
                              bg=self.p.get("inset", "#0c1627"),
                              fg=self.p.get("text", "#edf3fb"),
                              insertbackground=self.p.get("text", "#edf3fb"),
                              relief="flat", font=self.font_small)
        self.detail.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.detail.configure(state="disabled")

        self.cells = {}
        self._ips = []
        self._selected = None
        self._deep_info = {}
        self._cell_size = (MIN_CELL_W, MIN_CELL_H)
        # ttkbootstrap 会覆盖 tk 控件构造参数里的 bg/fg（实测变成主题默认
        # #222222/#ffffff），统一用 configure() 落实一遍配色
        self.refresh_theme(self.p)

    # —— 网格自适应 ——
    def _on_body_configure(self, event):
        """整块按 3 等分：左网格占 2 份、右详情占 1 份。

        右侧宽度 = (整宽 - 10px 间隔) / 3，左侧 pack expand 自动拿其余
        2/3。只在宽度真正变化时改，避免 <Configure> 抖动。
        """
        w = int(event.width)
        if w <= 1 or w == self._body_w:
            return
        self._body_w = w
        gap = 10      # right.pack padx=(10, 0) 的间隔
        rw = max(220, (w - gap) // 3)   # 220px 下限保证徽章 4 列不挤坏
        self.right.configure(width=rw)

    def _on_grid_configure(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        available = int(event.width)
        if available <= 1:
            return
        # 画布不够 16 列最小宽时允许横向滚动，但格子按"实际可用宽度"
        # 算——不能用 clamp 后的最小宽，否则窄窗口下格子还是固定尺寸、
        # 宽窗口下又不会跟着变大（用户看到的就是"挤成一堆"）。
        w = available
        self.canvas.itemconfigure(self._win, width=w)
        # 窄窗口时格子可以小于 MIN_CELL_W（能看全 16 列最重要），
        # clamp 到最小值会让 grid_frame 比 canvas 还宽、出现横向滚动
        cw = max(20, int((w - 2 * GRID_COLS * CELL_PAD) / GRID_COLS))
        ch = max(MIN_CELL_H, int(cw * 0.62))
        if (cw, ch) == self._cell_size:
            return
        self._cell_size = (cw, ch)
        rows = (len(self._ips) + GRID_COLS - 1) // GRID_COLS
        for r in range(rows):
            self.grid_frame.rowconfigure(r, minsize=ch + 2 * CELL_PAD)
        for rec in self.cells.values():
            rec["frame"].configure(width=cw, height=ch)
        self._on_grid_configure()

    def set_targets(self, ips):
        """按 IP 列表重建 16 列网格（行数自适应，/24 实扫 254 个主机地址）。"""
        for child in self.grid_frame.winfo_children():
            child.destroy()
        self.cells = {}
        self._ips = list(ips)
        self._selected = None
        self._deep_info = {}
        self.set_detail("", None)
        # 多网段混合扫描时只显示末位会混淆（1.7 / 0.7 分不清），
        # 改显示末两位；同一 /24 内仍只显示末位
        prefixes = {ip.rsplit(".", 1)[0] for ip in self._ips}
        show_two = len(prefixes) > 1
        cw, ch = self._cell_size
        for idx, ip in enumerate(self._ips):
            r, c = divmod(idx, GRID_COLS)
            if show_two:
                last = ".".join(ip.rsplit(".", 2)[-2:])
            else:
                last = ip.rsplit(".", 1)[-1]
            frame = tk.Frame(self.grid_frame, bg=self.p.get("elevated", "#1a2b46"),
                             width=cw, height=ch)
            frame.grid(row=r, column=c, padx=CELL_PAD, pady=CELL_PAD,
                       sticky="nsew")
            lbl = tk.Label(frame, text=last, font=self.font,
                           bg=self.p.get("elevated", "#1a2b46"),
                           fg=self.p.get("text_muted", "#7b8fac"),
                           cursor="hand2")
            lbl.pack(expand=True, fill="both")
            rec = {"frame": frame, "label": lbl, "state": "idle", "ttl": None}
            self.cells[ip] = rec
            ToolTip(lbl, text=ip, delay=400)
            lbl.bind("<Button-1>", lambda e, a=ip: self.on_cell_click(a))
            frame.bind("<Button-1>", lambda e, a=ip: self.on_cell_click(a))
        self.count_label.configure(text="共 %d 个 IP，尚未扫描" % len(self._ips))
        # set_targets 时 _cell_size 可能已由 Canvas configure 算好，
        # 这里必须按实际行数配置行高，否则格子高度还是初始 30px
        cw, ch = self._cell_size
        for r in range((len(self._ips) + GRID_COLS - 1) // GRID_COLS):
            self.grid_frame.rowconfigure(r, minsize=ch + 2 * CELL_PAD)
        self._on_grid_configure()

    # —— 单元格状态 ——
    def _paint_cell(self, ip, state):
        rec = self.cells.get(ip)
        if not rec:
            return
        color = {"idle": self.p.get("elevated", "#1a2b46"),
                 "alive": "#34d399", "dead": "#f87171",
                 "scanning": "#22d3ee"}[state]
        fg = "#04121c" if state in ("alive", "dead", "scanning") \
            else self.p.get("text_muted", "#7b8fac")
        rec["state"] = state
        rec["frame"].configure(bg=color)
        rec["label"].configure(bg=color, fg=fg)

    def on_cell_click(self, ip):
        rec = self.cells.get(ip)
        if not rec:
            return
        if rec["state"] != "alive":
            if rec["state"] == "dead":
                Messagebox.show_info("%s 未在线，无法深度扫描" % ip,
                                     title="提示", parent=self.frame)
            return
        self._selected = ip
        self.set_detail(ip, None)
        if self.on_pick:
            try:
                self.on_pick(ip, rec.get("ttl"))
            except Exception as exc:
                self.set_detail(ip, {"error": "启动扫描失败：%s" % exc})

    def mark_alive(self, ip, rtt=None, ttl=None, name=None):
        rec = self.cells.get(ip)
        if not rec:
            return
        rec["rtt"] = rtt
        if ttl is not None:
            rec["ttl"] = ttl
        if name:
            rec["name"] = name
        self._paint_cell(ip, "alive")
        tip = "%s%s | RTT=%sms | TTL=%s" % (
            ip, ("  " + rec["name"]) if rec.get("name") else "",
            ("%.1f" % rtt) if rtt is not None else "-",
            ttl if ttl is not None else "-")
        try:
            ToolTip(rec["label"], text=tip, delay=400)
        except Exception:
            pass

    def mark_dead(self, ip):
        self._paint_cell(ip, "dead")

    def mark_scanning(self, ip):
        self._paint_cell(ip, "scanning")

    def restore_cell(self, ip):
        rec = self.cells.get(ip)
        if rec and rec["state"] == "scanning":
            self._paint_cell(ip, "alive")

    def set_progress(self, done, total, alive=0, dead=0):
        self.count_label.configure(
            text="已扫描 %d/%d  (存活 %d / 离线 %d)" % (done, total, alive, dead))

    # —— 详情面板 ——
    def set_detail(self, ip, info):
        for key in self.info_vars:
            self.info_vars[key].set("-")
        for port, (cell, mark) in self.badge_widgets.items():
            mark.configure(text="✗", fg=self.p.get("text_muted", "#7b8fac"))
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        if not ip:
            self.detail.insert("end", "点击绿色单元格查看主机详情。\n"
                                      "深度扫描：OS / SNMP 厂商 / 主机名 / TCP 全端口。")
        elif info is None:
            self.info_vars["ip"].set(ip)
            self.detail.insert("end", "正在深度扫描 %s …\n全端口约需几十秒。" % ip)
        else:
            self.info_vars["ip"].set(ip)
            if ip:
                self._deep_info[ip] = dict(info)   # 供导出用
            disp = info
            if not (info.get("hostname") or "").strip():
                smb_name = (info.get("smb") or {}).get("computer") or ""
                if smb_name:
                    disp = dict(info, hostname=smb_name)
            for key in ("os", "vendor", "hostname"):
                val = disp.get(key)
                if val not in (None, ""):
                    self.info_vars[key].set(str(val))
            ports = set(info.get("ports") or [])
            from infra.host_scan import common_service
            for port, (_cell, mark) in self.badge_widgets.items():
                if port in ports:
                    mark.configure(text="✓", fg="#34d399")
            if ports:
                lines = []
                chunk = []
                for pnum in sorted(ports):
                    svc = common_service(pnum)
                    chunk.append("%d%s" % (pnum, (" " + svc) if svc else ""))
                    if len(chunk) == 4:
                        lines.append("  " + " | ".join(chunk))
                        chunk = []
                if chunk:
                    lines.append("  " + " | ".join(chunk))
                self.detail.insert("end", "共 %d 个：\n%s" % (len(ports), "\n".join(lines)))
            else:
                self.detail.insert("end", "无开放端口")
            smb = info.get("smb") or {}
            if smb:
                if smb.get("error"):
                    self.detail.insert("end", "\nSMB 探测失败：%s" % smb["error"])
                else:
                    self.detail.insert("end",
                                       "\nSMB：计算机=%s  域=%s  %s" % (
                                           smb.get("computer") or "-",
                                           smb.get("domain") or "-",
                                           ("方言 %s%s" % (
                                               smb.get("dialect"),
                                               "，签名必须" if smb.get(
                                                   "signing_required") else ""))
                                           if smb.get("dialect") else ""))
            if info.get("error"):
                self.detail.insert("end", "\n错误：%s" % info["error"])
        self.detail.configure(state="disabled")

    def _on_toggle_smb(self):
        self.smb_enabled = not self.smb_enabled
        self.smb_btn.configure(
            text="SMB探测：开" if self.smb_enabled else "SMB探测：关",
            bootstyle="danger" if self.smb_enabled else "secondary")

    # —— 导出 ——
    def _export_rows(self):
        """组装导出行：IP/状态/RTT/TTL/OS/主机名/厂商/开放端口（含深度信息）。"""
        from infra.host_scan import common_service, guess_os
        rows = []
        for ip in self._ips:
            rec = self.cells.get(ip) or {}
            state = rec.get("state", "idle")
            alive = state == "alive"
            status = {"alive": "存活", "dead": "离线",
                      "scanning": "扫描中"}.get(state, "未扫描")
            rtt = rec.get("rtt")
            ttl = rec.get("ttl")
            deep = self._deep_info.get(ip) or {}
            ports = deep.get("ports") or []
            port_txt = ",".join("%d%s" % (p, (" " + common_service(p))
                                          if common_service(p) else "")
                                for p in sorted(ports)) if ports else ""
            if deep.get("error") and not ports:
                port_txt = "深度扫描失败：%s" % deep["error"]
            rows.append([
                ip, status,
                round(float(rtt), 1) if rtt is not None else "-",
                ttl if ttl is not None else "-",
                guess_os(ttl) if alive else "-",
                deep.get("hostname") or (deep.get("smb") or {}).get("computer")
                or rec.get("name") or "-",
                deep.get("vendor") or "-",
                port_txt or "-",
            ])
        return rows

    def _on_export(self):
        if not self._ips:
            Messagebox.show_info("尚未扫描，暂无结果可导出",
                                 title="提示", parent=self.frame)
            return
        from tkinter import filedialog
        path = filedialog.asksaveasfilename(
            parent=self.frame, defaultextension=".xlsx",
            initialfile="存活扫描结果.xlsx",
            filetypes=[("Excel", "*.xlsx"), ("CSV", "*.csv")])
        if not path:
            return
        columns = ["IP", "状态", "RTT(ms)", "TTL", "OS推测",
                   "主机名", "厂商/型号", "开放端口"]
        try:
            from core.result_writer import export_rows
            real = export_rows(self._export_rows(), columns, path)
        except Exception as exc:
            Messagebox.show_error("导出失败：%s" % exc,
                                  title="错误", parent=self.frame)
            return
        Messagebox.show_info("已导出 %d 行到：\n%s" % (len(self._ips), real),
                             title="导出完成", parent=self.frame)

    def refresh_theme(self, p):
        self.p = dict(p or {})
        bg = self.p.get("app", "#0a1120")
        panel = self.p.get("panel", "#0f1a2d")
        surface = self.p.get("surface", "#142138")
        self.frame.configure(bg=bg)
        self.canvas.configure(bg=bg)
        self.grid_frame.configure(bg=bg)
        self.count_label.configure(bg=bg, fg=self.p.get("text_secondary", "#a8bad2"))
        self.head.configure(bg=bg)
        self._legend_title.configure(
            bg=bg, fg=self.p.get("text_muted", "#7b8fac"))
        for chip, lbl in self._legend_labels:
            chip.configure(bg=bg)      # fg 是状态固定色，不随主题变
            lbl.configure(bg=bg, fg=self.p.get("text_secondary", "#a8bad2"))
        self.right.configure(bg=panel)
        for ip, rec in self.cells.items():
            self._paint_cell(ip, rec["state"])
        self.detail.configure(bg=self.p.get("inset", "#0c1627"),
                              fg=self.p.get("text", "#edf3fb"))
