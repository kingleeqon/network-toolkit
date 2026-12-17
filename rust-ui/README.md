# network-toolkit — Rust UI 外壳

Rust 只重写界面（`ui/` 层），Python 逻辑层（`core/` `infra/` `tools/` `scripts/`）**100% 原样保留**。
两者通过进程隔离 + stdout JSON 消息流通信（sidecar 模式），不用 PyO3 嵌入。

## 架构

```
┌─────────────────────────┐        子进程 + stdout JSON 流        ┌──────────────────────────┐
│  Rust UI (egui/eframe)  │  ──────────────────────────────────►  │  Python main.py --bridge │
│  - 工具树 / 表单 / 结果表 │  ◄──────────────────────────────────  │  - core 任务引擎          │
│  - 日志 / 进度 / KPI     │   stdin: {"cmd":"cancel"}            │  - 14 个注册工具（原样）       │
│  - src/app.rs            │                                       │  - emit → 逐行 JSON        │
└─────────────────────────┘                                        └──────────────────────────┘
```

- `src/lib.rs` — 跨平台核心层：`model`（manifest + 消息协议解析）、`bridge`（子进程驱动）。
- `src/app.rs` — Windows GUI（egui），仅 Windows 目标编译。
- `src/icons.rs` — 运行时矢量图标（U18，对齐 ui/icons.py 的 24x24 设计稿，Painter 直绘）。
- 工具表不写死：启动即调用 `python main.py --list-tools-json` 读取，保住「丢 .py 即接入」。

## 版本锁定（Win7 兼容的关键）

| 组件 | 版本 | 原因 |
|---|---|---|
| Rust | **1.77.2** | 1.78+ 抬高 MSRV 且 std 最低要求 Win10；1.77 是最后支持 Win7 的版本 |
| eframe/egui | **0.26.2** | 最后一个对 Win7 友好的 GUI 版本 |
| 渲染后端 | **glow (OpenGL)** | 避开 wgpu/Vulkan（Win7 不可用） |
| Python | **3.8.x**（随原项目） | 3.9+ 官方不支持 Win7 |

- `rust-toolchain.toml` 锁定 Rust 1.77.2。
- `.cargo/config.toml` 开启 MSRV-aware resolver，防止传递依赖漂移要求更高 Rust。
- `Cargo.lock` 已提交，锁定整套兼容版本（含 quick-xml 等曾需降级的传递依赖）。

## 构建

### 在 Windows 上（原生，产出可运行 exe）

```bat
rustup toolchain install 1.77.2
cd rust-ui
cargo +1.77.2 build --release
```

产物：`rust-ui/target/release/network-toolkit-ui.exe`

### 交叉编译（Linux 沙箱，需 mingw-w64）

```bash
rustup +1.77.2 target add x86_64-pc-windows-gnu
sudo apt install gcc-mingw-w64-x86-64
cd rust-ui
cargo +1.77.2 build --release --target x86_64-pc-windows-gnu
```

### 运行

把 exe 放在项目根目录（`main.py` 同级），或设置环境变量：

- `NT_PYTHON`：Python 解释器路径（默认 `python.exe`；打包时指向便携版 python.exe）
- `NT_APP_DIR`：`main.py` 所在目录（默认 exe 同级）

## 测试

```bash
# 跨平台逻辑单元测试（manifest 解析 / 消息解析 / Figure 降级）
cargo +1.77.2 test

# 端到端：Rust 真起 Python bridge 跑 demo_scan（需 python3 与项目根路径）
NT_APP_DIR=/path/to/network-toolkit NT_PYTHON=python3 \
  cargo +1.77.2 test e2e_demo_scan_via_bridge -- --ignored

# Windows GUI 代码类型检查（无需链接器）
cargo +1.77.2 check --target x86_64-pc-windows-gnu
```

## Win7 兼容性实测（交叉编译产物验证）

在本沙箱用 Rust 1.77.2 + mingw-w64 交叉编译出的 `network-toolkit-ui.exe`（PE32+，3.8MB），
经 `objdump` 验证依赖的 DLL：

| DLL | 说明 | Win7 是否自带 |
|---|---|---|
| `msvcrt.dll` | C 运行时（**非 UCRT**） | ✅ 自带 |
| `OPENGL32.dll` | glow 渲染后端（**非 Vulkan/wgpu**） | ✅ 自带 |
| `kernel32/user32/GDI32/ole32/shell32/advapi32` | 系统基础库 | ✅ 自带 |
| `bcrypt/dwmapi/imm32/uxtheme/shlwapi/ntdll` | 系统库 | ✅ 自带 |

- **无** `api-ms-win-crt-*` / `ucrtbase.dll`（Win7 若依赖 UCRT 需额外装 KB2999226，本产物不需要）。
- **无** wgpu/Vulkan 依赖（Win7 无 Vulkan 支持）。

> Python 侧仍需 3.8.x（3.9+ 官方不支持 Win7），详见根目录迁移注意事项文档。

## 当前覆盖范围（对应 docs/FEATURE_INVENTORY.md）

**61 项功能点全部完成。** 已覆盖：工具树、Schema 表单（含动态选项 U5）、消息分发、
结果表（排序/筛选/导出/失败行语义色）、日志、进度+取消、KPI、标签页、主题切换、
wip 提示、CJK 字体、DPI、图表网格卡片 + 实时 Ping 图（egui_plot）、网段扫描 256 格
可视化 + 点击深度扫描 + SMB 开关、定时设置/总览/凭证管理/历史结果窗口、
运行时矢量图标（21 种，Painter 直绘，随主题换色）。

端到端已验证：`demo_scan` 全流程（bridge 消息流 + 终态）、`deep_scan`、全部管理类
action（daily_config / schedule / credential / history / export / param_options）。

> 原则：14 个注册工具**一个都不裁剪**；wip 工具保留「开发中」提示行为。

## 动态选项（U5）说明

带 `options_provider` 的参数（如 crc_trend 的分析日期/设备下拉）无法序列化进 manifest，
Python 侧在 manifest 里标记 `dynamic_options: true`；Rust UI 选中工具时后台调
`--bridge-action param_options` 拉取，下拉显示 label、提交 value（对齐 form_builder
的 `_choice_map` 语义）。历史缓存预热未完成时显示占位符，点 `⟳` 重拉
（对应原 `refresh_dynamic_options`）。
