# -*- coding: utf-8 -*-
"""Schema 驱动的表单生成器（对应 PRD FR-103）。

新增工具无需手写界面：声明 params 即可自动生成控件。

布局（v0.2 设计评审第二轮）：
    每个参数是一个独立单元格，标签在上、控件在下且撑满整列。
    原来是「标签在左、控件在右」，标签列白占 120px 且控件宽度参差不齐，
    和设计稿差得最远；改成标签置顶后，控件宽度统一、纵向对齐，
    也顺手去掉了标签列的最小宽度限制。

ttkbootstrap 升级点：
    1. 帮助文本从常驻的第 4 列改为鼠标悬停的 ToolTip，横向空间还给控件
    2. 校验失败提示移到控件正下方，使用主题的 danger 语义色
    3. 列数由「参数区可用宽度 / 最小单元格宽」算出来：窗口越宽列越多，
       每列等分整行铺满；铺不下才换行。参数很少而窗口很宽时按 CELL_MAX_W
       封顶，避免单个输入框被拉成一整条横贯参数区的「长框」
    4. choice 类型取值修正：返回 value 而非展示用的 label

对外接口保持不变（ui/main_window.py 依赖）：
    validate()   -> Tuple[bool, List[Tuple[str, str]]]
    get_values() -> Dict[str, Any]
    set_enabled(bool)
    refresh_device_count(path) -> Tuple[int, List[str]]
    on_device_count(path, count, errors) 回调：清单加载完通知主窗口回填「设备总数」

Python 3.8 兼容：类型注解一律使用 typing。
"""
import os
import tkinter as tk
import ttkbootstrap as ttk
from ttkbootstrap.tooltip import ToolTip
from typing import Any, Dict, List, Optional, Tuple

# 列数策略：按可用宽度铺满，铺不下才换行。
# 原来是按参数数量拍 1/2/3 列，宽窗口下 3 列（每列封顶 320）右边会剩一大片
# 空白，而参数还得往下滚。现在改成用最小单元格宽度去试：窗口越宽列越多，
# 列宽等分整行，参数区不再有"右边空着"的情况。
ASSUMED_WIDE = 1200      # 布局尚未完成（拿不到宽度）时按这个宽度算列数

# 有 help 时在标签后追加的细体提示符（U+2009 细空格 + 问号）
HELP_MARK = "\u2009?"

# 控件请求宽度（标签置顶后可适当收窄：控件会 sticky="ew" 撑满整列）
ENTRY_WIDTH = 22
COMBO_WIDTH = 20
SPIN_WIDTH = 12
WIDGET_MIN_W = 190    # 单元格最小宽度（下拉框/路径框至少能放下内容）
CELL_MAX_W = 320      # 单元格宽度上限：再宽就不铺满，多出来的留白
COL_GAP = 16          # 列间距
FORM_PAD = 26         # 卡片左右内边距（含边框），算可用宽度时要扣掉


def _rows(count, cols):
    """count 个单元格排 cols 列要占几行。"""
    return (max(1, int(count)) + cols - 1) // max(1, int(cols))


def _width_of(width):
    """把各种来源的宽度值收敛成一个正浮点数（拿不到就用假定宽）。"""
    try:
        w = float(width) if width else ASSUMED_WIDE
    except (TypeError, ValueError):
        w = ASSUMED_WIDE
    return w if w > 0 else float(ASSUMED_WIDE)


def grid_units(params):
    """参数按 span 展开后占的总格数（跨列项算多格）。"""
    n = 0
    for spec in params or []:
        try:
            n += max(1, int(getattr(spec, "span", 1) or 1))
        except (TypeError, ValueError):
            n += 1
    return max(1, n)


def cell_width(avail, cols):
    """avail 宽的参数区排 cols 列时，每格能分到多宽（已扣内边距与列间距）。"""
    c = max(1, int(cols or 1))
    return (_width_of(avail) - FORM_PAD - (c - 1) * COL_GAP) / float(c)


