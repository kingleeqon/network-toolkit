<p align="center">
  <img src="docs/images/banner.png" alt="网络运维工具箱 · Network Operations Toolkit" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.8.10-3776AB?logo=python&logoColor=white" alt="Python 3.8.10">
  <img src="https://img.shields.io/badge/Platform-Windows-0078D6?logo=windows&logoColor=white" alt="Windows">
  <a href="https://github.com/kingleeqon/network-toolkit/actions/workflows/windows-test.yml"><img src="https://github.com/kingleeqon/network-toolkit/actions/workflows/windows-test.yml/badge.svg" alt="Windows CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green" alt="License: MIT"></a>
  <a href="https://github.com/kingleeqon/network-toolkit/stargazers"><img src="https://img.shields.io/github/stars/kingleeqon/network-toolkit?style=social" alt="GitHub stars"></a>
</p>

<p align="center"><b>把零散运维脚本整合为可视化工具箱：新脚本按契约包装后自动出现在界面上，不用改主程序。</b></p>
<p align="center"><i>Consolidates scattered network-ops scripts into a visual toolbox — drop in a script following the contract and it appears in the UI automatically.</i></p>
<p align="center"><a href="#chinese">🇨🇳 中文</a> · <a href="#english">🇬🇧 English</a></p>

## 📸 长什么样

<p align="center">
  <img src="docs/images/screenshot-crc-rank.png" alt="CRC 差值排行" width="49%">
  <img src="docs/images/screenshot-ping.png" alt="Ping 延迟走势" width="49%">
</p>
<p align="center"><sub>左：CRC 差值排行（前三名红橙黄突出） · 右：批量 Ping 延迟走势（示例数据）</sub></p>

<p align="center">
  <img src="docs/images/screenshot-crc-trend.png" alt="CRC 走势" width="72%">
</p>
<p align="center"><sub>单接口 CRC 走势：每日差值 + 区间累计增量，一眼看出持续恶化（示例数据）</sub></p>

## 🧰 它能干什么（14 个工具）

| 分类 | 工具 | 用途 | 状态 |
|---|---|---|---|
| 采集分析 | 接口CRC对比分析 | 两天接口日志对比，找出 CRC 增长接口 | ✅ |
| 采集分析 | CRC趋势分析 | 多日排行/持续恶化/走势，仪表盘图表 | ✅ |
| 采集分析 | 接口信息采集 | 批量采集 7 家厂商接口状态与计数 | ✅ |
| 采集分析 | 接口描述采集 | 批量采集接口描述，聚合口不丢行 | ✅ |
| 采集分析 | 设备配置备份 | 批量备份运行配置，归档防撞名 | ✅ |
| 检测 | 批量 Ping 检测 | 多目标延迟/丢包实时图表 | ✅ |
| 检测 | 网段存活IP扫描 | 网段存活主机快速扫描 | ✅ |
| 解析 | 接口IP/管理口提取 | 从配置日志提取 IP 与管理口 | ✅ |
| 解析 | 会话信息提取 | 提取 SecureCRT 会话协议/端口 | ✅ |
| 检查 | 中兴交换机合规检查 | SNMP/描述等合规项批量核查 | ✅ |
| 工具 | IP/CIDR转换计算 | 多行输入批量换算与导出 | ✅ |
| 会话管理 | 会话Hostname修改 | 批量改 SecureCRT 会话名 | 🚧 开发中 |
| 会话管理 | 会话配置同步 | 会话字段批量同步 | 🚧 开发中 |
| 示例 | 演示：批量模拟采集 | 不连设备跑通全链路的插件模板 | ✅ |

## 📥 下载（推荐）

