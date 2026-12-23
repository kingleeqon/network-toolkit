# network-toolkit 功能对账清单（Rust-UI 迁移验收基线）

> 用途：Rust UI 每实现一块，对照本清单打勾，确保「原 Python 功能全部保留」。
> 数据来源：对 `main.py` / `core/` / `infra/` / `tools/` / `ui/` 的静态提取。
> 分支：`Rust-UI`。原则：**Python 逻辑层（core/infra/tools/scripts）100% 原样保留，Rust 只重写 ui/ 层**。

## 图例
- ✅ 已在 Python 侧存在（迁移时保留即可，不需改）
- ⬜ Rust UI 待实现（逐项打勾）
- 状态列：`[ ]` 未开始 / `[x]` 已完成 / `[~]` 进行中

---

## 第一部分：框架级功能（core/ + main.py）

| # | 功能 | Python 侧位置 | Rust 侧待实现 | 状态 |
|---|---|---|---|---|
| F1 | 插件自动发现（丢 .py 即注册） | `core/registry.py` | ✅ 保留；Rust 读 manifest 生成工具树 | [x] |
| F2 | 工具白名单 fail-closed + DEV 绕过 | `core/registry.py` | ✅ 保留在 Python | [x] |
| F3 | 工具 id 冲突自动重命名 | `core/registry.py` | ✅ 保留 | [x] |
| F4 | 分类排序（CATEGORY_ORDER） | `core/registry.py` | Rust 按 category 渲染左侧树 | [x] |
| F5 | 任务引擎：Worker 线程 + Queue + 状态机 | `core/task_engine.py` | ✅ 保留；Rust 起子进程消费消息 | [x] |
| F6 | 8 种消息类型（log/progress/result/chart/hostscan/error/done/control） | `core/message.py` | Rust 按 type 分发到 UI；error 弹窗、done 兜底 KPI 已补齐，不再静默吞消息 | [x] |
| F7 | 取消任务（cancel_event） | `core/task_engine.py` | Rust 取消按钮 → Python 子进程 | [x] |
| F8 | 异常隔离 + 失败原因归类 | `core/errors.py` | ✅ 保留 | [x] |
| F9 | 并发执行 run_parallel | `core/task_context.py` | ✅ 保留 | [x] |
| F10 | 结果落盘 summary.json + result.json | `core/result_writer.py` | ✅ 保留 | [x] |
| F11 | 敏感字段脱敏（审计快照） | `core/errors.py` | ✅ 保留 | [x] |
| F12 | 审计日志 audit.log | `core/result_writer.py` | ✅ 保留 | [x] |
| F13 | 应用内定时调度（每工具独立时间点） | `core/scheduler.py` | Rust 做设置/总览界面 | [x] |
| F14 | Windows 计划任务流水线 | `scripts/daily_crc.py` | ✅ 保留（独立 CLI） | [x] |
| F15 | `--list-tools` / `--selftest` / `--cli` | `main.py` | ✅ 保留；新增 `--bridge` | [x] |
| F16 | 双通道连接 netmiko/paramiko/telnet | `infra/connector.py` | ✅ 保留 | [x] |
| F17 | DPAPI 凭证加密（Fernet 降级） | `infra/credential_store.py` | Rust 做管理界面，加密留 Python | [x] |
| F18 | 厂商配置单点维护 | `infra/vendor_profiles.json` | ✅ 保留 | [x] |
| F19 | 厂商识别 + CRC 提取 | `infra/vendor_parser.py` | ✅ 保留 | [x] |
| F20 | 设备清单导入 CSV/TXT/xlsx | `infra/device_loader.py` | Rust 做文件选择，解析留 Python | [x] |
| F21 | 日志按天轮转 + 保留30天 | `main.py` | ✅ 保留 | [x] |

## 第二部分：UI 框架功能（ui/ 层，需 Rust 复刻）