def columns_for(count, width):
    """按可用宽度算出能并排放下几个最小单元格（不是按参数数量拍脑袋）。

    规则就是「单行铺满，铺不下才换行」：先用 WIDGET_MIN_W 试探，
    窗口越宽列越多；列数不超过参数总数（3 个参数不该排 4 列空一格）。

    最后一步做行数均衡：6 个参数排 5 列会变成 5+1，退到 3 列就是 3+3。
    只在「退完行数不增加」时才退，这样每格更宽、排布也更整齐，还不占更多高度。
    """
    w = _width_of(width)
    n = max(1, int(count or 1))
    usable = max(WIDGET_MIN_W, w - FORM_PAD)
    fit = int((usable + COL_GAP) // (WIDGET_MIN_W + COL_GAP))
    cols = max(1, min(n, max(1, fit)))
    while cols > 1 and _rows(n, cols - 1) == _rows(n, cols):
        cols -= 1
    return cols


class FormBuilder(object):
    """按 ParamSpec 列表渲染表单；提供校验与取值。"""

    def __init__(self, master, params, avail_width=None, on_device_count=None,
                 device_list_no_credential=False):
        self.master = master
        self.params = list(params or [])
        self.on_device_count = on_device_count
        # 纯网络类工具（如 Ping）只用清单里的 IP，预览时也要绕过凭证校验，
        # 否则无凭证列的有效清单会显示"已加载 0 台 + 凭证提示"
        self.device_list_no_credential = bool(device_list_no_credential)
        # 参数区实际宽度：决定排两列还是一列。
        # 两列至少要 700px（标签 120 + 控件 230 各两组），960×620 下参数区只有
        # 635px，硬排两列会把第二列切在右边缘，只能横向拖动才能看到
        self.avail_width = avail_width
        self.widgets = {}            # key -> 控件（可能是 Frame）
        self.vars = {}               # key -> tk.Variable
        self.error_labels = {}       # key -> 错误提示 Label
        self._choice_map = {}        # key -> Dict[label, value]
        self._device_count_label = None
        self._build()

    def footer_row(self):
        """最后一个参数行之后可用的 grid 行号。

        外部要在参数区下面挂东西（如「定时执行」条）时用，
        避免用 pack 与本组件的 grid 混用（tkinter 会直接报错）。
        标签置顶后每个参数占 1 个单元格、1 个 grid 行，不再 ×2。
        跨列参数（span>1）可能占掉相邻格、行数比 ceil(n/cols) 多，
        所以用实际排出来的行数，不能再按参数个数算。
        """
        rows = int(getattr(self, "_row_count", 0) or 0)
        if rows:
            return rows
        n = len(self.params)
        if not n:
            return 0
        cols = max(1, getattr(self, "cols", 1))
        return (n + cols - 1) // cols

    def footer_span(self):
        """下面那行应该跨几列（与当前列数一致）。"""
        return max(1, getattr(self, "cols", 1))

    def _call_provider(self, spec):
        """调 options_provider：能收参的把当前表单值传过去。

        crc_trend 的日期/设备下拉取决于用户选的「历史对比目录」，
        不传表单值就只能永远显示默认目录的数据。
        """
        provider = getattr(spec, "options_provider", None)
        if provider is None:
            return []
        values = {}
        for k, var in self.vars.items():
            try:
                values[k] = var.get()
            except Exception:
                values[k] = ""
        try:
            import inspect
            takes_arg = len(inspect.signature(provider).parameters) > 0
        except (TypeError, ValueError):
            takes_arg = False
        return (provider(values) if takes_arg else provider()) or []

    def refresh_dynamic_options(self):
        """重新拉取 options_provider 并更新 Combobox，保持用户已选的「值」不变。

        后台数据就绪时调用（如 CRC 历史缓存预热完成），避免用户必须切走再
        切回才能看到真实下拉选项。
        """
        for spec in self.params:
            provider = getattr(spec, "options_provider", None)
            if provider is None:
                continue
            try:
                opts = self._call_provider(spec)
            except Exception:
                continue
            w = self.widgets.get(spec.key)
            var = self.vars.get(spec.key)
            if w is None or var is None:
                continue
            labels, mapping = [], {}
            for opt in opts:
                lab = opt.get("label", opt.get("value", ""))
                labels.append(lab)
                mapping[lab] = opt.get("value", lab)
            old_label = var.get()
            old_value = self._choice_map.get(spec.key, {}).get(old_label, old_label)
            self._choice_map[spec.key] = mapping
            try:
                w.configure(values=labels)
                new_label = next((l for l, v in mapping.items()
                                  if v == old_value), None)
                var.set(new_label if new_label is not None
                        else (labels[0] if labels else ""))
            except Exception:
                pass

    # —— 渲染 ——
    def _build(self):
        # 列数按「跨列后的总格数」算：跨列项占 2 格，若仍按参数个数算列数，
        # 总格数就比列数多，会白白多排一行，参数区一高，图表输出区就被压没。
        cols = columns_for(grid_units(self.params), self.avail_width)
        self.cols = cols
        # two_col 保留给旧调用方（结果面板 / 历史逻辑）判断是否多列
        self.two_col = cols >= 2
        # 跨列排布：span>1 的参数横跨相邻列（「主机/IP 列表」要塞好几串 IP，
        # 一格放不下就横跨两列）。列数仍按参数个数算，跨列项占掉相邻格，
        # 放不下就换到下一行，所以行数可能比纯网格多一行。
        row = 0
        col = 0
        for index, spec in enumerate(self.params):
            try:
                span = int(getattr(spec, "span", 1) or 1)
            except (TypeError, ValueError):
                span = 1
            span = max(1, min(span, cols))
            if col + span > cols:
                row += 1
                col = 0

            # 一个参数 = 一个单元格容器（标签 → 控件 → 错误提示纵向排开）。
            # 用独立容器而不是直接往 master 上塞三行，是为了让 grid 行号
            # 只跟「第几个参数」有关，footer_row() 和外部挂的定时条才算得准。
            cell = ttk.Frame(self.master)
            # sticky="nsew"：水平撑满整列（列再等分整行 → 参数区铺满不留空位），
            # 垂直也用 n 顶住：单元格一旦垂直居中，同一行里高矮不一的单元格
            # （比如多了「已加载 N 台」那行的清单输入框）标签就会错开，
            # 右侧历史面板写的是 sticky="new"，也会跟标签对不齐。
            # 跨列项右边若还有列，要补一段列间距，否则它会紧贴下一列；
            # 普通单元格保持「间隙靠下一列左边」的老规矩（列宽不变、间距不变）
            pad_l = 0 if col == 0 else COL_GAP
            pad_r = COL_GAP if (span > 1 and col + span < cols) else 0
            cell.grid(row=row, column=col, columnspan=span, sticky="nsew",
                      padx=(pad_l, pad_r), pady=(0, 7))
            cell.columnconfigure(0, weight=1)
            col += span

            label_text = spec.label + (" *" if spec.required else "")
            if spec.help:
                label_text += HELP_MARK
            label = ttk.Label(cell, text=label_text, bootstyle="secondary")
            label.grid(row=0, column=0, sticky="w", pady=(0, 2))
            if spec.help:
                ToolTip(label, text=spec.help, delay=400)

            var = tk.StringVar()
            if spec.default is not None:
                var.set(str(spec.default))
            widget = self._make_widget(cell, spec, var)
            widget.grid(row=1, column=0, sticky="ew")
            # bool 类型在 _make_widget 中已建立 BooleanVar，这里不能再被 StringVar 覆盖
            # （否则取值为字符串 "False"，bool("False") 为 True，勾选框会永远生效）
            if spec.type != "bool":
                self.vars[spec.key] = var
            self.widgets[spec.key] = widget

            # 用自定义样式而非 bootstyle="danger"：ttkbootstrap 的 danger.TLabel
            # 会带上 #222222 灰底，与深蓝主题不协调；Error.TLabel 由主窗口
            # 的 _configure_ttk_styles() 按语义 token 统一着色。
            err = ttk.Label(cell, text="", style="Error.TLabel")
            err.grid(row=2, column=0, sticky="w", pady=(2, 0))
            # 默认隐藏：空标签也占约 20px 高度，参数多时会挤占结果区空间
            err.grid_remove()
            self.error_labels[spec.key] = err

        # 实际排了多少行（跨列项可能让行数比 ceil(n/cols) 多）
        self._row_count = row + 1 if self.params else 0

        # 先清掉列数重排前残留的权重/最小宽/uniform（3 列→1 列时旧的第 3 列
        # 还留着 weight=2，会把剩余宽度吞掉一半变成死空白）。
        # uniform 必须一起清：它一旦残留，后来被当成「历史面板列」的那一列
        # 也会被算进等分组，整行所有列被拉到同一个宽度（实测 reqwidth 冲到 1900+
        # 而窗口只有 740，于是全部被压回最小宽、右边剩一大片）。
        # 清理范围要覆盖「上一次的列数」：从 8 列缩到 4 列时，旧的面板列/留白列
        # 在第 8、9 列，只清前 8 列会把它留下的 minsize 变成右侧一段死空白。
        prev_cols = int(getattr(self.master, "_form_cols_last", 0) or 0)
        self.master._form_cols_last = max(prev_cols, cols)
        for c in range(max(prev_cols, cols) + 3):
            self.master.columnconfigure(c, weight=0, minsize=0, uniform="")
        # 参数列怎么分配宽度：
        #   多列 → 一律等分整行铺满（每格最多半行/三分之一行，不会变形成长条）；
        #   单列 → 按 CELL_MAX_W 封顶，多出来的留在右侧：一个输入框横贯整行
        #          真的像一条长条，短表单尤其难看。
        share = cell_width(self.avail_width, cols)
        self.fill_row = cols > 1 or share <= CELL_MAX_W
        if self.fill_row:
            # minsize 用最小单元格宽：参数区窄于「最小宽×列数」时按最小宽排，
            # 由参数区自己的横向滚动条兜底，而不是把格子压到放不下内容
            for c in range(cols):
                self.master.columnconfigure(c, weight=1, uniform="formcol",
                                            minsize=WIDGET_MIN_W)
        else:
            for c in range(cols):
                self.master.columnconfigure(c, weight=0, minsize=CELL_MAX_W,
                                            uniform="")
        # 第 cols 列留给「历史结果」面板（minsize 由 main_window._sync_hist_width
        # 按窗口宽度动态设置），第 cols+1 列是留白列：
        # 铺满模式下它不参与分空间（weight=0），否则会把参数列挤回来。
        self.spacer_weight = 0 if self.fill_row else 1
        self.master.columnconfigure(cols, weight=0, minsize=0)
        self.master.columnconfigure(cols + 1, weight=self.spacer_weight, minsize=0)
        # 排布所需的最小宽度：参数区比它还窄时才需要横向滚动
        self.min_width = cols * WIDGET_MIN_W + (cols - 1) * COL_GAP + FORM_PAD

    def _make_widget(self, cell, spec, var):
        if spec.type == "int":
            w = ttk.Spinbox(cell, from_=spec.min or 0, to=spec.max or 9999,
                            textvariable=var, width=SPIN_WIDTH, bootstyle="primary")
            return w

        if spec.type == "bool":
            bv = tk.BooleanVar(value=bool(spec.default))
            self.vars[spec.key] = bv
            box = ttk.Frame(cell)
            # 部分主题/版本下 round-toggle 布局缺失会抛 TclError，
            # 回退到原生 Checkbutton，保证表单一定能渲染出来
            try:
                chk = ttk.Checkbutton(box, variable=bv, text="",
                                      bootstyle="round-toggle")
                chk.pack(side="left", pady=(4, 0))
            except Exception:
                chk = tk.Checkbutton(box, variable=bv, text="")
                chk.pack(side="left", pady=(4, 0))
            return box

        if spec.type == "choice":
            # 优先使用动态选项（依赖运行时数据，如历史日期/可选设备）
            opts = spec.options or []
            if getattr(spec, "options_provider", None) is not None:
                try:
                    dyn = self._call_provider(spec)
                    if dyn:
                        opts = dyn
                except Exception:
                    pass
            labels, mapping = [], {}
            for opt in opts:
                lab = opt.get("label", opt.get("value", ""))
                labels.append(lab)
                mapping[lab] = opt.get("value", lab)
            self._choice_map[spec.key] = mapping
            w = ttk.Combobox(cell, textvariable=var, values=labels,
                             state="readonly", width=COMBO_WIDTH, bootstyle="primary")
            if spec.default is None:
                if labels:
                    var.set(labels[0])
            else:
                for lab, val in mapping.items():
                    if val == spec.default:
                        var.set(lab)
                        break
                else:
                    var.set(str(spec.default))
            return w

        if spec.type == "password":
            return ttk.Entry(cell, textvariable=var, show="*", width=ENTRY_WIDTH)

        if spec.type == "text" and getattr(spec, "multiline", False):
            # 多行文本框：与 StringVar 双向同步，保持校验/取值/模式切换清空
            # /缓存恢复等下游逻辑完全不变（它们只认 var）。
            frame = ttk.Frame(cell)
            txt = tk.Text(frame, height=3, width=ENTRY_WIDTH, wrap="word")
            bar = ttk.Scrollbar(frame, orient="vertical", command=txt.yview)
            txt.configure(yscrollcommand=bar.set)
            txt.pack(side="left", fill="both", expand=True)
            bar.pack(side="right", fill="y")
            # 换行输入时自动把光标后的内容留在框里，不额外插字符
            def _txt_to_var(_event=None):
                if getattr(self, "_ml_syncing", False):
                    return
                val = txt.get("1.0", "end-1c")
                if var.get() != val:
                    self._ml_syncing = True
                    try:
                        var.set(val)
                    finally:
                        self._ml_syncing = False
            for ev in ("<KeyRelease>", "<ButtonRelease>", "<<Paste>>"):
                txt.bind(ev, _txt_to_var)
            def _var_to_txt(*_args):
                if getattr(self, "_ml_syncing", False):
                    return
                val = str(var.get() or "")
                if txt.get("1.0", "end-1c") != val:
                    self._ml_syncing = True
                    # 切模式时先置灰 Text 再清空变量：disabled 状态下
                    # delete/insert 会被 Tk 拒绝，必须临时解锁再恢复
                    try:
                        was_disabled = str(txt.cget("state")) == "disabled"
                        if was_disabled:
                            txt.configure(state="normal")
                        txt.delete("1.0", "end")
                        txt.insert("1.0", val)
                        if was_disabled:
                            txt.configure(state="disabled")
                    finally:
                        self._ml_syncing = False
            var.trace_add("write", _var_to_txt)
            _var_to_txt()               # 回填默认值/缓存值
            return frame

        if spec.type in ("file", "dir", "device_list"):
            frame = ttk.Frame(cell)
            row = ttk.Frame(frame)
            row.pack(fill="x")
            entry = ttk.Entry(row, textvariable=var, width=ENTRY_WIDTH - 6)
            entry.pack(side="left", fill="x", expand=True)
            ttk.Button(row, text="选择…", width=7, bootstyle="secondary",
                       command=lambda s=spec, v=var: self._pick_path(s, v)
                       ).pack(side="left", padx=(6, 0))
            if spec.type == "device_list":
                # 清单校验结果放在输入框下方（设计稿也是这样），
                # 否则会横着挤占输入框宽度、还把相邻列顶掉。
                # 初始不 pack：空态那句「未选择设备清单文件」纯属噪音，
                # 白白占掉 19px 行高，参数区的可视行数就是这么被吃掉的。
                self._device_count_label = ttk.Label(frame, text="",
                                                     bootstyle="secondary")
            return frame

        return ttk.Entry(cell, textvariable=var, width=ENTRY_WIDTH)

    def _pick_path(self, spec, var):
        from tkinter import filedialog
        if spec.type == "dir":
            path = filedialog.askdirectory()
        else:
            exts = [e if e.startswith(".") else "." + e for e in (spec.ext or "").split(";") if e]
            if exts:
                filetypes = [("支持的文件", " ".join(exts)), ("所有文件", "*.*")]
            else:
                filetypes = [("所有文件", "*.*")]
            path = filedialog.askopenfilename(filetypes=filetypes)
        if path:
            var.set(path)
            if spec.type == "device_list":
                self.refresh_device_count(path)
            # 目录变了，依赖它的动态下拉（如 CRC 日期/设备）立即按新目录刷新
            self.refresh_dynamic_options()

    def refresh_device_count(self, path):
        """选择清单后立即校验并回显（FR-120 导入交互）。

        异常原因放进悬浮提示：只显示"异常 N 行"用户根本不知道该改什么
        （比如"清单里没有凭证列"这种一句话就能定位的问题）。
        同时通知主窗口把「设备总数」KPI 填上，设计稿口径就是
        「本次清单已加载」，不是等任务跑完才有值。
        """
        if not self._device_count_label:
            return 0, []
        from infra.device_loader import load_devices
        if self.device_list_no_credential:
            # 与工具运行口径一致：占位凭证引用，只按 IP 数清单
            devices, errors = load_devices(path,
                                           default_credential_ref="default")
        else:
            devices, errors = load_devices(path)
        count = len(devices)
        self.set_device_count(count, errors)
        cb = getattr(self, "on_device_count", None)
        if cb:
            try:
                cb(path, count, errors)
            except Exception:
                pass
        return count, errors

    def set_device_count(self, count, errors=None):
        """只回显计数（切工具复用缓存时用，不重读 Excel）。"""
        if not self._device_count_label:
            return
        errors = list(errors or [])
        text = "已加载 %d 台" % count
        if errors:
            text += "，%d 条提示" % len(errors)
        self._device_count_label.configure(
            text=text, bootstyle="warning" if errors else "success")
        try:
            if not self._device_count_label.winfo_ismapped():
                self._device_count_label.pack(anchor="w", pady=(3, 0))
        except Exception:
            pass
        tip = "\n".join(str(e) for e in errors[:8])
        if len(errors) > 8:
            tip += "\n… 还有 %d 条" % (len(errors) - 8)
        try:
            from ttkbootstrap.tooltip import ToolTip
            old = getattr(self, "_device_count_tip", None)
            if old is not None:
                old.toplevel.destroy()
                self._device_count_tip = None
            if tip:
                self._device_count_tip = ToolTip(self._device_count_label,
                                                 text=tip, delay=200)
        except Exception:
            pass

    # —— 校验与取值 ——
    def _disabled_by_dependency(self, spec):
        """该参数是否被 enabled_when 置灰（不适用）。"""
        deps = getattr(spec, "enabled_when", None)
        if not deps:
            return False
        for control_key, allowed in deps.items():
            var = self.vars.get(control_key)
            if var is None:
                continue
            label = str(var.get() or "")
            value = self._choice_map.get(control_key, {}).get(label, label)
            if value not in (allowed or []):
                return True
        return False

    def validate(self):
        """返回 (ok, errors)；errors 为 (key, 文案) 列表。"""
        errors = []
        for key in self.error_labels:
            self.error_labels[key].configure(text="")
            try:
                self.error_labels[key].grid_remove()
            except Exception:
                pass

        for spec in self.params:
            # 置灰的参数不参与校验：指定包数模式下「持续时长」是灰的，
            # 用户之前清空过它就不该再报「持续时长 必须为整数」
            if self._disabled_by_dependency(spec):
                continue
            value = self.vars[spec.key].get()
            if spec.type == "bool":
                continue
            if spec.required and not str(value).strip():
                self._show_error(spec, "必填")
                errors.append((spec.key, "%s 必填" % spec.label))
                continue
            if spec.type == "int":
                try:
                    iv = int(value)
                except ValueError:
                    self._show_error(spec, "必须为整数")
                    errors.append((spec.key, "%s 必须为整数" % spec.label))
                    continue
                if spec.min is not None and iv < spec.min:
                    self._show_error(spec, "不能小于 %d" % spec.min)
                    errors.append((spec.key, "%s 不能小于 %d" % (spec.label, spec.min)))
                elif spec.max is not None and iv > spec.max:
                    self._show_error(spec, "不能大于 %d" % spec.max)
                    errors.append((spec.key, "%s 不能大于 %d" % (spec.label, spec.max)))
            if spec.type in ("file", "device_list") and value and not os.path.exists(value):
                self._show_error(spec, "文件不存在")
                errors.append((spec.key, "%s 文件不存在" % spec.label))
        return (len(errors) == 0), errors

    def _show_error(self, spec, text):
        label = self.error_labels.get(spec.key)
        if label is None:
            return
        if text:
            label.configure(text=text)
            try:
                label.grid()          # 有错误才显示，占用一行
            except Exception:
                pass
        else:
            label.configure(text="")
            try:
                label.grid_remove()   # 无错误时收起，不占高度
            except Exception:
                pass

    def get_values(self):
        values = {}
        for spec in self.params:
            var = self.vars[spec.key]
            raw = var.get()
            if spec.type == "int":
                try:
                    values[spec.key] = int(raw)
                except (ValueError, TypeError):
                    values[spec.key] = spec.default if spec.default is not None else 0
            elif spec.type == "bool":
                # 容错：无论拿到 bool 还是 "true"/"false" 字符串都正确解析
                if isinstance(raw, str):
                    values[spec.key] = raw.strip().lower() in ("1", "true", "yes", "on")
                else:
                    values[spec.key] = bool(raw)
            elif spec.type == "choice":
                mapping = self._choice_map.get(spec.key, {})
                values[spec.key] = mapping.get(raw, raw)
            else:
                values[spec.key] = raw
        return values

    # —— 状态 ——
    def set_param_enabled(self, key, enabled):
        """启用/禁用单个参数控件（含其内部 Entry/Button）。"""
        widget = self.widgets.get(key)
        if widget is None:
            return
        self._apply_state(widget, "normal" if enabled else "disabled")

    def apply_dependencies(self, clear_disabled=False):
        """按 ParamSpec.enabled_when 置灰不适用的输入控件。

        典型场景：输入模式选择"单主机"时，多主机/网段/设备清单三个输入框
        禁用，避免"填了却不知道哪个生效"。

        clear_disabled=True 时，额外把"本次从启用变成禁用"的输入框清空
        （用户切模式留下的旧值会误导：明明切到多主机了，「主机或IP」还
        填着 1.1.1.1）。只在用户改了参数时传 True；切工具/恢复缓存时
        保持 False，否则刚恢复的值会被当成"不适用"清掉。
        """
        if getattr(self, "_clearing", False):
            return                      # 清空变量会再触发一次回调，防递归
        prev = getattr(self, "_enabled_state", {})
        now = {}
        to_clear = []
        for spec in self.params:
            deps = getattr(spec, "enabled_when", None)
            if not deps:
                continue
            ok = True
            for control_key, allowed in deps.items():
                var = self.vars.get(control_key)
                if var is None:
                    continue
                label = str(var.get() or "")
                # choice 的 var 存的是显示文本，映射回 value 再比
                value = self._choice_map.get(control_key, {}).get(label, label)
                if value not in (allowed or []):
                    ok = False
                    break
            now[spec.key] = ok
            self.set_param_enabled(spec.key, ok)
            if clear_disabled and prev.get(spec.key, True) and not ok:
                to_clear.append(spec.key)
        self._enabled_state = now
        if to_clear:
            self._clearing = True
            try:
                for key in to_clear:
                    var = self.vars.get(key)
                    if isinstance(var, tk.StringVar):
                        var.set("")
            finally:
                self._clearing = False

    def set_enabled(self, enabled):
        state = "normal" if enabled else "disabled"
        for spec in self.params:
            widget = self.widgets.get(spec.key)
            if widget is None:
                continue
            self._apply_state(widget, state)
        # 主窗口切工具/任务状态变化时会整体 set_enabled(True)，
        # 恢复后要重新套用条件启用，否则模式锁又被全部解锁
        if enabled:
            self.apply_dependencies()

    def _apply_state(self, widget, state):
        # 仅对容器 Frame 递归；叶子控件（Entry/Combobox/Spinbox/Button）直接 configure。
        # 注意：不能用 winfo_children() 判断容器，ttk.Entry 等叶子控件也有内部子部件。
        if isinstance(widget, ttk.Frame):
            for child in widget.winfo_children():
                self._apply_state(child, state)
            return
        try:
            widget.configure(state=state)
        except Exception:
            pass