到 [**Releases 页面**](https://github.com/kingleeqon/network-toolkit/releases) 下载 `network-toolkit-<版本>-windows.zip`（GitHub Actions 在 Windows 真机自动编译打包），解压后：

1. 安装 Python 3.8.10（勾选 Add Python to PATH）
2. 在解压目录执行 `pip install -r requirements.txt`
3. 双击 `network-toolkit-ui.exe`，或 `python main.py`

## 🚀 30 秒上手（源码）

```bash
git clone https://github.com/kingleeqon/network-toolkit.git
cd network-toolkit
pip install -r requirements.txt
python main.py --selftest   # 无界面冒烟：不连设备验证全链路
python main.py              # 启动 GUI
```

## ✨ 为什么不一样

- 🔌 **插件式接入** — 丢一个 `.py` 进 `tools/` 即自动注册，不用改主程序
- 🔐 **凭证不落盘** — Windows DPAPI 加密（Fernet 降级），工具只拿引用不碰明文，参数不进进程命令行
- 🌐 **7 家厂商双通道** — 华为/华三/中兴/思科/锐捷/烽火/迪普，netmiko/paramiko/telnet 自动切换，主机密钥 TOFU 防中间人
- ⏰ **双套定时** — 应用内调度 + Windows 计划任务流水线，凌晨自动跑 CRC 对比
- 📊 **仪表盘图表** — 排行前三名突出、负数轴钉 0、计数器重置单独标注，CLI 自动落盘 PNG
- 🪟 **Windows 真机 CI** — 每次推送在 windows-2022 + Python 3.8 上跑 170 个测试与 DPAPI/Ping/CRC 冒烟，编码坑提前抓
- 🦀 **双 UI** — Python tkinter 与 Rust egui 共用同一工具契约

## 🗺️ Roadmap

| 计划 | 说明 |
|---|---|
| 地址扫描与信息采集 | 网段资产发现补齐 |
| 结果统计页 | 跨任务汇总与趋势总览 |
| 参数模板 | 常用参数一键套用 |
| 失败项重试 | 只重跑失败设备 |
| exe 打包 | 免 Python 环境分发 |
| 会话工具转正 | 真实 SecureCRT 样本校准后摘掉「开发中」 |

> 明确不做：账号权限、Web 版、配置下发。工具只做采集与分析，登录设备请用只读账号并确认授权。

如果这个工具箱帮你省了时间，点个 ⭐ Star 是对作者最好的鼓励。

---

<a name="chinese"></a>

## 🇨🇳 中文文档

### ✨ 特性

- 🔌 **插件式接入** — 丢一个 `.py` 进 `tools/` 即自动注册，重启即可见
- 🔐 **凭证不落盘** — Windows DPAPI 加密（Fernet 降级），工具只拿引用不碰明文
- 🌐 **双通道连接** — netmiko / paramiko 按厂商自动切换，覆盖 7 家设备
- ⏰ **双套定时** — 应用内调度（每工具独立时间点）+ Windows 计划任务（系统级流水线）
- 🧩 **14 个注册工具**（13 个业务工具 + 演示工具）— 采集 / 备份 / CRC 对比 / 趋势 / 会话管理 / 合规检查 / Ping / 网段扫描
- 🎨 **双主题 UI** — 深色 / 浅色语义色板，高分屏自适应，运行时生成图标
- 📊 **秒开历史结果** — 紧凑 JSON 索引 + 分帧渲染，几千行结果不卡顿

<details>
<summary>📑 目录 / Table of Contents</summary>

- [1. 环境](#1-环境)
- [2. 运行](#2-运行)
- [3. 目录结构](#3-目录结构)
- [4. 如何接入一个新工具](#4-如何接入一个新工具照抄-demo_scanpy)
- [5. 踩坑清单](#5-踩坑清单写工具前必读)
- [6. 连接层说明](#6-连接层说明双通道)
- [7. 当前版本范围](#7-当前版本范围)
- [English Documentation](#english)

</details>

## 1. 环境

- 目标环境：**Python 3.8.10**（与现有脚本一致，不要升级）
- 安装依赖（缺哪个装哪个，全部可选）：

```bash
pip install -r requirements.txt            # 运行依赖
pip install -r requirements-optional.txt   # 可选增强（pythonping 等）
```

> 依赖都是可选的：没装 netmiko/paramiko 也能启动界面，只是连接类工具会提示依赖缺失；
> 没装 openpyxl 时 Excel 导入不可用、导出自动降级为 CSV。

## 2. 运行

```bash
python main.py              # 启动 GUI
python main.py --list-tools # 列出已注册工具与加载错误
python main.py --selftest   # 无界面冒烟：验证队列/并发/异常隔离/落盘/清单导入
python main.py --cli <tool_id> key=value ...  # 无界面运行指定工具（参数 key=value）
python scripts/prune_output.py               # 清理 output/ 过期任务目录（默认干跑）
python scripts/backfill_crc_index.py         # 给历史 CRC 结果补生成 .json 索引（秒开）
python -m unittest discover -s tests -v     # 跑入库回归测试（脱敏样本）
```

首次建议先跑 `--selftest`：它用内置的**演示工具**（不连真实设备）跑完整链路，
输出形如 `✅ 自检通过：全链路可跑通（队列/并发/失败隔离/落盘/清单导入）`。

### 日志在哪

| 想知道什么 | 看哪里 |
|---|---|
| 整个程序跑过什么、有没有报错 | **`logs/app.log`**（按天切分备份 `app.log.YYYYMMDD`，保留 30 天） |
| 某一次运行为什么失败 | `output/<工具id>/<时间戳>_<任务id>/run.log`（+ `error.log` / `summary.json`） |
| 全局跑过哪些任务（审计） | `%APPDATA%\NetworkToolkit\audit.log`（每行一条 JSON） |
| 每日流水线 | `logs/daily_crc_YYYYMMDD.log` |
| 定时任务实时输出 | 界面「运行日志」标签（子进程自身的日志仍写在自己的任务目录） |
| 设备侧采集/备份产物 | 你配置的归档目录：`<根>/<日期>/<设备>.log` / `.cfg` / `error_log.txt` |

`logs/` 与 `output/` 都不入库；`app.log` 在**双击启动（无控制台）**时同样会记录，
这是现场排查的第一入口。

### 定时执行：两套机制，别搞混

| 机制 | 入口 | 适用场景 |
|---|---|---|
| **应用内调度**（`core/scheduler.py`） | 界面右上角「定时任务总览」→ 每个工具各设一个时间点 | 程序开着时到点自跑；每个工具都能设，改参数自动同步进快照 |
| **Windows 计划任务**（`scripts/daily_crc.py`） | 下面的命令行 / `install_task.bat` | 程序不用开着，系统级每天定点跑「采集+备份+CRC 对比」整条流水线 |

两者互不影响：应用内调度在 `scripts/schedules.json` 存配置（不入库），
Windows 计划任务由系统自己管。定时任务都是**子进程**跑（`--cli`），
输出回流到界面「运行日志」，结果落各自任务目录。Rust 界面开着时由
常驻调度进程（`main.py --scheduler-daemon`，界面自动拉起/关掉）负责
到点触发，顶栏显示「定时：就绪/运行中」，「定时任务总览」里能看
调度日志；多个界面同时开只许一个触发，不会重复跑。

### 每日自动跑「接口采集 + 配置备份 + CRC 对比」（Windows 计划任务）

**图形操作**：右上角「定时任务」按钮 → 选设备清单 / 日志目录 / 每天几点 → 
「保存配置」→「立即执行一次」验证 →「注册定时任务」。不用改 JSON。

```
读设备清单(Excel)
  └─ 登录每台设备（一次登录取两份）
       ├─ 接口回显 → <接口日志根>/<YYYY-MM-DD>/<设备名>.log
       └─ 设备配置 → <配置备份根>/<YYYY-MM-DD>/<设备名>.cfg
  └─ 取最新两个日期目录做 CRC 对比 → output/crc_compare/<时间戳>/result.xlsx
```

接口数据和配置是**两个文件**（`.log` / `.cfg`，分两个目录），但**只登录一次设备**：
接口命令和配置命令在同一个会话里先后发。

配置备份失败**不阻断** CRC 对比（对比只依赖 `.log`），但退出码会返回 `6`，
方便从计划任务的"上次结果"里看出问题。

```bat
rem 1) 改配置（设备清单路径、日志归档根目录）
notepad scripts\daily_config.json

rem 2) 先看会做什么，不连设备
python scripts\daily_crc.py --config scripts\daily_config.json --dry-run

rem 3) 手动跑一次
python scripts\daily_crc.py --config scripts\daily_config.json

rem 4) 注册成每天 08:30 自动跑
scripts\install_task.bat scripts\daily_config.json 08:30

rem 取消
scripts\install_task.bat --remove
```

`daily_config.json` 只有四项要改：

| 键 | 含义 |
|---|---|
| `devices` | 设备清单 xlsx/csv/txt。表头：`设备名称 / 厂商 / IP / 用户名 / 密码`（可选 `enable password`、`port`） |
| `archive_root` | 接口日志根目录，脚本自动建 `<root>/<日期>/` |
| `backup_enabled` / `backup_root` | 是否顺带备份配置、备份根目录（写 `<设备名>.cfg`） |
| `concurrency` / `timeout` | 并发设备数、单条命令超时 |

行为说明：
- **不假设"今天"这个日期** —— 从目录名解析日期（`2026-10-29` / `20261029` 都认），
  取最新两个目录当「今日/昨日」，采集晚一天也照样能比。
- 采集成功 0 台时**不会**往下跑对比（避免写入空结果）；退出码 `3`。
- 同一天重复触发自动跳过（`--force` 强跑）；日志在 `logs\daily_crc_YYYYMMDD.log`。
- 退出码：`0` 全成功 / `2` 日期目录不足两个 / `3` 采集失败 / `4` 对比失败 / `5` 配置有误 /
  `6` 配置备份失败（其余成功）。
- 手工跑采集时，在「接口信息采集」里填「按日期归档目录」即可，效果一样。

跑完之后「CRC趋势分析」直接读这些历史，攒够 2 天就能出走势图。历史不在默认
`output/crc_compare` 时，在「历史对比目录」手动选择即可（可选历史根目录、单个
日期目录、output 目录或项目根目录，日期/设备下拉会按所选目录刷新）。

### 高分屏（3K 屏，125%~175% 缩放）

界面在 `Window()` 创建之前先声明 Windows DPI 感知（`ui/dpi.py`），
Tk 随后会用真实 DPI 自算 `tk scaling`（dpi/72），文字与控件均按矢量重绘、
不会发糊。切换显示器拖窗时 Tk 8.6.9 无法自动重算 —— 请关闭后重新打开窗口。
"关于"窗口里会显示当前实测 DPI 与 scaling，便于排查。

## 3. 目录结构

```
network-toolkit/
├── main.py                 # 入口（GUI / 自检 / 列工具）
├── tool_allowlist.json     # 工具白名单（只有登记的模块才加载）
├── core/                   # 框架层（与业务无关）
│   ├── message.py          # 消息契约：MsgType / ItemStatus / 中文文案
│   ├── tool_base.py        # Tool 契约：BaseTool / ParamSpec
│   ├── registry.py         # 注册中心：扫描 tools/ 自动加载
│   ├── task_engine.py      # 任务引擎：Worker 线程 + Queue + 状态机
│   ├── task_context.py     # TaskContext + run_parallel（并发/取消/异常隔离）
│   ├── result_writer.py    # 输出目录、summary.json、导出、审计日志
│   ├── errors.py           # 异常→失败原因映射（netmiko→paramiko→标准库）
│   ├── exit_codes.py       # 退出码统一定义（CLI_* / 流水线两套语义）
│   ├── params.py           # 参数归一化统一入口（CLI/bridge/调度按 ParamSpec 校验）
│   ├── textio.py           # 编码与原子落盘（GBK 自适应/Excel 公式注入防护）
│   ├── bridge.py           # Rust UI 桥接：消息流 JSON 化（协议行纯 ASCII）
│   ├── bridge_actions.py   # Rust UI 管理命令（定时/凭证/历史/自检）
│   ├── chart_data.py       # 图表数据化（Figure → 结构化数据过桥）
│   ├── scheduler.py        # 应用内定时调度器（每工具一个时间点，子进程执行）
│   └── scheduler_daemon.py # 常驻调度 sidecar（Rust 界面开着时到点触发）
├── infra/                 # 基础设施层
│   ├── connector.py        # 双通道：netmiko / paramiko（+ telnetlib）
│   ├── credential_store.py # 凭证加密（DPAPI 优先，Fernet 降级）
│   ├── vendor_profiles.py  # 厂商适配加载器，配置见 vendor_profiles.json
│   ├── vendor_parser.py    # 厂商识别 + 配置解析 + CRC 提取（离线文本解析）
│   ├── ini_utils.py        # SecureCRT .ini 读写/字段提取/备份
│   ├── ip_utils.py         # IP/掩码/CIDR 转换（纯函数）
│   ├── naming.py           # 归档文件名规则（<根>/<日期>/<设备名>.<后缀>）
│   ├── crc_history.py      # CRC 历史趋势库（扫描 output 按天聚合 + 紧凑索引）
│   ├── output_prune.py     # output/ 生命周期管理（只删过期任务目录，默认干跑）
│   ├── device_loader.py    # Excel/CSV/TXT 清单导入与校验
│   ├── host_scan.py        # 网段存活扫描与深度探测
│   └── ping_runner.py      # Ping 双引擎（系统 ping / pythonping）
│   └── vendor_profiles.json# 厂商命令集/驱动/特殊设备名单（现场唯一维护点）
├── ui/                    # 界面层（tkinter + ttkbootstrap 主题层）
│   ├── dpi.py              # 高 DPI 感知（3K 屏 125%~175%；必须在 Tk 创建前调用）
│   ├── theme.py            # UI 设计系统 v0.2：双主题语义 token + 图标映射
│   ├── widgets.py          # 自绘组件：圆角卡片/进度条/分段控件/页签
│   ├── icons.py            # Pillow 运行时画线性图标（不落盘、带缓存）
│   ├── chart_view.py       # matplotlib 图表网格卡片（放大/悬浮取值/导出）
│   ├── toggle_style.py     # 拨钮配色（开=青 #00d4ff / 关=灰）
│   ├── main_window.py      # 主窗口、主题切换、控件状态机、after 轮询
│   ├── form_builder.py     # Schema 驱动表单生成（ToolTip 帮助提示、双列自适应）
│   ├── result_view.py      # 结果表（排序/筛选/导出；失败行使用主题语义色）
│   ├── log_view.py         # 运行日志（等级配色跟随主题）
│   ├── host_scan_view.py   # 网段扫描 256 格可视化
│   ├── ping_chart.py       # Ping 延迟图表
│   ├── auto_task_dialog.py # 「定时任务」设置窗口（应用内到点自跑）
│   ├── schedule_overview.py# 「定时任务总览」窗口（下次时间/运行状态/上次结果）
│   └── credential_dialog.py# 凭证管理窗口（DPAPI 加密，明文不落盘）
├── tools/                 # 工具插件目录：丢一个文件进去即可
│   ├── demo_scan.py        # 演示工具（无需真实设备）
│   ├── batch_backup.py     # 批量备份配置（真实样板）
│   ├── iface_collect.py    # 接口信息采集（迪普/烽火等）
│   ├── iface_desc.py       # 接口描述采集
│   ├── crc_compare.py      # 接口 CRC 对比分析（今 vs 昨）
│   ├── crc_trend.py        # CRC 趋势分析（走势图/排行条形图）
│   ├── ip_extract.py       # 接口IP/管理口/环回口提取
│   ├── ping_check.py       # 批量 Ping 检测（可达性/丢包/延迟/抖动）
│   ├── host_scan.py        # 网段存活 IP 扫描（256格可视化 + 点击深度扫描）
│   ├── ip_calc.py          # IP/CIDR 转换计算
│   ├── session_extract.py  # 会话信息提取
│   ├── session_rename.py   # 会话 Hostname 批量修改
│   ├── session_sync.py     # 会话配置项同步（密码等）
│   └── zte_check.py        # 中兴交换机合规检查
├── scripts/               # 独立脚本（定时/维护，不进界面工具列表）
│   ├── daily_crc.py        # 每日流水线：采集+备份+CRC 对比（Windows 计划任务用）
│   ├── install_task.bat    # 注册/取消 Windows 计划任务
│   ├── prune_output.py     # 清理过期任务目录（默认干跑）
│   ├── backfill_crc_index.py# 给历史 xlsx 批量补 .json 索引（秒开）
│   └── push_via_api.py     # 通过 GitHub API 推送（内部脚本）
├── rust-ui/                # Rust egui 界面（驱动 Python 逻辑，见 rust-ui/README.md）
├── docs/                   # 功能清单等文档
├── tests/                  # 入库回归测试（脱敏样本，unittest 可跑）
└── output/                # 结果输出：output/{tool_id}/{时间戳}_{task}/...

> `tests/` 是入库的脱敏样本回归测试（unittest/pytest 均可跑），不连真实设备。
> 它不属于程序本体，运行完全不依赖。
```

## 4. 如何接入一个新工具（照抄 demo_scan.py）

```python
from core.tool_base import BaseTool, ParamSpec


class MyTool(BaseTool):
    id = "my_tool"                     # 唯一，决定结果目录名
    name = "我的工具"
    version = "1.0.0"
    category = "采集类"

    params = [
        ParamSpec(key="devices", label="设备清单", type="device_list", required=True),
        ParamSpec(key="concurrency", label="并发数", type="int", default=10, min=1, max=50),
    ]

    result_columns = ["IP", "设备名", "状态", "耗时(ms)", "失败原因"]

    def run(self, params, ctx, emit):
        devices = ctx.load_devices(params["devices"])

        def worker(dev):                     # 只写单台逻辑，异常不用管
            with ctx.open_session(dev, timeout=30) as s:
                text = s.send("display version")
            return [dev.ip, dev.hostname, "", 100, ""]   # 5 项，对应 5 列

        ctx.run_parallel(devices, worker, result_columns=self.result_columns,
                         max_workers=params["concurrency"])
        emit("done", {"summary": {"total": len(devices)}})
```

再把模块名 `my_tool` 加进项目根的 `tool_allowlist.json` → **重启工具箱**即可在左侧看到它。
未登记的 `.py` 不会被加载（防止丢一个文件就执行任意代码）；白名单缺失或损坏时拒绝加载全部工具。
开发调试可临时设 `NETWORK_TOOLKIT_DEV=1` 绕过白名单。这是软约束，硬防护需代码目录只读 ACL。

参数类型支持：`text / password / int / bool / choice / file / dir / device_list`。

## 5. 踩坑清单（写工具前必读）

| # | 坑 | 正确做法 |
|---|----|----------|
| 1 | 在 Worker 线程里改界面控件 | **禁止**。只用 `emit()` / `ctx.log()`，界面由主线程更新 |
| 2 | `row` 长度与 `result_columns` 不一致 | 必须等长，否则该行被丢弃并记 ERROR |
| 3 | 自己 try/except 后 continue，导致失败项没进结果表 | 异常直接往外抛，`run_parallel` 会自动隔离并归类原因 |
| 4 | 自己建线程池 | 用 `ctx.run_parallel`，它已内置并发、取消检查、异常隔离 |
| 5 | 用 `list[str]` / `int \| None` | Python 3.8 不支持，必须用 `List[str]` / `Optional[int]` |
| 6 | 自己读凭证文件 | 用 `ctx.get_credential(ref)`；凭证永不明文落盘 |
| 7 | 往结果目录外写文件 | 只写 `ctx.output_dir` 与 `ctx.raw_dir` |
| 8 | 「状态」「失败原因」两列自己填 | 框架会覆盖成统一中文文案，工具填空字符串即可 |
| 9 | 长循环/分阶段重活不查取消 | 循环与阶段边界查 `ctx.cancelled()`，取消就尽快返回（引擎判 CANCELLED 并落盘），别再写 Excel/画图；并发项用 `run_parallel` 已内置 |

## 6. 连接层说明（双通道）

`ctx.open_session()` 对工具屏蔽差异，通道由 `infra/vendor_profiles.json` 决定：

| 通道 | 触发 | 适用 |
|------|------|------|
| netmiko | `driver: netmiko`（默认），协议 ssh | 华为/华三/中兴/思科/锐捷，自动处理分页与 enable |
| paramiko | `driver: paramiko` | 烽火/迪普，自建分页处理 |
| telnetlib | 设备 `protocol: telnet` | Python 3.8 标准库内置 |

**新增厂商**：改 `vendor_profiles.json` 即可（填 `cmds`、`paging`、`driver`、`netmiko_device_type`），不改代码。

### 各厂商采集命令与特殊处理

命令与特殊逻辑**全部来自现场实测脚本**：
`D://test//object//InterfaceCollectAndanalysis&comparison//netmiko_SSH_device_system.py`（接口采集）
与 `D://test//object//BackupConifg//netmiko_SSH.py`（配置备份）。

| 厂商 | 通道 | 接口采集 | 配置备份 | 登录后关分屏 |
|------|------|----------|----------|--------------|
| 华为 | netmiko | `display interface` | `display current-configuration` | `screen-length 0 temporary` |
| 华三 | netmiko | `display interface` | `display current-configuration` | — |
| 中兴 | netmiko | `show interface` | `show running-config` | `terminal length 0` |
| 思科 | netmiko | `show interface` | `show running-config` | `terminal length 0` |
| 锐捷 | netmiko | `show interface` | `show running-config` | `terminal length 0` |
| 烽火 | paramiko | 防火墙 `show interface`／交换机 `show interface verbose` | `show running-config` | 防火墙 `terminal line 0`／交换机 `terminal length 0` |
| 迪普 | paramiko | `show interface` | `show running-config` | `terminal line 0` |

两处特殊设备处理（保留现场逻辑）：

1. **华为 E1000**：普通关分屏命令不生效，要进 vty 改 ——
   `sys` → `user-interface vty 0 4` → `screen-length 0` → 执行命令 → `undo screen-length` → `return`。
   这几条命令没有可识别的结束标志，用 `send_timing` 发（不等提示符）；
   **命令必须夹在 `undo screen-length` 之前**（undo 后分页立刻恢复，长输出会卡住），
   **收尾必须 `return`**（不退出 vty 视图，同会话后续命令会等错提示符）。
2. **烽火配置备份分屏**：一批指定 IP 用 `terminal line 0`，其余用 `terminal length 0`。

> 以上名单（E1000 的 IP、烽火分屏 IP、迪普防火墙的设备名标记 `DP`/`FW1000`）
> **只在 `infra/vendor_profiles.json` 里维护**（`e1000.ips` /
> `vendors.fiberhome.paging_off_by_ip.ips` / `...products.firewall.name_marks`），
> README 不再抄写，避免文档与配置漂移。换设备只改这一个文件。

另外：归档的 `.log` / `.cfg` **首行写设备类型标识**（`zte_zxros`/`hp_comware`/`cisco_ios`/
`ruijie_os`/`huawei`/`FiberHome`/`DPtech`）—— CRC 对比的解析器靠它准确识别厂商，
只靠正文关键词猜会把华三设备误判成华为。

## 7. 当前版本范围

程序版本号 `APP_VERSION = 0.1.0`（`main.py`），UI 设计系统为 v0.2（`ui/theme.py`）——
两套版本号各自独立，不要混为一谈。

**框架能力**：注册中心（丢文件即接入）、异步引擎、取消、异常隔离、结果落盘与导出、
清单导入（CSV/TXT/xlsx）、凭证加密（DPAPI/Fernet）、双通道连接层、
应用内定时调度 + Windows 计划任务、`--cli` 无界面运行、双主题 UI。

**已整合工具（14 个注册，13 个业务 + 演示）**：批量备份、接口信息采集、接口描述采集、
接口 CRC 对比分析、CRC 趋势分析、批量 Ping 检测、网段存活 IP 扫描、
接口IP/管理口提取、IP/CIDR 转换、会话信息提取、会话 Hostname 修改、
会话配置同步、中兴交换机合规检查，另有演示工具 `demo_scan`。
其中接口描述采集、接口IP/管理口提取、IP/CIDR 转换、会话信息提取、中兴合规检查
已完善并有回归测试覆盖；会话 Hostname 修改与会话配置同步仍标「完善中」
（双 UI 均可运行、结果请人工核对，待真实 SecureCRT 样本校准）。

**后续版本**：结果统计页、参数模板、失败项重试。部署方式为 .venv + `python main.py`（不打包 exe）。
**明确不做**：账号权限、Web 化、配置下发。

> 本工具会登录网络设备执行命令，请确认已获得设备管理方授权，并使用只读账号。

---

<a name="english"></a>

## 🇬🇧 English Documentation

### ✨ Features

- 🔌 **Plugin-based** — drop a `.py` into `tools/` to auto-register; visible after restart
- 🔐 **No plaintext credentials** — Windows DPAPI (Fernet fallback); tools receive references only
- 🌐 **Dual-channel connectivity** — netmiko / paramiko switched per vendor, covering 7 device families
- ⏰ **Two scheduling mechanisms** — in-app scheduler (per-tool timer) + Windows Task Scheduler (system-level pipeline)
- 🧩 **13 built-in tools** — collection / backup / CRC comparison / trends / session management / compliance / ping check
- 🎨 **Dual-theme UI** — dark / light semantic palettes, HiDPI-aware, runtime-generated icons
- 📊 **Instant history open** — compact JSON index + chunked rendering; thousands of rows stay responsive

<p align="center"><a href="#chinese">⬆ 返回中文 / Back to Chinese</a></p>
### 1. Environment

- Target environment: **Python 3.8.10** (matches the existing scripts; do not upgrade)
- Install dependencies (install only what's missing; all are optional):

```bash
pip install -r requirements.txt            # 运行依赖
pip install -r requirements-optional.txt   # 可选增强（pythonping 等）
```

> All dependencies are optional: the UI starts even without netmiko/paramiko, but connection-based tools will report missing dependencies.
> Without openpyxl, Excel import is unavailable and exports fall back to CSV automatically.

### 2. Running

```bash
python main.py              # Launch the GUI
python main.py --list-tools # List registered tools and load errors
python main.py --selftest   # Headless smoke test: queue / concurrency / failure isolation / output / device list import
python main.py --cli <tool_id> key=value ...  # Run a tool headlessly (parameters as key=value)
python scripts/prune_output.py               # Clean expired task directories in output/ (dry run by default)
python scripts/backfill_crc_index.py         # Generate .json indexes for historical CRC results (fast open)
python -m unittest discover -s tests -v     # Run tracked regression tests (sanitized samples)
```

Run `--selftest` first: it uses the built-in **demo tool** (no real devices) to exercise the full pipeline,
printing something like `✅ Self-test passed: full pipeline OK (queue / concurrency / failure isolation / output / device list import)`.

#### Where to find logs

| What you want to know | Where to look |
|---|---|
| What the program did, and any errors | **`logs/app.log`** (rotated daily to `app.log.YYYYMMDD`, kept for 30 days) |
| Why a specific run failed | `output/<tool_id>/<timestamp>_<task_id>/run.log` (+ `error.log` / `summary.json`) |
| Global task history (audit) | `%APPDATA%\NetworkToolkit\audit.log` (one JSON line per entry) |
| Daily pipeline | `logs/daily_crc_YYYYMMDD.log` |
| Live scheduled-task output | The "Run Log" tab in the UI (the subprocess's own log stays in its task directory) |
| Device-side collection/backup artifacts | Your configured archive root: `<root>/<date>/<device>.log` / `.cfg` / `error_log.txt` |

Neither `logs/` nor `output/` is tracked by git. `app.log` is also written when launching by double-click
(no console), making it the first stop for field troubleshooting.

#### Scheduled execution: two mechanisms, don't confuse them

| Mechanism | Entry point | Use case |
|---|---|---|
| **In-app scheduler** (`core/scheduler.py`) | UI top-right "Scheduled Tasks" → set a time per tool | Runs automatically while the app is open; every tool can have its own schedule; parameter changes sync into the snapshot |
| **Windows Task Scheduler** (`scripts/daily_crc.py`) | The commands below / `install_task.bat` | Runs the full "collect + backup + CRC compare" pipeline daily at system level, even when the app is closed |

They are independent: the in-app scheduler keeps its config in `scripts/schedules.json` (not tracked by git),
while Windows Task Scheduler is managed by the OS. Scheduled tasks always run in a **subprocess** (`--cli`);
output flows back to the UI's "Run Log" and results land in their own task directories.

#### Daily pipeline: "interface collection + config backup + CRC compare" (Windows Task Scheduler)

**GUI approach**: top-right "Scheduled Tasks" button → pick device list / log directory / daily time →
"Save Config" → "Run Once Now" to verify → "Register Scheduled Task". No JSON editing needed.

```
Read device list (Excel)
  └─ Log in to each device (one login, two artifacts)
       ├─ Interface output → <interface log root>/<YYYY-MM-DD>/<device>.log
       └─ Device config    → <config backup root>/<YYYY-MM-DD>/<device>.cfg
  └─ Compare the two latest date directories → output/crc_compare/<timestamp>/result.xlsx
```

Interface data and config are **two files** (`.log` / `.cfg`, in two directories), but the device is
**logged into only once**: the interface command and the config command are sent in the same session.

A config backup failure does **not block** the CRC comparison (comparison depends only on `.log`),
but the exit code is `6` so the problem is visible in Task Scheduler's "Last Run Result".

```bat
rem 1) Edit the config (device list path, log archive root)
notepad scripts\daily_config.json

rem 2) Preview what would happen, without connecting to devices
python scripts\daily_crc.py --config scripts\daily_config.json --dry-run

rem 3) Run once manually
python scripts\daily_crc.py --config scripts\daily_config.json

rem 4) Register to run daily at 08:30
scripts\install_task.bat scripts\daily_config.json 08:30

rem Unregister
scripts\install_task.bat --remove
```

Only four keys in `daily_config.json` need changing:

| Key | Meaning |
|---|---|
| `devices` | Device list xlsx/csv/txt. Headers: `device name / vendor / IP / username / password` (optional `enable password`, `port`) |
| `archive_root` | Interface log root; the script creates `<root>/<date>/` automatically |
| `backup_enabled` / `backup_root` | Whether to back up config, and where (writes `<device>.cfg`) |
| `concurrency` / `timeout` | Concurrent device count, per-command timeout |

Behavior notes:
- **No assumption about "today's" date** — dates are parsed from directory names (`2026-10-29` / `20261029` both work),
  and the two newest directories are used as "today/yesterday", so a delayed collection still compares correctly.
- If collection succeeds for 0 devices, the comparison is **not** run (avoids empty results); exit code `3`.
- Re-triggering on the same day is skipped automatically (`--force` overrides); logs go to `logs\daily_crc_YYYYMMDD.log`.
- Exit codes: `0` all success / `2` fewer than two date directories / `3` collection failed / `4` comparison failed / `5` bad config /
  `6` config backup failed (everything else succeeded).
- For manual collection, fill in "Archive Directory by Date" in "Interface Info Collection" for the same effect.

Once done, "CRC Trend Analysis" reads these histories directly; two days of data are enough for a trend chart.

#### High-DPI displays (3K screens, 125%–175% scaling)

The UI declares Windows DPI awareness before creating `Window()` (`ui/dpi.py`),
so Tk computes `tk scaling` (dpi/72) from the real DPI; text and controls are redrawn as vectors and stay sharp.
Tk 8.6.9 cannot recompute when dragging the window between monitors — close and reopen the window.
The "About" dialog shows the measured DPI and scaling for troubleshooting.

### 3. Directory structure

```
network-toolkit/
├── main.py                      # Entry point (GUI / self-test / list tools)
├── tool_allowlist.json          # Tool allowlist (only registered modules are loaded)
├── core/                        # Framework layer (business-agnostic)
│   ├── message.py               # Message contract: MsgType / ItemStatus / Chinese text
│   ├── tool_base.py             # Tool contract: BaseTool / ParamSpec
│   ├── registry.py              # Registry: scans tools/ and auto-loads
│   ├── task_engine.py           # Task engine: Worker thread + Queue + state machine
│   ├── task_context.py          # TaskContext + run_parallel (concurrency / cancel / failure isolation)
│   ├── result_writer.py         # Output dir, summary.json, export, audit log
│   ├── errors.py                # Exception → failure reason mapping (netmiko → paramiko → stdlib)
│   ├── exit_codes.py            # Exit codes (two semantics: CLI_* / pipeline)
│   └── scheduler.py             # In-app scheduler (one time per tool, subprocess execution)
├── infra/                       # Infrastructure layer
│   ├── connector.py             # Dual channel: netmiko / paramiko (+ telnetlib)
│   ├── credential_store.py      # Credential encryption (DPAPI first, Fernet fallback)
│   ├── vendor_profiles.py       # Vendor profile loader, config in vendor_profiles.json
│   ├── vendor_parser.py         # Vendor detection + config parsing + CRC extraction (offline)
│   ├── ini_utils.py             # SecureCRT .ini read/write / field extraction / backup
│   ├── ip_utils.py              # IP / mask / CIDR conversion (pure functions)
│   ├── naming.py                # Archive file naming (<root>/<date>/<device>.<ext>)
│   ├── crc_history.py           # CRC history store (scans output, aggregates by day + compact index)
│   ├── output_prune.py          # output/ lifecycle (deletes only expired task dirs, dry run by default)
│   ├── device_loader.py         # Excel/CSV/TXT device list import and validation
│   └── vendor_profiles.json     # Vendor commands / drivers / special-device lists (single field source)
├── ui/                          # UI layer (tkinter + ttkbootstrap theme)
│   ├── dpi.py                   # High-DPI awareness (must be called before Tk is created)
│   ├── theme.py                 # UI design system v0.2: dual-theme semantic tokens + icon map
│   ├── widgets.py               # Custom widgets: rounded cards / progress bar / segmented control / tabs
│   ├── icons.py                 # Pillow-generated line icons (in-memory, cached)
│   ├── chart_view.py            # matplotlib chart grid cards (zoom / hover values / export)
│   ├── toggle_style.py          # Toggle switch colors (on = cyan #00d4ff / off = neutral gray)
│   ├── main_window.py           # Main window, theme switching, widget state machine, after() polling
│   ├── form_builder.py          # Schema-driven form generation (ToolTips, adaptive two columns)
│   ├── result_view.py           # Result table (sort / filter / export; semantic colors for failures)
│   ├── log_view.py              # Run log (level colors follow theme)
│   ├── auto_task_dialog.py      # "Scheduled Tasks" settings dialog (in-app timed execution)
│   ├── schedule_overview.py     # "Scheduled Task Overview" (next run / running / last result)
│   └── credential_dialog.py     # Credential manager (DPAPI encrypted, never plain text)
├── tools/                       # Tool plugin directory: drop a file in to register
│   ├── demo_scan.py             # Demo tool (no real devices needed)
│   ├── batch_backup.py          # Batch config backup (real-world template)
│   ├── iface_collect.py         # Interface info collection (DPtech / FiberHome / etc.)
│   ├── iface_desc.py            # Interface description collection
│   ├── crc_compare.py           # Interface CRC comparison (today vs yesterday)
│   ├── crc_trend.py             # CRC trend analysis (line chart / ranking bar chart)
│   ├── ip_extract.py            # Interface IP / management port / loopback extraction
│   ├── ping_check.py            # Batch ping check (reachability / loss / latency / jitter)
│   ├── ip_calc.py               # IP / CIDR conversion
│   ├── session_extract.py       # Session info extraction
│   ├── session_rename.py        # Batch session hostname modification
│   ├── session_sync.py          # Session config sync (passwords, etc.)
│   └── zte_check.py             # ZTE switch compliance check
├── scripts/                     # Standalone scripts (scheduling / maintenance, not in the tool list)
│   ├── daily_crc.py             # Daily pipeline: collect + backup + CRC compare (Windows Task Scheduler)
│   ├── install_task.bat         # Register / unregister Windows scheduled task
│   ├── prune_output.py          # Clean expired task directories (dry run by default)
│   ├── backfill_crc_index.py    # Generate .json indexes for historical xlsx (fast open)
│   └── push_via_api.py          # Push via GitHub API (internal, not tracked)
└── output/                      # Results: output/{tool_id}/{timestamp}_{task}/...
```

> `tests/` holds tracked regression tests with sanitized samples (unittest/pytest), never touching real devices.
> It is not part of the program and is not needed at runtime.

### 4. Adding a new tool (copy demo_scan.py)

```python
from core.tool_base import BaseTool, ParamSpec


class MyTool(BaseTool):
    id = "my_tool"                     # Unique; determines the result directory name
    name = "My Tool"
    version = "1.0.0"
    category = "Collection"

    params = [
        ParamSpec(key="devices", label="Device List", type="device_list", required=True),
        ParamSpec(key="concurrency", label="Concurrency", type="int", default=10, min=1, max=50),
    ]

    result_columns = ["IP", "Hostname", "Status", "Elapsed (ms)", "Failure Reason"]

    def run(self, params, ctx, emit):
        devices = ctx.load_devices(params["devices"])

        def worker(dev):                     # Only per-device logic; don't handle exceptions
            with ctx.open_session(dev, timeout=30) as s:
                text = s.send("display version")
            return [dev.ip, dev.hostname, "", 100, ""]   # 5 items, matching 5 columns

        ctx.run_parallel(devices, worker, result_columns=self.result_columns,
                         max_workers=params["concurrency"])
        emit("done", {"summary": {"total": len(devices)}})
```

Then add the module name `my_tool` to `tool_allowlist.json` in the project root and **restart the toolbox** — the tool appears in the left navigation. Unregistered `.py` files are not loaded (prevents arbitrary code execution by dropping in a single file); a missing or corrupted allowlist causes all tools to be rejected. For development, set `NETWORK_TOOLKIT_DEV=1` to bypass the allowlist. This is a soft constraint; hard protection requires a read-only ACL on the code directory.

Supported parameter types: `text / password / int / bool / choice / file / dir / device_list`.

### 5. Pitfalls (read before writing a tool)

| # | Pitfall | Correct approach |
|---|---------|------------------|
| 1 | Touching UI widgets from a Worker thread | **Forbidden**. Only use `emit()` / `ctx.log()`; the main thread updates the UI |
| 2 | `row` length differs from `result_columns` | They must match, or the row is dropped and an ERROR is logged |
| 3 | Catching exceptions and `continue`-ing yourself, so failures never reach the result table | Let exceptions propagate; `run_parallel` isolates them and categorizes the reason |
| 4 | Creating your own thread pool | Use `ctx.run_parallel`; it already handles concurrency, cancellation checks, and failure isolation |
| 5 | Using `list[str]` / `int \| None` | Not supported on Python 3.8; use `List[str]` / `Optional[int]` |
| 6 | Reading credential files yourself | Use `ctx.get_credential(ref)`; credentials are never stored in plain text |
| 7 | Writing outside the result directory | Only write to `ctx.output_dir` and `ctx.raw_dir` |
| 8 | Filling in "Status" / "Failure Reason" columns yourself | The framework overwrites them with unified Chinese text; leave empty strings |
| 9 | Long loops / staged heavy work ignoring cancellation | Check `ctx.cancelled()` at loop and stage boundaries and return promptly (engine marks CANCELLED and persists results); do not start Excel/chart work after cancel. `run_parallel` already handles concurrent items |

### 6. Connection layer (dual channel)

`ctx.open_session()` hides the differences from tools; the channel is chosen by `infra/vendor_profiles.json`:

| Channel | Trigger | Suitable for |
|---|---|---|
| netmiko | `driver: netmiko` (default), protocol ssh | Huawei / H3C / ZTE / Cisco / Ruijie; handles paging and enable automatically |
| paramiko | `driver: paramiko` | FiberHome / DPtech; custom paging handling |
| telnetlib | device `protocol: telnet` | Built into the Python 3.8 standard library |

**Adding a vendor**: just edit `vendor_profiles.json` (`cmds`, `paging`, `driver`, `netmiko_device_type`); no code changes.

#### Per-vendor collection commands and special handling

Commands and special logic come entirely from **field-tested scripts**:
`D://test//object//InterfaceCollectAndanalysis&comparison//netmiko_SSH_device_system.py` (interface collection)
and `D://test//object//BackupConifg//netmiko_SSH.py` (config backup).

| Vendor | Channel | Interface collection | Config backup | Disable paging after login |
|---|---|---|---|---|
| Huawei | netmiko | `display interface` | `display current-configuration` | `screen-length 0 temporary` |
| H3C | netmiko | `display interface` | `display current-configuration` | — |
| ZTE | netmiko | `show interface` | `show running-config` | `terminal length 0` |
| Cisco | netmiko | `show interface` | `show running-config` | `terminal length 0` |
| Ruijie | netmiko | `show interface` | `show running-config` | `terminal length 0` |
| FiberHome | paramiko | firewall `show interface` / switch `show interface verbose` | `show running-config` | firewall `terminal line 0` / switch `terminal length 0` |
| DPtech | paramiko | `show interface` | `show running-config` | `terminal line 0` |

Two special-device behaviors (preserved from field logic):

1. **Huawei E1000**: the normal paging-disable command does not work; you must enter vty —
   `sys` → `user-interface vty 0 4` → `screen-length 0` → run commands → `undo screen-length` → `return`.
   These commands have no recognizable end marker, so they are sent with `send_timing` (no prompt wait);
   **commands must come before `undo screen-length`** (paging returns immediately after undo, and long output hangs),
   and **the sequence must end with `return`** (staying in vty view makes subsequent commands wait for the wrong prompt).
2. **FiberHome config backup paging**: a specific set of IPs uses `terminal line 0`, all others use `terminal length 0`.

> The above lists (E1000 IPs, FiberHome paging IPs, DPtech firewall name marks `DP`/`FW1000`)
> are maintained **only in `infra/vendor_profiles.json`** (`e1000.ips` /
> `vendors.fiberhome.paging_off_by_ip.ips` / `...products.firewall.name_marks`);
> the README no longer copies them, to avoid doc/config drift. Changing devices means editing that one file.

Also: archived `.log` / `.cfg` files have the device-type identifier on the **first line** (`zte_zxros`/`hp_comware`/
`cisco_ios`/`ruijie_os`/`huawei`/`FiberHome`/`DPtech`) — the CRC comparison parser relies on it to identify the vendor
accurately; guessing from body keywords alone would misidentify H3C devices as Huawei.

### 7. Current scope

The program version is `APP_VERSION = 0.1.0` (`main.py`), while the UI design system is v0.2 (`ui/theme.py`) —
two independent version numbers; do not confuse them.

**Framework capabilities**: registry (drop in a file to register), async engine, cancellation, failure isolation,
result output and export, device list import (CSV/TXT/xlsx), credential encryption (DPAPI/Fernet),
dual-channel connection layer, in-app scheduling + Windows Task Scheduler, `--cli` headless execution, dual-theme UI.

**Integrated tools (13)**: batch backup, interface info collection, interface description collection,
interface CRC comparison, CRC trend analysis, batch ping check, interface IP / management port extraction,
IP/CIDR conversion, session info extraction, session hostname modification, session config sync,
ZTE switch compliance check, plus the `demo_scan` demo tool.

**Future versions**: address scanning and info collection tools, a results statistics page, parameter templates,
failed-item retry, and exe packaging.
**Explicitly out of scope**: account permissions, web UI, and config deployment.

> This tool logs into network devices to run commands. Confirm that you have authorization from the device owner and use a read-only account.

---

<p align="center">
  <a href="#网络运维工具箱--network-operations-toolkit">⬆ Back to top</a> ·
  <a href="#chinese">🇨🇳 中文</a> ·
  <a href="#english">🇬🇧 English</a>
</p>

## 📄 License

本项目以 [MIT License](LICENSE) 开源，欢迎使用、修改和分发，保留版权声明即可。
This project is open-sourced under the [MIT License](LICENSE).