| # | 功能 | Python 侧文件 | Rust 侧实现要点 | 状态 |
|---|---|---|---|---|
| U1 | 主窗口 + 主题切换（深/浅） | `main_window.py` `theme.py` | egui/slint 双主题语义色板 | [x] |
| U2 | 左侧工具树 | `main_window.py` | 读 manifest 按分类渲染 | [x] |
| U3 | Schema 驱动参数表单 | `form_builder.py` (653行) | 按 ParamSpec.type 渲染 8 种控件 | [x] |
| U4 | 参数类型：text/password/int/bool/choice/file/dir/device_list | `form_builder.py` | 逐类型复刻 | [x] |
| U5 | 表单高级特性：ToolTip、双列自适应、span 跨列、multiline、enabled_when 联动置灰、options_provider 动态选项 | `form_builder.py` | ToolTip=help 文案；enabled_when 按 `{"控制key":[值列表]}` 原结构实现联动置灰（已单测）；multiline 复刻；动态选项经 `param_options` action 后台拉取（下拉显示 label、提交 value，⟳ 重拉对齐 refresh_dynamic_options）；span 以 egui Grid 两列等价实现 | [x] |
| U6 | 结果表：排序/筛选/导出 | `result_view.py` (505行) | 表格 + 状态分段筛选(全部/成功/失败) + 关键字查找 + 导出 CSV/Excel + 字号百分比 + 打开结果目录 | [x] |
| U7 | 失败行语义色（跟随主题） | `result_view.py` | 按 status 着色 | [x] |
| U8 | KPI 条（总数/成功/失败/耗时） | `main_window.py` | 顶部卡片 | [x] |
| U9 | 运行日志面板（等级配色） | `log_view.py` | 消费 log 消息 | [x] |
| U10 | 进度条 + 取消按钮 | `main_window.py` | 消费 progress 消息 | [x] |
| U11 | 图表网格卡片（放大/悬浮取值/导出） | `chart_view.py` (1094行) | 图表数据化 + egui_plot | [x] |
| U12 | 实时折线图（Ping） | `ping_chart.py` | 消费实时数据 | [x] |
| U13 | 网段扫描可视化（256格 + 点击深度扫描 + SMB开关） | `host_scan_view.py` (485行) | 消费 hostscan 消息 | [x] |
| U14 | 定时设置窗口 | `auto_task_dialog.py` (443行) | 设置界面，逻辑留 Python | [x] |
| U15 | 定时总览窗口（下次时间/状态/上次结果） | `schedule_overview.py` | 读 Python 调度状态 | [x] |
| U16 | 凭证管理窗口 | `credential_dialog.py` | 界面在 Rust，加密留 Python | [x] |
| U17 | 历史结果秒开（紧凑 JSON 索引） | `result_view.py` | 复用 Python 索引 | [x] |
| U18 | 运行时图标生成 | `icons.py` | egui Painter 矢量绘制 21 种图标（24x24 设计稿对齐 `_STROKE=1.8`），随主题换色、无位图资源；顶栏/运行/取消/导出/历史按钮已接入 | [x] |
| U19 | 高分屏 DPI 感知（125%~175%） | `dpi.py` | egui 原生缩放 | [x] |
| U20 | 双标签页策略（按 output_tabs 渲染） | `main_window.py` | 按工具声明渲染 tab | [x] |
| U21 | wip 工具提示后允许运行（双 UI 策略统一，第二批 F1） | `main_window.py`/`app.rs` | 提示风险+允许运行，不再硬拦 | [x] |

## 第三部分：13 个业务工具（另有演示工具 demo_scan，注册共 14 个）（参数 + 输出，Rust 表单/表格须逐项匹配）

> 以下每个工具的参数（ParamSpec）与结果列（result_columns）均已在 Python 侧实现（✅ 保留）。
> Rust 侧需：① 按参数渲染表单；② 按 output_tabs 渲染输出标签页；③ 按 result_columns 渲染结果表。

### 采集分析类

| 工具 id | 名称 | 参数（key: type, 默认/范围） | 结果列数 | 输出标签页 |
|---|---|---|---|---|
| `batch_backup` | 设备配置备份 | devices:device_list(必); concurrency:int(10,1-50); timeout:int(30,5-300); archive_dir:dir | 7 | 默认(result/log/summary) |
| `crc_compare` | 接口CRC对比分析 | auto_root:dir; yesterday_dir:dir; today_dir:dir; out_dir:dir | 9 | result/log/summary |
| `crc_trend` | CRC趋势分析 | history_dir:dir(可选,留空默认output/crc_compare); date:choice(动态,跟随历史目录); show_global:bool(T); show_worsening:bool(T); worsen_days:int(3,2-30); show_vendor:bool(F); show_device:bool(F); device:choice(动态,跟随历史目录); max_devices:int(5,1-30); show_trend:bool(F); iface:text; top_n:int(20,1-100); log_axis:bool(T) | 3 | chart/log/summary |
| `iface_collect` | 接口信息采集 | devices:device_list(必); concurrency:int(5,1-50); timeout:int(40,5-300); archive_dir:dir; backup_config:bool(F); backup_dir:dir | 7 | 默认 |
| `iface_desc` | 接口描述采集 | devices:device_list(必); concurrency:int(10,1-50); timeout:int(30,5-300) | 6 | 默认 |
| `demo_scan` | 演示：批量模拟采集 | count:int(20,1-200); concurrency:int(10,1-50); fail_rate:int(15,0-100) | 6 | 默认 |

### 检测类

| 工具 id | 名称 | 参数 | 结果列数 | 输出标签页 |
|---|---|---|---|---|
| `host_scan` | 网段存活IP扫描 | network:text(必,192.168.1.0/24); timeout_ms:int(600,100-3000); concurrency:int(64,1-256); ttl:int(255,1-255) | 7 | hostscan/result/log/summary |
| `ping_check` | 批量 Ping 检测 | target_mode:choice(单主机/多主机/网段/设备清单); single_target:text; multi_targets:text(multiline,span2); cidr:text; devices:device_list; engine:choice(系统ping/pythonping); run_mode:choice(指定包数(默认)/持续ping); packet_size:int(64,32-1024); ttl:int(255,1-255); timeout_ms:int(500,100-2000); interval_ms:int(1500,100-10000); dns_attempts:int(3,1-5); chart_refresh_ms:int(500,100-5000); duration_sec:int(60,1-3600); packet_count:int(4,1-20); concurrency:int(20,1-100) | 16 | result/chart/log/summary |

### 解析类 / 会话管理类 / 检查类 / 工具类

| 工具 id | 名称 | 参数 | 结果列数 | 备注 |
|---|---|---|---|---|
| `ip_extract` | 接口IP/管理口提取 | folder:dir(必); mode:choice(接口地址/管理环回口) | 10 | 含相对路径列；管理/环回分行 |
| `session_extract` | 会话信息提取 | folder:dir(必); mode:choice(主机信息/仅文件名) | 8 | 含相对路径/协议/端口列 |
| `session_rename` | 会话Hostname修改 [wip] | folder:dir(必); manifest:file(必) | 5 | |
| `session_sync` | 会话配置同步 [wip] | base_file:file(必); folder:dir(必) | 5 | 含「未同步字段」列 |
| `zte_check` | 中兴交换机合规检查 | devices:device_list(必); concurrency:int; timeout:int; snmp_acl:text(2333); desc_prefixes:text; unused_desc:text; iface_types:text; check_snmp/check_desc:bool | 7 | 规则参数化；逐接口明细多行；合规结论在「检查结果」列 |
| `ip_calc` | IP/CIDR转换计算 | input_text:text(multiline); input_file:file（二选一） | 7 | 单IP/CIDR/掩码/起止范围/分隔符/注释 |

> **wip 工具说明（第二批更新）**：`iface_desc`/`ip_extract`/`zte_check`/`ip_calc`/`session_extract` 已完善并有回归测试覆盖，摘掉 wip 标记。仍标 wip 的只有写文件类 `session_rename`/`session_sync`（待真实 SecureCRT 样本校准字段键名与 dry-run 验证）。双 UI 策略统一为「提示风险 + 允许运行」，不再硬拦。**任何工具都不删除、不静默丢弃**。

## 第四部分：跨进程契约（bridge 层，新增）

| # | 契约 | 状态 |
|---|---|---|
| B1 | `--bridge <tool_id>` 入口：复用 run_cli 的参数解析 + TaskEngine | [x] |
| B2 | emit → stdout 逐行 JSON（Message 序列化） | [x] |
| B3 | 参数经 stdin 首行 JSON；取消走取消文件（NTK_CANCEL_FILE，stdin 须关闭防 pandas 卡死），Python 回 cancelling 确认、终态 CANCELLED/退出码 3 落盘，60 秒宽限到期才强杀 | [x] |
| B4 | chart 消息数据化（Figure → 结构化数据，解决跨进程不可传对象） | [x] |
| B5 | hostscan 消息透传（纯数据，本就可序列化） | [x] |
| B6 | `--list-tools --json` 导出 manifest（工具 + ParamSpec + output_tabs） | [x] |

---

## 完成度统计

- 框架级功能：21 项
- UI 框架功能：21 项
- 工具：13 个业务 + 1 个演示（注册共 14 个）（参数总计 约 70+ 个字段）
- 跨进程契约：6 项

**总计约 61 个功能点 + 70+ 参数字段。Rust UI 完成一项，把对应 `[ ]` 改为 `[x]`。**

---

## 补测与修复记录（Win 环境回归，第二轮）

用户反馈"很多功能测试不出结果、省去了便捷操作"，逐项对照原 Python UI 后补齐：

| # | 问题 | 根因 | 修复 |
|---|---|---|---|
| R1 | 点运行无反应、错误看不见 | Python 的 `error`/`done` 消息在 Rust `drain_events` 里被整个吞掉 | 补 `as_error`/`as_done` 解析：error 弹窗+日志，done 兜底 KPI；control=FAILED 且无 error 时也弹窗。加单测锁死 |
| R2 | 文件/清单只能手打路径 | 省去了原 `form_builder` 的"选择…"按钮 | 自绘 egui 文件/目录选择器（不引 rfd，守 Win7 兼容）；std::fs 列目录、进子目录、回填 |
| R3 | 路径填错也没提示 | 运行前无校验 | 把校验规则做成 `ParamSpec::validate_value`（跨平台可单测）：必填/整数范围/文件存在；填错本地就弹"参数有误" |
| R4 | 设备清单不回显台数 | 省去了 `refresh_device_count` | 新增 `device_list_preview` bridge action + 表单下方"已加载 N 台/提示"回显 |
| R5 | 输入模式切换不置灰无关输入框 | `enabled_when` 结构读错（当成 `{key/op/value}`，实际是 `{控制key:[值列表]}`） | 按原结构重写并抽成 `ParamSpec::enabled_by`（单测覆盖 ping 联动） |
| R6 | wip 工具点了完全不跑 | `start_run` 硬拦 wip | 保留提示徽标但允许运行——bridge 实测这些工具都能出结果 |
| R7 | 结果表缺便捷操作 | 只做了关键字筛选+CSV 导出 | 补状态分段筛选、导出 Excel、打开结果目录、字号百分比显示 |
| R8 | 全局字号/全屏/搜索缺失 | 未复刻 | 顶栏补 A+/A-（ctx zoom）+ 全屏切换；侧栏补工具搜索框 |

**本轮验证**：Rust 单测 11 项全过（含 error/done、validate、enabled_when 新增用例）；14 个工具在 GBK 编码下 bridge 端到端全通过、消息流完整；Windows 交叉编译 release 成功、无 UCRT/Vulkan 依赖；Xvfb 真渲染确认中文无乱码、新控件到位。

---

## 补测与修复记录（Win 环境回归，第三轮）

上一轮补完后继续在 Xvfb 里真跑界面，又挖出一层更致命的问题和几处没验证到的 bug：

| # | 问题 | 根因 | 修复 |
|---|---|---|---|
| R9 | **点运行手一停就永远没结果** | egui 事件驱动，无输入不重绘 → `update` 不跑 → `drain_events` 收不到子进程已写入 channel 的消息，界面冻在点下去那一帧 | 运行中/后台线程待收时 `ctx.request_repaint_after(60ms)` |
| R10 | 「已加载 N 台」从不显示 | `call_action` 成功返回的已是 `payload.data`，`drain_preview` 又去查 `ok` 字段，永远判失败 | 直接用返回值，去掉多余的 ok 判断 |
| R11 | 「选择…」按钮和回显被挤出可视区 | `available_width() - 62`，Grid 单元格里 available_width 是整列剩余宽度 | `clamp(120, 430)`，回显文案缩短，异常详情放悬浮提示 |
| R12 | 两个弹窗叠加看不清 | wip 提示与参数校验弹窗同时渲染 | 其他弹窗开着时 wip 提示让位 |
| R13 | 跑完停在空页以为没出图 | 未复刻 `_select_best_tab` | `pick_best_tab`：网段扫描 > 图表 > 结果 > 日志 |
| R14 | 无收起参数、图表无法放大 | 未复刻 `toggle_form_pane` / 卡片 ⤢ | 标题右侧"收起/展开参数"；图表卡片"放大/还原"（高 220→420） |
| R15 | 日志不能导出、不能清空 | 未复刻 `log_view` 工具栏 | 日志页补行数、清空、导出（落 output/<工具>/run_<ts>.log） |
| R16 | 参数区右侧历史结果面板整个缺失 | 只写了 `load_result_files` 从未渲染 | 补面板：按工具 `result_files_param` 扫目录（后台线程）、双击载入、刷新/打开目录；新增 `tool_list_files`/`tool_load_file`/`open_path` action |
| R17 | 无 F11/Esc 快捷键 | 未复刻 `bind_all` | 补 F11 全屏、Esc 退全屏（有弹窗时让弹窗处理） |
| R18 | 失败弹窗只说"查看日志" | 兜底文案过于笼统 | 把最后一条 ERROR 日志原文放进弹窗 |

**本轮验证**：Xvfb 真渲染 + 自动运行逐张截图核对——demo_scan 8 台结果上表、状态筛选（失败仅剩失败行）、crc_trend 造三天历史出两张条形图并自动切图表页、必填为空弹校验窗、FAILED 弹窗带错误原文、设备清单 3 台回显完整、收起参数与放大按钮均生效。单测 11 项过，14 工具 GBK e2e 全过，Windows release 无 UCRT/Vulkan。
