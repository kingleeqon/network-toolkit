//! 这是 Windows 上那套 egui 界面。
//! 干活的还是 Python 那层：一启动我就去读清单，点运行就拉个 `--bridge` 子进程出来。
//! 对账清单里 UI 那部分（U1-U10、U20、U21）都在这了，图表和网段扫描是后来数据化做好才补上的。
use network_toolkit_ui::bridge::{call_action, load_manifest, run_action, BridgeEvent, BridgeSession, CancelOutcome, SchedulerDaemon, CANCEL_GRACE_SECS};
use network_toolkit_ui::model::{
    clean_param, clean_path, ChartData, ControlInfo, CredItem, DailyConfig, DeepInfo, HostScanPayload,
    cmp_cells, status_class, Manifest, ParamSpec, RawMessage, ScheduleEntry, Tool,
};
use eframe::egui;
use serde::Deserialize;
use std::collections::{HashMap, HashSet};
use std::sync::mpsc::Receiver;

pub fn run() {
    configure_fonts_once();
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1280.0, 820.0])
            .with_min_inner_size([900.0, 600.0])
            .with_title("network-toolkit（Rust UI）"),
        ..Default::default()
    };
    eframe::run_native(
        "network-toolkit",
        options,
        Box::new(|_cc| Box::new(MainApp::new())),
    )
    .expect("GUI 启动失败");
}

/// 我把中文字体装上（微软雅黑、宋体），不然 egui 默认字体画中文全是方块。
/// 这事我只干一次，字体定义在 App::new 里通过 ctx 设好。
fn configure_fonts_once() {
    // 真正设字体是在 MainApp::new 的 ctx 上，这儿我先留个口子。
}

fn install_cjk_font(ctx: &egui::Context) {
    static ONCE: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
    if ONCE.swap(true, std::sync::atomic::Ordering::Relaxed) {
        return; // 字体只需装一次；每帧 set_fonts 会清字体缓存
    }
    let candidates = [
        "C:/Windows/Fonts/msyh.ttc",   // 微软雅黑 Win7+
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/simsun.ttc", // 宋体（老系统/精简版兜底）
        "C:/Windows/Fonts/simhei.ttf", // 黑体
        "C:/Windows/Fonts/deng.ttf",   // 等线 Win10+
        // Linux 预览/开发环境（Noto CJK）
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
    ];
    let mut fonts = egui::FontDefinitions::default();
    for path in candidates.iter() {
        if let Ok(bytes) = std::fs::read(path) {
            fonts.font_data.insert(
                "cjk".to_string(),
                egui::FontData::from_owned(bytes),
            );
            fonts
                .families
                .entry(egui::FontFamily::Proportional)
                .or_default()
                .insert(0, "cjk".to_string());
            fonts
                .families
                .entry(egui::FontFamily::Monospace)
                .or_default()
                .insert(0, "cjk".to_string());
            break;
        }
    }
    if !fonts.font_data.contains_key("cjk") {
        // egui 默认字体不含中文：一个候选都读不到时界面中文全是方块，
        // 不能静默——stderr 至少留一句，现场排查先看这里
        eprintln!("[network-toolkit] 未找到系统 CJK 字体，中文将显示为方块；                   请确认 C:/Windows/Fonts 下有 msyh.ttc 或 simsun.ttc");
    }
    ctx.set_fonts(fonts);
}

#[derive(Clone, Debug)]
enum FormValue {
    Text(String),
    Int(String),
    Bool(bool),
    Choice(String),
}
impl FormValue {
    fn as_param(&self) -> String {
        match self {
            FormValue::Text(s) | FormValue::Int(s) | FormValue::Choice(s) => s.clone(),
            FormValue::Bool(b) => if *b { "true".into() } else { "false".into() },
        }
    }
    fn from_spec(p: &ParamSpec) -> Self {
        match p.kind.as_str() {
            "bool" => FormValue::Bool(
                p.default.as_bool().unwrap_or(false)
                    || p.default_str() == "true",
            ),
            "choice" => FormValue::Choice(p.default_str()),
            "int" => FormValue::Int(p.default_str()),
            _ => FormValue::Text(p.default_str()),
        }
    }
}

/// 通用提示弹窗。原 Python 那边到处 Messagebox.show_info/show_error，
/// egui 没这东西，我自己弄一个：error/done/校验失败都往这儿丢。
#[derive(Default)]
struct NoticeState {
    open: bool,
    title: String,
    body: String,
    kind: NoticeKind,
}
#[derive(Clone, Copy, PartialEq)]
enum NoticeKind { Info, Warn, Error }
impl Default for NoticeKind { fn default() -> Self { NoticeKind::Info } }

/// 环境体检窗口的状态。报告文本由 Python 侧 self_check 生成，
/// 界面只负责显示、复制和重跑——判断逻辑全在 Python，方便单独验证。
#[derive(Default)]
struct SelfCheckState {
    open: bool,
    running: bool,
    text: String,
    msg: String,
    rx: Option<Receiver<String>>,
}

/// 我自绘的文件/目录选择器。Win7 要兼容、又不想引 rfd 那种新依赖（MSRV 会飘），
/// 干脆用 std::fs 列目录自己画：输入路径、进子目录、选文件或目录、回填参数框。
#[derive(Default)]
struct FilePickerState {
    open: bool,
    key: String,       // 回填到哪个参数
    kind: PickerKind,
    current: String,   // 当前目录
    path_input: String, // 路径输入框（可直接粘贴）
    err: String,
    entries: Vec<(String, bool)>, // (名字, 是否目录)
}
#[derive(Clone, Copy, PartialEq)]
enum PickerKind { File, Dir, DeviceList }
impl Default for PickerKind { fn default() -> Self { PickerKind::File } }

/// 结果表的状态分段筛选，对齐原 result_view.FILTERS。
#[derive(Clone, Copy, PartialEq)]
enum StatusFilter { All, Success, Fail }
impl Default for StatusFilter { fn default() -> Self { StatusFilter::All } }

/// 网段扫描那块的状态：16×16 的格子加上点开后的深度扫描详情。
#[derive(Default)]
struct HostScanState {
    ips: Vec<String>,                          // 本次扫描目标
    cells: HashMap<String, (bool, Option<f64>, Option<i64>, String)>, // ip -> (alive, rtt, ttl, name)
    alive: i64,
    dead: i64,
    total: i64,
    scanning: Option<String>,                  // 正在深度扫描的 ip
    detail_ip: String,
    detail: Option<DeepInfo>,
}

/// 定时设置那个窗口的状态，我在里头编辑每天要跑的那串任务。
#[derive(Default)]
struct DailyDialogState {
    open: bool,
    cfg: DailyConfig,
    msg: String,
}

/// 定时总览窗口的状态。
#[derive(Default)]
struct ScheduleDialogState {
    open: bool,
    entries: Vec<ScheduleEntry>,
    running: String,
    msg: String,
}

/// 凭证管理窗口的状态。密码我只让人填进去，绝不回显出来。
#[derive(Default)]
struct CredentialDialogState {
    open: bool,
    items: Vec<CredItem>,
    edit_name: String,
    edit_user: String,
    edit_secret: String,
    edit_enable: String,
    edit_has_enable: bool,
    clear_enable: bool,
    msg: String,
}

/// 历史结果那个窗口的状态。
#[derive(Default)]
struct HistoryDialogState {
    open: bool,
    items: Vec<HistoryItem>,
    msg: String,
}

#[derive(Debug, Clone, Deserialize)]
struct HistoryItem {
    #[serde(default)] pub dir: String,
    #[allow(dead_code)]
    #[serde(default)] pub path: String,
    #[serde(default)] pub started_at: String,
    #[serde(default)] pub status: String,
    #[serde(default)] pub stats: serde_json::Value,
}
impl Default for HistoryItem {
    fn default() -> Self { Self { dir: String::new(), path: String::new(), started_at: String::new(), status: String::new(), stats: serde_json::Value::Null } }
}

#[derive(Default)]
struct SavedView {
    result_cols: Vec<String>,
    result_rows: Vec<Vec<String>>,
    charts: Vec<ChartData>,
    logs: Vec<(String, String)>,
    control: Option<ControlInfo>,
    progress: (i64, i64, String),
    done_summary: Option<serde_json::Value>,
    active_tab: String,
    hostscan: HostScanState,
    deep_rx: Option<Receiver<BridgeEvent>>,
    sort_col: Option<usize>,
    sort_asc: bool,
    filter_text: String,
    status_filter: StatusFilter,
    export_path: String,
    export_msg: String,
    export_kind: ExportKind,
}

struct MainApp {
    // 运行环境和工具清单
    python: String,
    app_dir: String,
    manifest: Option<Manifest>,
    manifest_error: Option<String>,
    // 当前选中了什么
    selected: Option<String>,
    forms: HashMap<String, HashMap<String, FormValue>>,
    // 动态选项（U5）：我用 "工具id/参数key" 当键，存着 [(显示文字, 真实值)]
    dyn_options: HashMap<String, Vec<(String, String)>>,
    dyn_pending: HashSet<String>,
    // 动态选项依赖的表单上下文（如 crc_trend 的 history_dir）：
    // 目录一变，旧选项立即失效重拉，不能还显示默认目录的日期/设备
    dyn_context: HashMap<String, String>,
    dyn_rxs: Vec<Receiver<(String, Vec<(String, String)>)>>,
    // 跑着的会话和出来的结果
    session: Option<BridgeSession>,
    running_tool: Option<String>, // 正在跑的是哪个工具，结果/转圈只属于它
    cancelling: bool,            // 已下发取消、等 Python 确认收尾到 CANCELLED
    stashed_events: Vec<BridgeEvent>, // 切到别的工具时先攒着，回来再回放
    saved_views: HashMap<String, SavedView>, // 每个工具自己的结果视图
    result_cols: Vec<String>,
    result_rows: Vec<Vec<String>>,
    charts: Vec<ChartData>,      // 图表结构化数据（B4/U11/U12）
    hostscan: HostScanState,     // 网段扫描（U13）
    deep_rx: Option<Receiver<BridgeEvent>>, // 深度扫描独立进程的事件流
    smb_enabled: bool,           // SMB 探测开关
    daily_dlg: DailyDialogState,
    schedule_dlg: ScheduleDialogState,
    // 常驻调度 sidecar：界面开着时到点触发靠它，状态/日志回显到顶栏和总览窗口
    sched_daemon: Option<SchedulerDaemon>,
    sched_running: String,       // 正在跑的定时任务文案（空=没在跑）
    sched_logs: Vec<String>,     // 调度日志（封顶 500 行）
    sched_duplicate: bool,       // 已有另一实例负责触发，本实例不重启 sidecar
    sched_restarts: u32,         // 连续重启次数（ready 后清零）
    sched_restart_at: Option<std::time::Instant>,
    cred_dlg: CredentialDialogState,
    // 结果表那些增强：排序、筛选、导出、历史
    sort_col: Option<usize>,
    sort_asc: bool,
    filter_text: String,
    status_filter: StatusFilter, // 全部/成功/失败 分段筛选
    export_path: String,
    export_msg: String,
    export_kind: ExportKind,     // 导出 CSV 还是 Excel
    history_dlg: HistoryDialogState,
    // 原 Python 那几个弹窗我用一套自绘的通知补上（error/done/校验失败）
    notice: NoticeState,
    // 文件/目录/设备清单选择器
    picker: FilePickerState,
    // 设备清单"已加载 N 台"预览："工具id/参数key" -> (数量, 提示行)
    device_preview: HashMap<String, (i64, Vec<String>)>,
    pending_preview_rxs: Vec<Receiver<(String, Option<serde_json::Value>)>>,
    pending_files_rx: Option<Receiver<Option<serde_json::Value>>>, // 后台扫历史结果列表
    // 结果目录里的文件列表（对齐原 _build_result_files_panel），存 (显示名, 完整路径)
    result_files: Vec<(String, String)>,
    form_collapsed: bool,        // 收起参数区，把高度让给图表/结果
    chart_expanded: Option<usize>, // 哪张图被点了 ⤢ 放大
    logs: Vec<(String, String)>, // (level, msg)
    progress: (i64, i64, String),
    control: Option<ControlInfo>,
    done_summary: Option<serde_json::Value>, // done 消息的 summary（工具自报口径）
    active_tab: String,
    // Python stderr 尾巴：进程退出时拿它兜底报错，别再让崩溃无声无息
    last_stderr: Option<String>,
    // 环境体检窗口
    selfcheck: SelfCheckState,
    // 外观相关的状态
    dark: bool,
    search_text: String,         // 工具树搜索（对齐原 search_var）
    wip_notice: Option<String>,
    fullscreen: bool,            // 全屏切换
    ui_scale: f32,               // 全局字号缩放（原 Python 的 A+/A-）
    selftest_done: bool,         // NTK_UI_SELFTEST_* 自测模式只触发一次
}
#[derive(Clone, Copy, PartialEq, Default)]
enum ExportKind { #[default] Csv, Excel }

impl MainApp {
    fn new() -> Self {
        let python = std::env::var("NT_PYTHON").unwrap_or_else(|_| "python.exe".into());
        let app_dir = std::env::var("NT_APP_DIR").unwrap_or_else(|_| {
            // 默认这么找：exe 还在 <repo>/rust-ui/target/... 里时就往上摸到仓库根，打包好了就跟 exe 放一块
            let exe = std::env::current_exe().ok();
            let dir = exe
                .and_then(|p| p.parent().map(|x| x.to_path_buf()))
                .unwrap_or_default();
            // 我从 exe 所在目录往上逐级找 main.py：打包时同目录、仓库里在 rust-ui/dist 时往上两级到根目录
            let mut cur = dir.clone();
            loop {
                if cur.join("main.py").is_file() { break cur.to_string_lossy().into_owned(); }
                match cur.parent() { Some(parent) => cur = parent.to_path_buf(), None => break dir.to_string_lossy().into_owned() }
            }
        });
        let mut app = Self {
            python,
            app_dir,
            manifest: None,
            manifest_error: None,
            selected: None,
            forms: HashMap::new(),
            dyn_options: HashMap::new(),
            dyn_pending: HashSet::new(),
            dyn_context: HashMap::new(),
            dyn_rxs: Vec::new(),
            session: None,
            running_tool: None,
            cancelling: false,
            stashed_events: Vec::new(),
            saved_views: HashMap::new(),
            result_cols: Vec::new(),
            result_rows: Vec::new(),
            charts: Vec::new(),
            hostscan: HostScanState::default(),
            deep_rx: None,
            smb_enabled: false,
            daily_dlg: DailyDialogState::default(),
            schedule_dlg: ScheduleDialogState::default(),
            sched_daemon: None,
            sched_running: String::new(),
            sched_logs: Vec::new(),
            sched_duplicate: false,
            sched_restarts: 0,
            sched_restart_at: None,
            cred_dlg: CredentialDialogState::default(),
            sort_col: None,
            sort_asc: true,
            filter_text: String::new(),
            status_filter: StatusFilter::All,
            export_path: String::new(),
            export_msg: String::new(),
            export_kind: ExportKind::Csv,
            history_dlg: HistoryDialogState::default(),
            notice: NoticeState::default(),
            picker: FilePickerState::default(),
            device_preview: HashMap::new(),
            pending_preview_rxs: Vec::new(),
            pending_files_rx: None,
            result_files: Vec::new(),
            form_collapsed: false,
            chart_expanded: None,
            logs: Vec::new(),
            progress: (0, 0, String::new()),
            control: None,
            done_summary: None,
            active_tab: "result".into(),
            last_stderr: None,
            selfcheck: SelfCheckState::default(),
            dark: true,
            search_text: String::new(),
            wip_notice: None,
            fullscreen: false,
            ui_scale: 1.0,
            selftest_done: false,
        };
        app.load_manifest();
        // 常驻调度：清单能读说明 Python 环境可用，顺手把 sidecar 拉起来，
        // 界面开着到点就自动跑定时任务（关掉界面随之停止）
        app.start_scheduler_daemon();
        app
    }

    /// 我拉起 `python --list-tools-json` 把工具清单读回来（这样丢个 .py 进来就自动接入）。
    fn load_manifest(&mut self) {
        match load_manifest(&self.python, &self.app_dir) {
            Ok(m) => self.manifest = Some(m),
            Err(e) => self.manifest_error = Some(e),
        }
    }

    fn tool(&self) -> Option<&Tool> {
        let id = self.selected.as_ref()?;
        self.manifest.as_ref()?.tools.iter().find(|t| &t.id == id)
    }

    fn select_tool(&mut self, id: &str) {
        // 先把当前工具的结果视图存起来，切回来原样恢复；跑着的任务结果不会串到别的工具
        if let Some(prev) = self.selected.clone() {
            if prev != id {
                let view = SavedView {
                    result_cols: std::mem::take(&mut self.result_cols),
                    result_rows: std::mem::take(&mut self.result_rows),
                    charts: std::mem::take(&mut self.charts),
                    logs: std::mem::take(&mut self.logs),
                    control: self.control.take(),
                    progress: std::mem::replace(&mut self.progress, (0, 0, String::new())),
                    done_summary: self.done_summary.take(),
                    active_tab: self.active_tab.clone(),
                    hostscan: std::mem::take(&mut self.hostscan),
                    deep_rx: self.deep_rx.take(),
                    sort_col: self.sort_col.take(),
                    sort_asc: self.sort_asc,
                    filter_text: std::mem::take(&mut self.filter_text),
                    status_filter: self.status_filter,
                    export_path: std::mem::take(&mut self.export_path),
                    export_msg: std::mem::take(&mut self.export_msg),
                    export_kind: self.export_kind,
                };
                self.saved_views.insert(prev, view);
            }
        }
        self.picker.open = false;
        self.selected = Some(id.to_string());
        if let Some(view) = self.saved_views.remove(id) {
            self.result_cols = view.result_cols;
            self.result_rows = view.result_rows;
            self.charts = view.charts;
            self.logs = view.logs;
            self.control = view.control;
            self.progress = view.progress;
            self.done_summary = view.done_summary;
            self.active_tab = view.active_tab;
            self.hostscan = view.hostscan;
            self.deep_rx = view.deep_rx;
            self.sort_col = view.sort_col;
            self.sort_asc = view.sort_asc;
            self.filter_text = view.filter_text;
            self.status_filter = view.status_filter;
            self.export_path = view.export_path;
            self.export_msg = view.export_msg;
            self.export_kind = view.export_kind;
        } else {
            self.result_rows.clear();
            self.charts.clear();
            self.logs.clear();
            self.control = None;
            self.progress = (0, 0, String::new());
            self.done_summary = None;
            self.hostscan = HostScanState::default();
            self.deep_rx = None;
            self.sort_col = None;
            self.sort_asc = true;
            self.filter_text.clear();
            self.status_filter = StatusFilter::All;
            self.export_path.clear();
            self.export_msg.clear();
            self.export_kind = ExportKind::Csv;
        }
        let tool_clone = self.tool().cloned(); // 关键：clone 断开借用
        if let Some(t) = tool_clone {
            if self.result_cols.is_empty() { self.result_cols = t.result_columns.clone(); }
            if self.result_rows.is_empty() && self.charts.is_empty() {
                self.active_tab = t.output_tabs.first().cloned().unwrap_or_else(|| "result".into());
            }
            if !self.forms.contains_key(id) {
                let mut m = HashMap::new();
                for p in &t.params {
                    m.insert(p.key.clone(), FormValue::from_spec(p));
                }
                self.forms.insert(id.to_string(), m);
            }
            // 开发中弹窗绑定当前工具：切到正常工具就清掉，不然弹窗压在别的工具上；
            // 历史弹窗同理，切工具关掉免得加载错工具的批次。
            self.wip_notice = if t.wip { Some(t.name.clone()) } else { None };
            self.history_dlg.open = false;
            // 切工具就把这工具的历史结果列出来（原版 _build_result_files_panel 的时机）
            self.load_result_files(id.to_string(), String::new());
            self.chart_expanded = None;
            // 原版切工具时会拿清单路径再算一次「已加载 N 台」，我这儿也补上
            let device_keys: Vec<String> = t.params.iter()
                .filter(|p| p.kind == "device_list")
                .map(|p| p.key.clone())
                .collect();
            let tid = id.to_string();
            for k in device_keys {
                let path = self.forms.get(&tid).and_then(|m| m.get(&k))
                    .map(|v| v.as_param()).unwrap_or_default();
                if !path.trim().is_empty() {
                    self.refresh_device_preview(tid.clone(), k, path);
                }
            }
        }
    }

    /// 运行前我把表单过一遍，对齐原 Python 的 form_builder.validate()。
    /// 以前 Rust 这边直接就 spawn 了，必填空着、路径填错都扔给 Python，
    /// 结果 message 又被吞，用户就看到"点了没反应"。现在错在本地就拦住并弹窗。
    fn validate_form(&self, tool: &Tool) -> Vec<String> {
        let mut errors = Vec::new();
        let form = match self.forms.get(&tool.id) { Some(f) => f, None => return errors };
        let keys: Vec<String> = tool.params.iter().map(|p| p.key.clone()).collect();
        for p in &tool.params {
            // 被 enabled_when 置灰的参数不参与校验（原 Python 也是这么做的）
            if !enabled_when_local(p, &keys, form) { continue; }
            let raw = form.get(&p.key).map(|v| v.as_param()).unwrap_or_default();
            if let Some(err) = p.validate_value(&raw) {
                errors.push(err);
            }
        }
        errors
    }

    fn start_run(&mut self) {
        // 已有任务在跑就拦住：新会话会挤掉旧的并杀掉子进程，不能静默发生
        if self.session.is_some() {
            let name = self.running_tool.clone().unwrap_or_default();
            self.notice = NoticeState {
                open: true,
                title: "已有任务在运行".into(),
                body: format!("「{}」还在运行中，先等它跑完或切回去取消，再运行其他工具。", name),
                kind: NoticeKind::Warn,
            };
            return;
        }
        let id = match self.selected.clone() { Some(x) => x, None => return };
        let tool = match self.tool() { Some(t) => t.clone(), None => return };
        // wip 工具我不再硬拦了：这些工具 bridge 层实测都能跑出结果，
        // 用户要的是"所有功能都能测"。保留列表里的开发中徽标，但允许运行。
        if tool.wip {
            self.push_log("WARN", format!("「{}」标记为开发中，已按原功能尝试运行", tool.name));
        }
        let errors = self.validate_form(&tool);
        if !errors.is_empty() {
            self.notice = NoticeState {
                open: true,
                title: "参数有误".into(),
                body: errors.join("\n"),
                kind: NoticeKind::Warn,
            };
            return;
        }
        // 参数按类型清洗再过桥：路径类的首尾引号在 Windows 上会变成 os error 123，
        // 用户只会看到"目录不存在"，根本猜不到是引号。
        let kinds: HashMap<String, String> = tool.params.iter()
            .map(|p| (p.key.clone(), p.kind.clone())).collect();
        let params: Vec<(String, String)> = self
            .forms
            .get(&id)
            .map(|m| m.iter().map(|(k, v)| {
                let kind = kinds.get(k).map(|s| s.as_str()).unwrap_or("");
                (k.clone(), clean_param(kind, &v.as_param()))
            }).collect())
            .unwrap_or_default();
        self.last_stderr = None; // 新一轮开始，上一轮的异常尾巴别串过来
        match BridgeSession::spawn(&self.python, &self.app_dir, &id, &params) {
            Ok(s) => {
                self.session = Some(s);
                self.running_tool = Some(id.clone());
                self.cancelling = false;
                self.result_rows.clear();
                self.charts.clear();
                self.hostscan = HostScanState::default();
                self.deep_rx = None;
                self.logs.clear();
                self.control = None;
                self.done_summary = None;
                self.notice.open = false;
                self.progress = (0, 0, String::new());
                self.form_collapsed = true; // 运行后自动收起参数，结果区占满
                // 新一轮不继承旧筛选/排序，不然新结果被旧关键字藏住还以为没跑出来
                self.filter_text.clear();
                self.status_filter = StatusFilter::All;
                self.sort_col = None;
                self.export_msg.clear();
                self.chart_expanded = None;
                self.push_log("INFO", format!("任务开始：{}", tool.name));
            }
            Err(e) => {
                self.push_log("ERROR", e.clone());
                self.notice = NoticeState {
                    open: true, title: "无法启动任务".into(), body: e, kind: NoticeKind::Error,
                };
            }
        }
    }

    fn cancel_run(&mut self) {
        let tool_id = self.running_tool.clone();
        let name = tool_id.as_ref().and_then(|id| self.manifest.as_ref()
            .and_then(|m| m.tools.iter().find(|t| &t.id == id)).map(|t| t.name.clone()))
            .unwrap_or_else(|| "当前任务".into());
        if let Some(s) = self.session.as_mut() {
            let (level, msg) = match s.cancel() {
                Ok(CancelOutcome::Requested) => {
                    self.cancelling = true;
                    ("WARN", format!(
                        "已下发取消指令（{}），等待工具确认收尾；{} 秒未收尾将强制终止，再点一次立即强制停止",
                        name, CANCEL_GRACE_SECS))
                }
                Ok(CancelOutcome::ForceKilled) => {
                    ("WARN", format!("已强制终止（{}），在途项已放弃", name))
                }
                Ok(CancelOutcome::AlreadyExited) => {
                    ("INFO", format!("任务已结束（{}），无需取消", name))
                }
                Err(e) => {
                    self.cancelling = true;
                    ("ERROR", format!(
                        "取消指令下发失败（{}）：{}；{} 秒后将强制终止，再点一次立即强制停止",
                        name, e, CANCEL_GRACE_SECS))
                }
            };
            // 日志写回运行工具自己的页，别串到当前看的工具
            if self.selected == tool_id {
                self.push_log(level, msg);
            } else if let Some(id) = tool_id {
                if let Some(view) = self.saved_views.get_mut(&id) {
                    view.logs.push((level.to_string(), msg));
                } else {
                    self.push_log(level, msg);
                }
            } else {
                self.push_log(level, msg);
            }
        }
    }

    /// 跑一次环境体检（Python 版本、依赖、文件、ping 能力）。
    /// 这些判断全在 Python 侧做，Rust 只负责显示——那边能单独用命令行验证，
    /// 不像界面里的逻辑只能靠肉眼。
    fn start_selfcheck(&mut self) {
        self.selfcheck.open = true;
        self.selfcheck.running = true;
        self.selfcheck.msg.clear();
        let (tx, rx) = std::sync::mpsc::channel();
        let py = self.python.clone();
        let dir = self.app_dir.clone();
        std::thread::spawn(move || {
            let text = match call_action(&py, &dir, "self_check", &[]) {
                Ok(v) => v.get("text").and_then(|x| x.as_str())
                    .map(|s| s.to_string())
                    .unwrap_or_else(|| format!("自检返回格式异常：{}", v)),
                Err(e) => format!("自检执行失败：{}\n\n请确认 Python 能运行 {} 下的 main.py。", e, dir),
            };
            let _ = tx.send(text);
        });
        self.selfcheck.rx = Some(rx);
    }

    fn drain_selfcheck(&mut self) {
        let got = self.selfcheck.rx.as_ref().and_then(|rx| rx.try_recv().ok());
        if let Some(text) = got {
            self.selfcheck.text = text;
            self.selfcheck.running = false;
            self.selfcheck.rx = None;
        }
    }

    fn push_log(&mut self, level: &str, msg: String) {
        self.logs.push((level.to_string(), msg));
        if self.logs.len() > 5000 {
            self.logs.remove(0);
        }
    }

    /// 我把一条 hostscan 消息吃到格子状态里去。
    fn apply_hostscan(&mut self, h: HostScanPayload) {
        match h.action.as_str() {
            "targets" => {
                self.hostscan.ips = h.ips.clone();
                self.hostscan.total = h.ips.len() as i64;
            }
            "cell" => {
                let alive = h.alive.as_bool().unwrap_or(false);
                self.hostscan.cells.insert(h.ip.clone(), (alive, h.rtt, h.ttl, h.name.clone()));
            }
            "summary" => {
                self.hostscan.alive = h.alive.as_i64().unwrap_or(0);
                self.hostscan.dead = h.dead;
                self.hostscan.total = h.total;
            }
            "deep" => {
                if let Some(info) = h.info {
                    self.hostscan.detail_ip = h.ip.clone();
                    self.hostscan.detail = Some(info);
                    self.hostscan.scanning = None;
                }
            }
            _ => {}
        }
    }

    /// 点了活着的格子，我就单独拉一个 deep_scan 进程，结果异步回来。
    fn start_deep_scan(&mut self, ip: String, ttl: i64) {
        self.hostscan.scanning = Some(ip.clone());
        self.hostscan.detail_ip = ip.clone();
        self.hostscan.detail = None;
        let params = vec![
            ("ip".to_string(), ip.clone()),
            ("ttl".to_string(), ttl.to_string()),
            ("smb".to_string(), self.smb_enabled.to_string()),
            ("do_ports".to_string(), "true".to_string()),
        ];
        match run_action(&self.python, &self.app_dir, "deep_scan", &params) {
            Ok(handle) => self.deep_rx = Some(handle.rx),
            Err(e) => {
                self.hostscan.scanning = None;
                self.push_log("ERROR", format!("深度扫描启动失败：{}", e));
            }
        }
    }

    /// 每帧我把深度扫描那个独立进程的事件抽干净。
    fn drain_deep_events(&mut self) {
        let events = self.deep_rx.as_ref().map(|rx| {
            let mut out = Vec::new();
            while let Ok(ev) = rx.try_recv() { out.push(ev); }
            out
        }).unwrap_or_default();
        let mut finished = false;
        for ev in events {
            match ev {
                BridgeEvent::Message(m) => {
                    if let Some(h) = m.as_hostscan() {
                        self.apply_hostscan(h);
                    }
                }
                BridgeEvent::Exited(_) => finished = true,
                BridgeEvent::IoError(e) => self.push_log("ERROR", format!("深度扫描读取失败：{}", e)),
                BridgeEvent::BadLine(_) => {}
                BridgeEvent::Stderr(text) => {
                    // 深度扫描是独立进程，异常同样要留证
                    let tail = stderr_error_tail(&text);
                    if !tail.is_empty() {
                        for l in tail.lines() { self.push_log("ERROR", l.to_string()); }
                    }
                }
            }
        }
        if finished { self.deep_rx = None; }
    }

    // ---- 动态选项（U5）：带 options_provider 的参数，走 param_options 去要 ----

    /// 我扔个后台线程去调 `--bridge-action param_options`，拿回来的结果在界面帧里合并。
    /// 拉失败我就先缓存个空列表，省得每帧都去试；要重来用户点那个 ⟳ 就行。
    fn fetch_dyn_options(&mut self, tool_id: String, key: String) {
        let mk = format!("{}/{}", tool_id, key);
        if self.dyn_pending.contains(&mk) { return; }
        self.dyn_pending.insert(mk.clone());
        self.dyn_options.remove(&mk); // 手动刷新场景清掉旧值
        let (tx, rx) = std::sync::mpsc::channel();
        let py = self.python.clone();
        let dir = self.app_dir.clone();
        // 把当前表单值一并带上：crc_trend 的日期/设备下拉取决于
        // 用户选的 history_dir，不带就只能拿到默认目录的数据
        let mut params = vec![
            ("tool_id".to_string(), tool_id.clone()),
            ("key".to_string(), key.clone()),
        ];
        if let Some(form) = self.forms.get(&tool_id) {
            for (k, v) in form {
                params.push((k.clone(), v.as_param()));
            }
        }
        self.dyn_rxs.push(rx);
        std::thread::spawn(move || {
            let opts = match call_action(&py, &dir, "param_options", &params) {
                Ok(v) => {
                    let mut out = Vec::new();
                    if let Some(arr) = v.get("options").and_then(|x| x.as_array()) {
                        for o in arr {
                            out.push((
                                o.get("label").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                                o.get("value").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                            ));
                        }
                    }
                    out
                }
                Err(_) => Vec::new(),
            };
            let _ = tx.send((mk, opts));
        });
    }

    /// 每帧把后台拉完的结果收编进来。
    fn drain_dyn_options(&mut self) {
        if self.dyn_rxs.is_empty() { return; }
        let mut done: Vec<(String, Vec<(String, String)>)> = Vec::new();
        self.dyn_rxs.retain(|rx| match rx.try_recv() {
            Ok(x) => { done.push(x); false }
            Err(std::sync::mpsc::TryRecvError::Disconnected) => false,
            Err(std::sync::mpsc::TryRecvError::Empty) => true,
        });
        for (mk, opts) in done {
            self.dyn_pending.remove(&mk);
            self.dyn_options.insert(mk, opts);
        }
    }

    /// 每帧收编设备清单预览的结果，填回 device_preview 供表单下方回显。
    fn drain_preview(&mut self) {
        if self.pending_preview_rxs.is_empty() { return; }
        let mut done: Vec<(String, Option<serde_json::Value>)> = Vec::new();
        self.pending_preview_rxs.retain(|rx| match rx.try_recv() {
            Ok(x) => { done.push(x); false }
            Err(std::sync::mpsc::TryRecvError::Disconnected) => false,
            Err(std::sync::mpsc::TryRecvError::Empty) => true,
        });
        for (key, got) in done {
            // 注意：call_action 成功的返回值已经是 payload.data 了（fail 会走 Err）。
            // 我早先在这儿又查了一遍 ok 字段，导致永远判成"清单读取失败"，
            // 「已加载 N 台」就从来没露过面。
            let entry = match got {
                Some(d) => {
                    let count = d.get("count").and_then(|x| x.as_i64()).unwrap_or(0);
                    let errs = d.get("errors").and_then(|x| x.as_array()).cloned().unwrap_or_default();
                    let lines: Vec<String> = errs.iter().take(4)
                        .map(|e| e.as_str().unwrap_or("").to_string())
                        .filter(|s| !s.is_empty()).collect();
                    (count, lines)
                }
                None => (0, vec!["清单读取失败".into()]),
            };
            self.device_preview.insert(key, entry);
        }
    }

    // ---- 定时和凭证这两个管理窗口 ----
    fn load_daily_config(&mut self) {
        match call_action(&self.python, &self.app_dir, "daily_config_get", &[]) {
            Ok(v) => {
                if let Ok(cfg) = serde_json::from_value::<DailyConfig>(v) {
                    self.daily_dlg.cfg = cfg;
                    self.daily_dlg.msg = "已加载配置".into();
                }
            }
            Err(e) => self.daily_dlg.msg = format!("加载失败：{}", e),
        }
    }

    fn save_daily_config(&mut self) {
        let c = &self.daily_dlg.cfg;
        let kv = format!(
            "devices={};archive_root={};concurrency={};timeout={};skip_collect={};backup_enabled={};backup_root={};daily_time={};auto_enabled={}",
            c.devices, c.archive_root, c.concurrency, c.timeout,
            c.skip_collect, c.backup_enabled, c.backup_root, c.daily_time,
            c.auto_enabled);
        let params = vec![("kv".to_string(), kv)];
        match call_action(&self.python, &self.app_dir, "daily_config_set", &params) {
            Ok(_) => self.daily_dlg.msg = "已保存配置".into(),
            Err(e) => self.daily_dlg.msg = format!("保存失败：{}", e),
        }
    }

    fn load_schedule(&mut self) {
        match call_action(&self.python, &self.app_dir, "schedule_list", &[]) {
            Ok(v) => {
                if let Ok(d) = serde_json::from_value::<network_toolkit_ui::model::ScheduleData>(v) {
                    self.schedule_dlg.entries = d.entries;
                    self.schedule_dlg.running = if self.sched_running.is_empty() {
                        d.running
                    } else {
                        self.sched_running.clone()
                    };
                    self.schedule_dlg.msg = String::new();
                }
            }
            Err(e) => self.schedule_dlg.msg = format!("加载失败：{}", e),
        }
    }

    fn schedule_op(&mut self, op: &str, key: String, at: String, enabled: bool) {
        if op == "run_now" {
            // 立即运行必须走常驻调度进程：一次性 bridge-action 进程
            // 拉起任务后随即退出，会把任务一起带走（假成功）
            self.schedule_dlg.msg = match self.sched_daemon.as_mut() {
                Some(d) => match d.run_now(&key) {
                    Ok(()) => "已发送立即运行，进度见下方调度日志".to_string(),
                    Err(e) => format!("立即运行发送失败：{}", e),
                },
                None if self.sched_duplicate => {
                    "已有另一个程序实例在负责定时触发，请在那个实例里立即运行".to_string()
                }
                None => "常驻调度未启动（Python 环境或清单异常），无法立即运行".to_string(),
            };
            return;
        }
        let action = format!("schedule_{}", op);
        let mut params = vec![("key".to_string(), key.clone())];
        if op == "set" {
            params.push(("at".to_string(), at));
            params.push(("enabled".to_string(), enabled.to_string()));
            // F7：把该工具当前表单参数一并同步进定时快照（对齐 Python UI
            // 的 _sync_sched_params）。以前只传 key/at/enabled，到点跑的
            // 是旧参数甚至空参数。表单没打开过该工具则不传，保留旧快照。
            if let Some(form) = self.forms.get(&key) {
                let kinds: std::collections::HashMap<String, String> = self
                    .manifest.as_ref()
                    .and_then(|m| m.tools.iter().find(|t| t.id == key))
                    .map(|t| t.params.iter()
                        .map(|p| (p.key.clone(), p.kind.clone())).collect())
                    .unwrap_or_default();
                let mut map = serde_json::Map::new();
                for (k, v) in form.iter() {
                    let kind = kinds.get(k).map(|s| s.as_str()).unwrap_or("");
                    map.insert(k.clone(), serde_json::Value::String(
                        clean_param(kind, &v.as_param())));
                }
                params.push(("params_json".to_string(),
                             serde_json::Value::Object(map).to_string()));
            }
        }
        let msg = match call_action(&self.python, &self.app_dir, &action, &params) {
            Ok(_) => { self.load_schedule(); "操作成功".to_string() }
            Err(e) => format!("操作失败：{}", e),
        };
        self.schedule_dlg.msg = msg;
    }

    // ---- 常驻调度 sidecar ----

    /// 自测/CI 模式不拉 sidecar：真机自测打开界面不该触发真实定时任务。
    /// 现场排查也可设 NTK_DISABLE_SCHEDULER=1 临时关掉。
    fn scheduler_disabled() -> bool {
        std::env::var("NTK_UI_SELFTEST_TOOL").is_ok()
            || matches!(std::env::var("NTK_DISABLE_SCHEDULER").as_deref(),
                        Ok("1") | Ok("true") | Ok("yes"))
    }

    fn sched_log(&mut self, line: String) {
        self.sched_logs.push(line);
        if self.sched_logs.len() > 500 {
            self.sched_logs.drain(..self.sched_logs.len() - 500);
        }
    }

    fn start_scheduler_daemon(&mut self) {
        if self.sched_daemon.is_some() || self.sched_duplicate
            || self.manifest.is_none() || Self::scheduler_disabled() {
            return;
        }
        match SchedulerDaemon::spawn(&self.python, &self.app_dir) {
            Ok(d) => {
                self.sched_daemon = Some(d);
                self.sched_restart_at = None;
            }
            Err(e) => {
                self.sched_log(format!("⚠ {}", e));
                self.schedule_sched_restart();
            }
        }
    }

    /// sidecar 意外退出后退避重启：5 秒起翻倍、封顶 60 秒，
    /// 连续失败 10 次就停（Python 环境坏了别无限拉进程刷日志），
    /// 用户点清单「重试」可重新拉起。duplicate 不走这里。
    fn schedule_sched_restart(&mut self) {
        if self.sched_restarts >= 10 {
            self.sched_restart_at = None;
            self.sched_log("⚠ 常驻调度多次重启失败，已停止重试；修复 Python 环境后点清单「重试」".into());
            return;
        }
        let secs = (5u64 << self.sched_restarts.min(4)).min(60);
        self.sched_restarts += 1;
        self.sched_restart_at = Some(
            std::time::Instant::now() + std::time::Duration::from_secs(secs));
    }

    fn sched_status_text(&self) -> String {
        if self.sched_duplicate {
            "定时：另一实例负责触发".to_string()
        } else if self.sched_daemon.is_some() {
            if self.sched_running.is_empty() {
                "定时：就绪".to_string()
            } else {
                format!("定时运行中：{}", self.sched_running)
            }
        } else if Self::scheduler_disabled() {
            "定时：已禁用".to_string()
        } else if self.sched_restart_at.is_some() {
            "定时：已退出，等待重启".to_string()
        } else {
            "定时：未启动".to_string()
        }
    }

    /// 每帧收 sidecar 事件：日志/状态/运行结束回显，退出则安排重启。
    fn drain_scheduler(&mut self) {
        // 到重启时间了就拉起（退避见 schedule_sched_restart）
        if self.sched_daemon.is_none() && !self.sched_duplicate {
            if let Some(at) = self.sched_restart_at {
                if std::time::Instant::now() >= at {
                    self.sched_restart_at = None;
                    self.start_scheduler_daemon();
                }
            }
        }
        let events = match self.sched_daemon.as_ref() {
            Some(d) => d.try_recv(),
            None => return,
        };
        let mut exited: Option<i32> = None;
        let mut reload_list = false;
        for ev in events {
            match ev {
                BridgeEvent::Message(m) if m.msg_type == "scheduler" => {
                    let p = &m.payload;
                    let text = |k: &str| p.get(k).and_then(|v| v.as_str())
                        .unwrap_or("").to_string();
                    match text("event").as_str() {
                        "ready" => {
                            self.sched_restarts = 0;
                            self.sched_running = text("running");
                            self.sched_log("常驻调度已启动：应用开着时到点自动执行定时任务".into());
                        }
                        "duplicate" => {
                            self.sched_duplicate = true;
                            self.sched_log(format!("⚠ {}", text("message")));
                        }
                        "log" => self.sched_log(text("line")),
                        "status" => self.sched_running = text("running"),
                        "run_now_result" => {
                            self.schedule_dlg.msg = text("message");
                            self.sched_log(text("message"));
                        }
                        "run_done" => {
                            let code = p.get("code").and_then(|v| v.as_i64()).unwrap_or(-1);
                            let out = text("output_dir");
                            self.sched_log(format!(
                                "定时任务 {} 结束（退出码 {}）{}",
                                text("key"), code,
                                if out.is_empty() { String::new() }
                                else { format!("，结果目录：{}", out) }));
                            reload_list = self.schedule_dlg.open;
                        }
                        _ => {}
                    }
                }
                BridgeEvent::Exited(code) => exited = Some(code),
                BridgeEvent::Stderr(tail) => {
                    for line in tail.lines().filter(|l| !l.trim().is_empty()) {
                        self.sched_log(format!("[调度进程] {}", line));
                    }
                }
                BridgeEvent::BadLine(line) => {
                    self.sched_log(format!("⚠ 调度协议坏行：{}", line));
                }
                BridgeEvent::IoError(e) => {
                    self.sched_log(format!("⚠ 调度进程输出读取失败：{}", e));
                }
                _ => {}
            }
        }
        if let Some(code) = exited {
            self.sched_daemon = None;
            self.sched_running.clear();
            if self.sched_duplicate || code == 3 {
                // 退出码 3 = 已有另一实例负责触发（duplicate 事件的兜底）
                self.sched_duplicate = true;
                // 另一实例在负责是正常状态，不重启、不刷屏
                self.sched_log("本实例不负责定时触发（另一实例运行中）".into());
            } else {
                self.sched_log(format!("⚠ 常驻调度进程已退出（退出码 {}），将自动重启", code));
                self.schedule_sched_restart();
            }
        }
        if reload_list {
            self.load_schedule();
        }
    }

    fn load_credentials(&mut self) {
        match call_action(&self.python, &self.app_dir, "credential_list", &[]) {
            Ok(v) => {
                if let Ok(d) = serde_json::from_value::<network_toolkit_ui::model::CredentialData>(v) {
                    self.cred_dlg.items = d.items;
                    self.cred_dlg.msg = String::new();
                }
            }
            Err(e) => self.cred_dlg.msg = format!("加载失败：{}", e),
        }
    }

    fn save_credential(&mut self) {
        let name = self.cred_dlg.edit_name.clone();
        if name.is_empty() {
            self.cred_dlg.msg = "名称不能为空".into();
            return;
        }
        // secret/enable 留空 = 保留原值（后端语义）；参数经 stdin 传，不进命令行
        let mut params = vec![
            ("name".to_string(), name),
            ("username".to_string(), self.cred_dlg.edit_user.clone()),
            ("secret".to_string(), self.cred_dlg.edit_secret.clone()),
            ("enable".to_string(), self.cred_dlg.edit_enable.clone()),
        ];
        if self.cred_dlg.clear_enable {
            params.push(("clear_enable".to_string(), "true".to_string()));
        }
        let msg = match call_action(&self.python, &self.app_dir, "credential_set", &params) {
            Ok(_) => {
                self.cred_dlg.edit_secret.clear();
                self.cred_dlg.edit_enable.clear();
                self.cred_dlg.clear_enable = false;
                self.load_credentials();
                "已保存（密码不回显）".to_string()
            }
            Err(e) => format!("保存失败：{}", e),
        };
        self.cred_dlg.msg = msg;
    }

    fn delete_credential(&mut self, name: String) {
        let params = vec![("name".to_string(), name)];
        let msg = match call_action(&self.python, &self.app_dir, "credential_delete", &params) {
            Ok(_) => { self.load_credentials(); "已删除".to_string() }
            Err(e) => format!("删除失败：{}", e),
        };
        self.cred_dlg.msg = msg;
    }

    // ---- 结果表的排序、筛选、导出、历史 ----
    fn load_history(&mut self) {
        let tool_id = self.selected.clone().unwrap_or_default();
        let params = vec![("tool_id".to_string(), tool_id)];
        match call_action(&self.python, &self.app_dir, "history_list", &params) {
            Ok(v) => {
                #[derive(Deserialize)]
                struct Wrap { items: Vec<HistoryItem> }
                match serde_json::from_value::<Wrap>(v) {
                    Ok(w) => {
                        self.history_dlg.items = w.items;
                        self.history_dlg.msg = String::new();
                    }
                    Err(e) => self.history_dlg.msg = format!("解析失败：{}", e),
                }
            }
            Err(e) => self.history_dlg.msg = format!("加载失败：{}", e),
        }
    }

    fn load_history_result(&mut self, dir: String) {
        let tool_id = self.selected.clone().unwrap_or_default();
        let params = vec![
            ("tool_id".to_string(), tool_id),
            ("dir".to_string(), dir),
        ];
        match call_action(&self.python, &self.app_dir, "history_load", &params) {
            Ok(v) => {
                #[derive(Deserialize)]
                struct Wr { columns: Vec<String>, rows: Vec<Vec<String>> }
                match serde_json::from_value::<Wr>(v) {
                    Ok(w) => {
                        self.result_cols = w.columns;
                        self.result_rows = w.rows;
                        self.history_dlg.open = false;
                        self.history_dlg.msg = String::new();
                        self.push_log("INFO", "已加载历史结果".into());
                    }
                    Err(e) => self.history_dlg.msg = format!("解析失败：{}", e),
                }
            }
            Err(e) => self.history_dlg.msg = format!("加载失败：{}", e),
        }
    }

/// 当前筛选/排序后的可见行索引，渲染和导出共用同一口径。
    fn visible_indices(&self) -> Vec<usize> {
        let cols = if self.result_cols.is_empty() {
            (1..=self.result_rows.first().map(|r| r.len()).unwrap_or(1)).map(|i| format!("列{}", i)).collect::<Vec<_>>()
        } else { self.result_cols.clone() };
        let filter_lc = self.filter_text.trim().to_lowercase();
        let mut view: Vec<usize> = if filter_lc.is_empty() {
            (0..self.result_rows.len()).collect()
        } else {
            self.result_rows.iter().enumerate()
                .filter(|(_, r)| r.iter().any(|c| c.to_lowercase().contains(&filter_lc)))
                .map(|(i, _)| i).collect()
        };
        if self.status_filter != StatusFilter::All {
            if let Some(si) = cols.iter().position(|c| c == "状态") {
                view.retain(|&ri| {
                    let st = self.result_rows[ri].get(si).map(|x| x.as_str()).unwrap_or("");
                    match self.status_filter {
                        StatusFilter::Success => status_class(st) == Some(true),
                        StatusFilter::Fail => status_class(st) == Some(false),
                        StatusFilter::All => true,
                    }
                });
            }
        }
        if let Some(ci) = self.sort_col {
            view.sort_by(|&a, &b| {
                let av = self.result_rows[a].get(ci).map(|x| x.as_str()).unwrap_or("");
                let bv = self.result_rows[b].get(ci).map(|x| x.as_str()).unwrap_or("");
                let ord = cmp_cells(av, bv);
                if self.sort_asc { ord } else { ord.reverse() }
            });
        }
        view
    }

    fn export_current_result(&mut self) {
        if self.result_rows.is_empty() {
            self.export_msg = "无结果可导出".into();
            return;
        }
        if self.export_path.trim().is_empty() {
            self.export_msg = "请填写导出路径".into();
            return;
        }
        // 后缀跟导出类型对齐：点 Excel 就给 .xlsx，点 CSV 就给 .csv
        let want_ext = if self.export_kind == ExportKind::Excel { "xlsx" } else { "csv" };
        let mut p = self.export_path.clone();
        if std::path::Path::new(&p).extension().and_then(|x| x.to_str()).map(|x| x.to_lowercase()).as_deref() != Some(want_ext) {
            p = format!("{}.{}", p, want_ext);
            self.export_path = p.clone();
        }
        // 导出当前筛选/排序后看到的行（与 Python 版一致）：以前导全量原始行，
        // 筛出失败清单导出却拿到全部，现场容易发错。
        let visible = self.visible_indices();
        let export_rows: Vec<&Vec<String>> = visible.iter().map(|&i| &self.result_rows[i]).collect();
        let cols = self.result_cols.join("|");
        let rows_json = serde_json::to_string(&export_rows).unwrap_or_else(|_| "[]".into());
        let params = vec![
            ("path".to_string(), p.clone()),
            ("columns".to_string(), cols),
            ("rows".to_string(), rows_json),
        ];
        self.export_msg = match call_action(&self.python, &self.app_dir, "export_result", &params) {
            Ok(v) => format!("已导出 {} 行：{}", export_rows.len(), v.get("path").and_then(|x| x.as_str()).unwrap_or("")),
            Err(e) => format!("导出失败：{}", e),
        };
    }

    /// 打开当前工具的结果目录（对齐原 open_output_dir），顺手刷新文件列表。
    fn open_result_dir(&mut self) {
        let tool_id = self.selected.clone().unwrap_or_default();
        // 工具声明了 result_files_param 的话，「打开目录」开的就该是这个参数指的目录，
        // 跟原版 _result_files_folder 一致；没声明才退回到 output 下的任务目录。
        if let Some(t) = self.tool() {
            if !t.result_files_param.is_empty() {
                let folder = self.forms.get(&tool_id)
                    .and_then(|m| m.get(&t.result_files_param))
                    .map(|v| v.as_param()).unwrap_or_default();
                if !folder.trim().is_empty() {
                    let params = vec![("folder".to_string(), folder.clone())];
                    match call_action(&self.python, &self.app_dir, "open_path", &params) {
                        Ok(_) => self.push_log("INFO", format!("已打开结果目录：{}", folder)),
                        Err(e) => self.export_msg = format!("打开失败：{}", e),
                    }
                    self.load_result_files(tool_id, String::new());
                    return;
                }
            }
        }
        // 优先用 control 里的 output_dir（本次运行的），取最后一段目录名
        let rel = self.control.as_ref()
            .and_then(|c| if c.output_dir.is_empty() { None } else { Some(c.output_dir.clone()) })
            .and_then(|d| std::path::Path::new(&d).file_name().map(|x| x.to_string_lossy().into_owned()))
            .unwrap_or_default();
        let params = vec![
            ("tool_id".to_string(), tool_id.clone()),
            ("dir".to_string(), rel.clone()),
        ];
        match call_action(&self.python, &self.app_dir, "open_output_dir", &params) {
            Ok(v) => {
                let dir = v.get("dir").and_then(|x| x.as_str()).unwrap_or("").to_string();
                self.push_log("INFO", format!("已打开结果目录：{}", dir));
                self.load_result_files(tool_id, rel);
            }
            Err(e) => self.export_msg = format!("打开失败：{}", e),
        }
    }

    /// 刷新参数区右侧的历史结果列表（对齐原 _refresh_result_files）。
    /// 目录不猜 output 子目录，取工具自己声明的 result_files_param 参数值。
    /// 原版这里特意放后台线程：结果目录常在共享盘上，glob 一卡就是几秒，
    /// 主线程干等就是「切个工具界面没反应」。我也丢给线程，扫完下一帧收编。
    fn load_result_files(&mut self, tool_id: String, _rel: String) {
        let tool = match self.tool() { Some(t) => t.clone(), None => return };
        if tool.result_files_param.is_empty() {
            self.result_files.clear();
            return;
        }
        let folder = self.forms.get(&tool_id)
            .and_then(|m| m.get(&tool.result_files_param))
            .map(|v| v.as_param()).unwrap_or_default();
        if folder.trim().is_empty() {
            self.result_files.clear();
            return;
        }
        // 等后台扫的时候先把旧工具的文件清掉，别让人误点
        self.result_files.clear();
        let params = vec![
            ("tool_id".to_string(), tool_id),
            ("folder".to_string(), folder),
        ];
        let py = self.python.clone();
        let dir = self.app_dir.clone();
        let (tx, rx) = std::sync::mpsc::channel();
        self.pending_files_rx = Some(rx);
        std::thread::spawn(move || {
            let got = call_action(&py, &dir, "tool_list_files", &params).ok();
            let _ = tx.send(got);
        });
    }

    /// 收编后台扫出来的文件列表。
    fn drain_result_files(&mut self) {
        let rx = match self.pending_files_rx.take() { Some(r) => r, None => return };
        match rx.try_recv() {
            Ok(got) => {
                self.result_files = got
                    .and_then(|v| v.get("files").and_then(|x| x.as_array()).cloned())
                    .map(|arr| arr.iter().filter_map(|x| {
                        let name = x.get("name").and_then(|s| s.as_str())?;
                        let path = x.get("path").and_then(|s| s.as_str())?;
                        Some((name.to_string(), path.to_string()))
                    }).collect())
                    .unwrap_or_default();
            }
            Err(std::sync::mpsc::TryRecvError::Empty) => {
                // 还没扫完，把 handle 放回去下一帧再收
                self.pending_files_rx = Some(rx);
            }
            Err(std::sync::mpsc::TryRecvError::Disconnected) => {}
        }
    }

    /// 双击历史结果把它读进结果表（对齐原 _open_selected_result）。
    fn load_tool_result_file(&mut self, path: String) {
        let tool_id = self.selected.clone().unwrap_or_default();
        let params = vec![
            ("tool_id".to_string(), tool_id),
            ("path".to_string(), path),
        ];
        match call_action(&self.python, &self.app_dir, "tool_load_file", &params) {
            Ok(v) => {
                #[derive(Deserialize)]
                struct Wr { columns: Vec<String>, rows: Vec<Vec<String>> }
                match serde_json::from_value::<Wr>(v) {
                    Ok(w) => {
                        self.result_cols = w.columns;
                        self.result_rows = w.rows;
                        self.active_tab = "result".into();
                        self.push_log("INFO", format!("已载入历史结果（{} 行）", self.result_rows.len()));
                    }
                    Err(e) => self.export_msg = format!("解析失败：{}", e),
                }
            }
            Err(e) => self.export_msg = format!("载入失败：{}", e),
        }
    }

    /// 打开我自绘的文件选择器：按参数类型决定选文件还是目录，目录从当前路径或 exe 目录起。
    fn open_picker(&mut self, key: String, spec: &ParamSpec) {
        // 直接弹 Windows 系统自带的选择框，不再用自绘弹窗
        let tool_id = self.selected.clone().unwrap_or_default();
        let cur = self.forms.get(&tool_id)
            .and_then(|m| m.get(&key)).map(|v| v.as_param()).unwrap_or_default();
        let cur = clean_path(&cur);
        let start_dir = {
            let p = std::path::Path::new(&cur);
            if !cur.is_empty() && p.is_dir() { p.to_path_buf() }
            else if !cur.is_empty() { p.parent().map(|x| x.to_path_buf()).unwrap_or_else(|| std::path::PathBuf::from(&self.app_dir)) }
            else { std::path::PathBuf::from(&self.app_dir) }
        };
        let picked = native_pick(&start_dir, spec.kind == "dir");
        if let Some(path) = picked {
            let chosen = path.to_string_lossy().into_owned();
            if let Some(form) = self.forms.get_mut(&tool_id) {
                form.insert(key.clone(), FormValue::Text(chosen.clone()));
            }
            if spec.kind == "device_list" {
                self.refresh_device_preview(tool_id, key, chosen);
            }
        }
    }

    /// 列当前目录的子项：目录在前、文件在后，按名字排。
    fn refresh_picker_entries(&mut self) {
        let dir = self.picker.current.clone();
        match std::fs::read_dir(&dir) {
            Ok(rd) => {
                let mut dirs = Vec::new();
                let mut files = Vec::new();
                for ent in rd.flatten() {
                    let name = ent.file_name().to_string_lossy().into_owned();
                    let is_dir = ent.path().is_dir();
                    // 设备清单/文件模式只列目录和"看得过去"的文件，隐藏系统文件
                    if is_dir { dirs.push((name, true)); }
                    else { files.push((name, false)); }
                }
                dirs.sort_by(|a, b| a.0.to_lowercase().cmp(&b.0.to_lowercase()));
                files.sort_by(|a, b| a.0.to_lowercase().cmp(&b.0.to_lowercase()));
                // 文件模式按扩展名过滤
                if self.picker.kind == PickerKind::File {
                    // 扩展名过滤交给确认时判断，列表里先都显示，免得漏
                }
                dirs.extend(files);
                self.picker.entries = dirs;
                self.picker.err.clear();
            }
            Err(e) => {
                self.picker.entries.clear();
                self.picker.err = format!("无法读取目录：{}", e);
            }
        }
    }

    /// 选完路径回填到表单，并触发设备清单预览。
    fn confirm_picker(&mut self) {
        let chosen = {
            let p = &self.picker;
            let raw = clean_path(&p.path_input);
            if raw.is_empty() { return; }
            let path = std::path::Path::new(&raw);
            // 相对路径我拼上当前目录
            if path.is_absolute() { raw.clone() }
            else {
                std::path::Path::new(&p.current).join(raw).to_string_lossy().into_owned()
            }
        };
        let key = self.picker.key.clone();
        let kind = self.picker.kind;
        let tool_id = self.selected.clone().unwrap_or_default();
        if let Some(form) = self.forms.get_mut(&tool_id) {
            form.insert(key.clone(), FormValue::Text(chosen.clone()));
        }
        self.picker.open = false;
        if kind == PickerKind::DeviceList {
            self.refresh_device_preview(tool_id, key, chosen);
        }
    }

    /// 设备清单加载完立即回显"已加载 N 台"（对齐 form_builder.refresh_device_count）。
    fn refresh_device_preview(&mut self, tool_id: String, key: String, path: String) {
        let no_cred = self.manifest.as_ref()
            .and_then(|m| m.tools.iter().find(|t| t.id == tool_id))
            .map(|t| t.device_list_no_credential).unwrap_or(false);
        let (tx, rx) = std::sync::mpsc::channel();
        let py = self.python.clone();
        let dir = self.app_dir.clone();
        std::thread::spawn(move || {
            let params = vec![
                ("path".to_string(), path),
                ("no_credential".to_string(), no_cred.to_string()),
            ];
            let got = call_action(&py, &dir, "device_list_preview", &params).ok();
            let _ = tx.send((format!("{}/{}", tool_id, key), got));
        });
        // 借用不了 self，我用一个待处理队列，下一帧统一收编（下面字段补）
        self.pending_preview_rxs.push(rx);
    }

    fn drain_events(&mut self) {
        let mut events = self.session.as_ref().map(|s| s.try_recv()).unwrap_or_default();
        let viewing_running = self.selected.is_some() && self.selected == self.running_tool;
        if !viewing_running && self.running_tool.is_some() {
            // 人在别的工具页：事件先攒着，别把结果/日志写进当前工具
            self.stashed_events.append(&mut events);
            return;
        }
        if !self.stashed_events.is_empty() {
            let mut all = std::mem::take(&mut self.stashed_events);
            all.append(&mut events);
            events = all;
        }
        let mut refresh_files: Option<String> = None;
        let mut auto_tab = false; // 任务收尾后要不要自动切到有内容的页
        for ev in events {
            match ev {
                BridgeEvent::Message(m) => {
                    if let Some(l) = m.as_log() {
                        self.push_log(&l.level, l.msg);
                    } else if let Some(p) = m.as_progress() {
                        self.progress = (p.current, p.total, p.item);
                    } else if let Some(r) = m.as_result() {
                        self.result_rows.push(RawMessage::row_to_strings(&r.row));
                    } else if let Some(c) = m.as_chart() {
                        if let Some(data) = c.chartdata {
                            // ping 那种实时图带 key，同 key 我就替换掉，看着像一点点长出来；
                            // crc_trend 那种静态图 key 是空的，我就往后追加。
                            if !data.key.is_empty() {
                                if let Some(pos) = self.charts.iter().position(|x| x.key == data.key) {
                                    self.charts[pos] = data;
                                } else {
                                    self.charts.push(data);
                                }
                            } else {
                                self.charts.push(data);
                            }
                        }
                    } else if let Some(h) = m.as_hostscan() {
                        self.apply_hostscan(h);
                    } else if let Some(e) = m.as_error() {
                        // 以前这条消息被整个吞了，用户点了运行啥也看不到。
                        // 现在错误既进日志也弹窗，跟原 Python 的 show_error 一个效果。
                        self.push_log("ERROR", e.msg.clone());
                        self.notice = NoticeState {
                            open: true,
                            title: if e.code.is_empty() { "任务失败".into() } else { format!("任务失败 · {}", e.code) },
                            body: if e.detail.is_empty() { e.msg.clone() } else { format!("{}\n{}", e.msg, e.detail) },
                            kind: NoticeKind::Error,
                        };
                    } else if let Some(d) = m.as_done() {
                        // done 的 summary 比 control 的 stats 全，我留着给汇总页和 KPI 兜底
                        self.done_summary = Some(d.summary);
                    } else if m.is_control()
                        && m.as_control().map(|c| c.event == "cancelling").unwrap_or(false) {
                        // Python 已受理取消的确认：状态切「取消中」等 CANCELLED
                        // 终态，不覆盖汇总、不切页
                        self.cancelling = true;
                        self.push_log("WARN",
                            "工具已确认取消，正在收尾（已完成部分会落盘）…".into());
                    } else if m.is_control() {
                        self.control = m.as_control();
                        self.cancelling = false;
                        // 先把要用的字段 clone 出来，松开 self.control 的借用，
                        // 不然下面 push_log（&mut self）会跟这个借用打架
                        let (state, exit, out_dir) = self.control.as_ref()
                            .map(|c| (c.state.clone(), c.exit_code, c.output_dir.clone()))
                            .unwrap_or_default();
                        if state == "CANCELLED" {
                            self.push_log("WARN", format!(
                                "任务已取消：已完成部分已落盘（退出码 {}）", exit));
                        } else {
                            self.push_log(
                                "INFO",
                                format!("任务结束：state={} exit={} 耗时统计 {:?}", state, exit,
                                    self.control.as_ref().map(|c| &c.stats)),
                            );
                        }
                        // 失败了但没收到 error 消息（比如引擎直接 FAILED），也要让用户看见。
                        // 光说"看日志"等于让人自己翻，我把最后一条 ERROR 日志原文放弹窗里。
                        if state == "FAILED" && !self.notice.open {
                            let last_err = self.logs.iter().rev()
                                .find(|(lv, _)| lv == "ERROR")
                                .map(|(_, m)| m.clone());
                            let body = match last_err {
                                Some(m) => m,
                                None => format!("任务以失败状态结束（退出码 {}）。请查看日志定位原因。", exit),
                            };
                            self.notice = NoticeState {
                                open: true,
                                title: "任务失败".into(),
                                body,
                                kind: NoticeKind::Error,
                            };
                        }
                        // 任务结束刷新结果目录文件列表（对齐原 done 里的 _refresh_result_files）
                        if !out_dir.is_empty() {
                            let rel = std::path::Path::new(&out_dir)
                                .file_name().map(|x| x.to_string_lossy().into_owned()).unwrap_or_default();
                            refresh_files = Some(rel);
                        }
                        // 原版 _select_best_tab：跑完自动跳到最该看的那页，
                        // 不然 crc_trend 跑完还停在结果页，用户以为没出图
                        auto_tab = true;
                    }
                }
                BridgeEvent::BadLine(line) => self.push_log("WARN", format!("忽略坏行：{}", line)),
                BridgeEvent::IoError(e) => self.push_log("ERROR", format!("读取失败：{}", e)),
                BridgeEvent::Stderr(text) => { self.last_stderr = Some(text); }
                BridgeEvent::Exited(code) => {
                    self.push_log("INFO", format!("子进程退出码：{}", code));
                    // 取消终态退出码 3 / 强杀后退出都不是 Python 崩溃，
                    // 别把 stderr 尾巴当异常弹窗吓用户
                    let was_cancelling = self.cancelling
                        || self.control.as_ref().map(|c| c.state == "CANCELLED").unwrap_or(false);
                    self.cancelling = false;
                    // 非 0 退出就把 Python 的异常尾巴翻出来。以前 stderr 直接进 null，
                    // Windows 上缺依赖/编码炸只表现成"跑完了，一行结果都没有"。
                    if code != 0 && !was_cancelling {
                        if let Some(txt) = self.last_stderr.take() {
                            let tail = stderr_error_tail(&txt);
                            if !tail.is_empty() {
                                for l in tail.lines() { self.push_log("ERROR", l.to_string()); }
                                if self.notice.open {
                                    self.notice.body = format!("{}\n\n{}", self.notice.body, tail);
                                } else {
                                    self.notice = NoticeState {
                                        open: true,
                                        title: format!("Python 异常（退出码 {}）", code),
                                        body: tail,
                                        kind: NoticeKind::Error,
                                    };
                                }
                            }
                        }
                    }
                    self.session = None; // 进程已结束，释放句柄
                    self.running_tool = None;
                }
            }
        }
        if let Some(rel) = refresh_files {
            let tool_id = self.selected.clone().unwrap_or_default();
            self.load_result_files(tool_id, rel);
        }
        if auto_tab { self.pick_best_tab(); }
    }

    /// 跑完之后挑最有内容的页：网段扫描 > 图表 > 结果表 > 日志。
    /// 顺序是照着原版 _select_best_tab 定的，理由一样——别把刚画好的图盖住。
    fn pick_best_tab(&mut self) {
        let tabs = self.tool().map(|t| t.output_tabs.clone()).unwrap_or_default();
        let has_chart = !self.charts.is_empty();
        let has_result = !self.result_rows.is_empty();
        // 工具把 result 排第一位（如批量 Ping）说明结果表是主产出：
        // 跑完停在结果页，别被图表盖住让用户以为没返回结果
        let next = if tabs.iter().any(|t| t == "hostscan") {
            "hostscan"
        } else if tabs.first().map(|t| t.as_str()) == Some("result")
            && has_result && tabs.iter().any(|t| t == "result") {
            "result"
        } else if has_chart && tabs.iter().any(|t| t == "chart") {
            "chart"
        } else if has_result && tabs.iter().any(|t| t == "result") {
            "result"
        } else {
            "log"
        };
        self.active_tab = next.to_string();
    }

    fn running(&self) -> bool { self.session.is_some() }
}

impl eframe::App for MainApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        install_cjk_font(ctx);
        crate::theme::apply(ctx, self.dark);
        // egui 是事件驱动的：没有鼠标键盘事件它就不重绘，drain_events 也不会跑。
        // 之前我漏了这个——用户点完"运行"手一停，界面就冻在那一帧，子进程早就跑完把
        // 结果写进 channel 了，可界面永远不去收，看着就是"点了没结果"。
        // 只要有任务在跑或者后台线程还等着收活，我就自己叫重绘。
        let busy = self.running()
            || !self.pending_preview_rxs.is_empty()
            || self.pending_files_rx.is_some()
            || !self.dyn_rxs.is_empty()
            || self.deep_rx.is_some()
            || self.selfcheck.running;
        if busy {
            ctx.request_repaint_after(std::time::Duration::from_millis(60));
        }
        // F11 全屏 / Esc 退出全屏，跟原版 bind_all 一个口径。
        // 有弹窗开着时 Esc 先关弹窗，别把人正在填的表单顺带关了。
        let any_modal = self.notice.open || self.picker.open
            || self.history_dlg.open || self.daily_dlg.open
            || self.schedule_dlg.open || self.cred_dlg.open || self.selfcheck.open;
        if ctx.input(|i| i.key_pressed(egui::Key::F11)) {
            self.fullscreen = !self.fullscreen;
            ctx.send_viewport_cmd(egui::ViewportCommand::Fullscreen(self.fullscreen));
        }
        if ctx.input(|i| i.key_pressed(egui::Key::Escape)) && !any_modal && self.fullscreen {
            self.fullscreen = false;
            ctx.send_viewport_cmd(egui::ViewportCommand::Fullscreen(false));
        }
        // 自测模式（CI 真机验证用）：NTK_UI_SELFTEST_TOOL + NTK_UI_SELFTEST_PARAMS(JSON) 自动选工具、填参、运行
        if !self.selftest_done && self.manifest.is_some() {
            if let Ok(tool_id) = std::env::var("NTK_UI_SELFTEST_TOOL") {
                self.selftest_done = true;
                self.select_tool(&tool_id);
                if let Ok(raw) = std::env::var("NTK_UI_SELFTEST_PARAMS") {
                    if let Ok(v) = serde_json::from_str::<serde_json::Value>(&raw) {
                        if let (Some(obj), Some(form)) = (v.as_object(), self.forms.get_mut(&tool_id)) {
                            for (k, val) in obj {
                                let text = val.as_str().map(|x| x.to_string()).unwrap_or_else(|| val.to_string());
                                form.insert(k.clone(), FormValue::Text(text));
                            }
                        }
                    }
                }
                self.start_run();
                ctx.request_repaint();
            }
        }
        self.drain_events();
        if self.selftest_done { if let Ok(tab) = std::env::var("NTK_UI_SELFTEST_TAB") { self.active_tab = tab; } }
        self.drain_deep_events();
        self.drain_dyn_options();
        self.drain_preview();
        self.drain_result_files();
        self.drain_selfcheck();
        self.drain_scheduler();
        if self.sched_daemon.is_some() || self.sched_restart_at.is_some() {
            ctx.request_repaint_after(std::time::Duration::from_secs(1));
        }

        // ===== 先把数据备好：闭包里要读的我都 clone 成局部的，闭包里就不攥着 &self 了 =====
        let python_label = self.python.clone();
        let sched_label = self.sched_status_text();
        let sched_active = !self.sched_running.is_empty();
        let dark = self.dark;
        let running = self.running();
        let running_here = running && self.selected.is_some() && self.selected == self.running_tool;
        let manifest_err = self.manifest_error.clone();
        // 工具树我摆成 [(分类, id, 名字, 开发中, 是否选中)]
        let search_lc = self.search_text.trim().to_lowercase();
        let mut tree: Vec<(String, String, String, bool, bool)> = Vec::new();
        if let Some(m) = &self.manifest {
            let mut cats: Vec<String> = m.category_order.clone();
            for t in &m.tools {
                if !cats.contains(&t.category) { cats.push(t.category.clone()); }
            }
            for cat in &cats {
                for t in m.tools.iter().filter(|t| &t.category == cat) {
                    // 搜索框过滤名字和 id，对齐原 _render_tool_list
                    if !search_lc.is_empty()
                        && !t.name.to_lowercase().contains(&search_lc)
                        && !t.id.to_lowercase().contains(&search_lc) {
                        continue;
                    }
                    tree.push((cat.clone(), t.id.clone(), t.name.clone(), t.wip,
                               self.selected.as_deref() == Some(t.id.as_str())));
                }
            }
        }
        let has_manifest = self.manifest.is_some();
        let tool = self.tool().cloned(); // Option<Tool> 局部所有权
        let form_collapsed = self.form_collapsed;
        let mut want_fold_form = false;

        // 意图我先记下来：闭包里只管写，真要执行统一挪到闭包外
        let mut want_select: Option<String> = None;
        let mut want_retry = false;
        let mut want_run = false;
        let mut want_cancel = false;
        let mut want_toggle_theme = false;
        let mut want_zoom: Option<f32> = None;   // 全局字号缩放（A+/A-）
        let mut want_toggle_fullscreen = false;
        let mut want_tab: Option<String> = None;
        let mut want_deep: Option<(String, i64)> = None;  // 深度扫描 (ip, ttl)
        let mut want_refresh_opts: Vec<String> = Vec::new(); // 动态选项重拉（U5）
        let mut want_pick: Option<(String, ParamSpec)> = None; // 打开文件选择器（参数key, 规格）
        let mut want_toggle_smb = false;
        let mut want_open_daily = false;
        let mut want_open_schedule = false;
        let mut want_open_cred = false;
        let mut want_sort: Option<usize> = None;
        let mut want_export_kind: Option<ExportKind> = None;
        let mut want_history = false;
        let mut want_open_dir = false;
        let mut want_load_file: Option<String> = None; // 双击历史结果载入
        let mut want_refresh_files = false;            // 手动刷新历史结果列表
        let mut want_export_log = false;
        let mut want_expand_chart: Option<usize> = None;
        let mut want_clear_logs = false;
        let mut want_selfcheck = false;
        // 表单的局部值：[(参数key, 规格, 当前值, 是否启用)]
        let mut form_local: Vec<(String, ParamSpec, FormValue, bool)> = Vec::new();
        if let Some(t) = &tool {
            let keys: Vec<String> = t.params.iter().map(|p| p.key.clone()).collect();
            let form = self.forms.entry(t.id.clone()).or_insert_with(|| {
                t.params.iter().map(|p| (p.key.clone(), FormValue::from_spec(p))).collect()
            });
            for p in &t.params {
                let v = form.get(&p.key).cloned().unwrap_or_else(|| FormValue::from_spec(p));
                let enabled = enabled_when_local(p, &keys, form);
                form_local.push((p.key.clone(), p.clone(), v, enabled));
            }
        }
        let form_tool_id = tool.as_ref().map(|t| t.id.clone());
        // history_dir 变了 → 该工具的动态选项（日期/设备）失效，下一段自动重拉
        if let Some(t) = &tool {
            let cur_dir = form_local.iter()
                .find(|(k, _, _, _)| k == "history_dir")
                .map(|(_, _, v, _)| v.as_param()).unwrap_or_default();
            let prev = self.dyn_context.get(&t.id).cloned().unwrap_or_default();
            if prev != cur_dir {
                self.dyn_context.insert(t.id.clone(), cur_dir);
                let prefix = format!("{}/", t.id);
                self.dyn_options.retain(|k, _| !k.starts_with(&prefix));
            }
        }
        // 动态选项（U5）：选到带 options_provider 的参数我就让后台去拉，只拉一次，⟳ 能重来
        if let Some(t) = &tool {
            for p in &t.params {
                if p.dynamic_options {
                    let mk = format!("{}/{}", t.id, p.key);
                    if !self.dyn_options.contains_key(&mk) && !self.dyn_pending.contains(&mk) {
                        self.fetch_dyn_options(t.id.clone(), p.key.clone());
                    }
                }
            }
        }
        let dyn_local = self.dyn_options.clone();
        let preview_local = self.device_preview.clone();
        let files_local = self.result_files.clone();
        let has_files_param = self.tool().map(|t| !t.result_files_param.is_empty()).unwrap_or(false);

        // ===== 顶栏：品牌文字、工具按钮、状态文字 =====
        egui::TopBottomPanel::top("top").show(ctx, |ui| {
            ui.add_space(6.0);
            ui.horizontal(|ui| {
                // 品牌区纯文字加一个小方块图标，不摆圆角色块
                let (rect, _) = ui.allocate_exact_size(egui::vec2(18.0, 18.0), egui::Sense::hover());
                let a = crate::theme::accent(dark);
                ui.painter().rect(rect, egui::Rounding::same(2.0),
                    egui::Color32::from_rgba_unmultiplied(a.r(), a.g(), a.b(), 0x33),
                    egui::Stroke::new(1.0, a));
                crate::icons::draw(ui.painter(), crate::icons::Icon::Shield, rect.shrink(3.0), a);
                ui.add_space(6.0);
                ui.label(egui::RichText::new("network-toolkit").size(14.0).strong());
                ui.label(egui::RichText::new("Rust UI · Python 引擎").small().weak());
                ui.add_space(10.0);
                ui.separator();
                use crate::icons::{icon_button, Icon};
                if icon_button(ui, if dark { Icon::Sun } else { Icon::Contrast },
                              if dark { "浅色主题" } else { "深色主题" }) { want_toggle_theme = true; }
                ui.separator();
                if icon_button(ui, Icon::Clock, "定时设置") { want_open_daily = true; }
                if icon_button(ui, Icon::Layers, "定时总览") { want_open_schedule = true; }
                if icon_button(ui, Icon::Key, "凭证管理") { want_open_cred = true; }
                // 环境体检：一键看 Python 版本/缺哪个包/ping 能不能打，别再猜
                if icon_button(ui, Icon::Info, "自检") { want_selfcheck = true; }
                ui.separator();
                // 全局字号 A-/A+，对齐原 Python 的字体调节
                if ui.button("A-").on_hover_text("缩小界面字体").clicked() { want_zoom = Some(-0.1); }
                if ui.button("A+").on_hover_text("放大界面字体").clicked() { want_zoom = Some(0.1); }
                if icon_button(ui, Icon::Search, if self.fullscreen { "退出全屏" } else { "全屏" }) {
                    want_toggle_fullscreen = true;
                }
                ui.separator();
                ui.label(egui::RichText::new(format!("Python: {}", python_label)).small().weak());
                ui.separator();
                // 常驻调度状态：就绪/运行中/另一实例负责，一眼能确认到点会不会跑
                if sched_active {
                    ui.colored_label(crate::theme::WARN,
                        egui::RichText::new(&sched_label).small());
                } else {
                    ui.label(egui::RichText::new(&sched_label).small().weak());
                }

                // 状态靠右放：纯文字加一个小圆点，不套胶囊底
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    let (dot, label) = if running {
                        let name = self.running_tool.as_ref().and_then(|id| self.manifest.as_ref()
                            .and_then(|m| m.tools.iter().find(|t| &t.id == id)).map(|t| t.name.clone()))
                            .unwrap_or_default();
                        (crate::theme::WARN, format!("运行中：{}", name))
                    } else {
                        (crate::theme::OK, "空闲".to_string())
                    };
                    let galley = ui.painter().layout_no_wrap(
                        label.clone(), egui::FontId::proportional(12.0),
                        ui.visuals().weak_text_color());
                    let w = galley.size().x + 14.0;
                    let (rect, _) = ui.allocate_exact_size(egui::vec2(w, 20.0), egui::Sense::hover());
                    ui.painter().circle_filled(egui::pos2(rect.left() + 4.0, rect.center().y), 3.0, dot);
                    ui.painter().galley(
                        egui::pos2(rect.left() + 14.0, rect.center().y - galley.size().y / 2.0),
                        galley, ui.visuals().weak_text_color());
                });
            });
            ui.add_space(6.0);
        });

        // ===== 左边工具树：分类小标题、选中项的侧边强调条、开发中徽标 =====
        egui::SidePanel::left("tools").default_width(230.0).show(ctx, |ui| {
            ui.add_space(4.0);
            ui.heading("工具");
            ui.add_space(2.0);
            ui.add(egui::TextEdit::singleline(&mut self.search_text)
                .hint_text("搜索工具名 / id…").desired_width(210.0));
            ui.separator();
            egui::ScrollArea::vertical().show(ui, |ui| {
                if let Some(err) = &manifest_err {
                    ui.colored_label(crate::theme::ERR, format!("清单加载失败：{}", err));
                    if ui.button("重试").clicked() { want_retry = true; }
                } else if has_manifest {
                    let mut seen_cats: Vec<String> = Vec::new();
                    for (cat, _, _, _, _) in &tree {
                        if !seen_cats.contains(cat) {
                            seen_cats.push(cat.clone());
                            ui.add_space(8.0);
                            // 分类标题我用小字、弱化、靠左，别跟底下的工具项抢眼
                            ui.horizontal(|ui| {
                                let (r, _) = ui.allocate_exact_size(egui::vec2(3.0, 11.0), egui::Sense::hover());
                                ui.painter().rect_filled(r, egui::Rounding::same(1.0), crate::theme::accent(dark));
                                ui.label(egui::RichText::new(cat).size(11.0).strong().color(crate::theme::txt2(dark)));
                            });
                            ui.add_space(2.0);
                            render_tree_items(ui, &tree, cat, &mut want_select);
                        }
                    }
                } else {
                    ui.label("加载中…");
                }
            });
        });

        // ===== 中间这块 =====
        egui::CentralPanel::default().show(ctx, |ui| {
            let Some(t) = &tool else {
                // 没选工具时我放个图标加一句引导，不摆一行干巴巴的字
                ui.centered_and_justified(|ui| {
                    ui.vertical_centered(|ui| {
                        let size = 48.0;
                        let (rect, _) = ui.allocate_exact_size(egui::vec2(size, size), egui::Sense::hover());
                        let weak = ui.visuals().weak_text_color();
                        crate::icons::draw(ui.painter(), crate::icons::Icon::Terminal, rect, weak);
                        ui.add_space(10.0);
                        ui.label(egui::RichText::new("从左侧选择一个工具开始").size(14.0));
                        ui.add_space(2.0);
                        ui.label(egui::RichText::new("运行后结果、日志、图表将显示在这里").small().weak());
                    });
                });
                return;
            };
            // 标题区我放名字、版本角标和描述
            ui.horizontal(|ui| {
                let (rect, _) = ui.allocate_exact_size(egui::vec2(22.0, 22.0), egui::Sense::hover());
                let a = crate::theme::accent(dark);
                ui.painter().rect(rect, egui::Rounding::same(2.0),
                    egui::Color32::from_rgba_unmultiplied(a.r(), a.g(), a.b(), 0x2a),
                    egui::Stroke::new(1.0, egui::Color32::from_rgba_unmultiplied(a.r(), a.g(), a.b(), 0x66)));
                crate::icons::draw(ui.painter(), crate::icons::tool_icon(&t.id), rect.shrink(4.0), a);
                ui.label(egui::RichText::new(&t.name).size(15.0).strong());
                if !t.version.is_empty() {
                    ui.label(egui::RichText::new(format!("v{}", t.version)).small().weak());
                }
                // 看图表时一键收起参数区腾高度，原版 btn_fold 那个意思
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if ui.small_button(if form_collapsed { "展开参数" } else { "收起参数" }).clicked() {
                        want_fold_form = true;
                    }
                });
            });
            if !t.description.is_empty() {
                ui.label(egui::RichText::new(&t.description).small().weak());
            }
            ui.add_space(4.0);
            ui.separator();

            // 参数表单直接照着清单里的 schema 画
            let tid = form_tool_id.clone().unwrap_or_default();
            if !form_collapsed {
            egui::Frame::group(ui.style()).fill(ui.visuals().faint_bg_color)
                .stroke(ui.visuals().widgets.noninteractive.bg_stroke)
                .rounding(egui::Rounding::same(3.0)).inner_margin(egui::Margin::same(10.0))
                .show(ui, |ui| {
            egui::Grid::new("form").num_columns(2).spacing([10.0, 6.0]).show(ui, |ui| {
                for (key, spec, val, enabled) in form_local.iter_mut() {
                    ui.add_enabled(*enabled, egui::Label::new(&spec.label));
                    let d = dyn_local.get(&format!("{}/{}", tid, key));
                    let pv = preview_local.get(&format!("{}/{}", tid, key));
                    let intent = ui.add_enabled_ui(*enabled, |ui| {
                        render_param(ui, spec, val, d, pv)
                    }).inner;
                    if intent.refresh_dyn { want_refresh_opts.push(key.clone()); }
                    if intent.pick_file { want_pick = Some((key.clone(), spec.clone())); }
                    ui.end_row();
                }
            });

            // 参数区底下的历史结果小面板（原版摆在参数右边，窄屏才收起来；
            // 这里直接放下面，双击某条就把结果读进结果表）
            });
            if has_files_param {
                ui.add_space(6.0);
                egui::CollapsingHeader::new(format!("历史结果（结果输出目录）· {} 个", files_local.len()))
                    .default_open(true)
                    .show(ui, |ui| {
                        ui.horizontal(|ui| {
                            if ui.small_button("刷新").clicked() { want_refresh_files = true; }
                            if ui.small_button("打开目录").clicked() { want_open_dir = true; }
                            ui.label(egui::RichText::new("双击载入结果表").small().weak());
                        });
                        if files_local.is_empty() {
                            ui.label(egui::RichText::new("（目录里还没有结果文件，先在参数里填「结果输出目录」）").small().weak());
                        } else {
                            egui::ScrollArea::vertical().max_height(120.0).show(ui, |ui| {
                                for (name, path) in files_local.iter() {
                                    let resp = ui.selectable_label(false, name);
                                    if resp.double_clicked() { want_load_file = Some(path.clone()); }
                                    resp.on_hover_text(path);
                                }
                            });
                        }
                    });
            }
            } // if !form_collapsed

            ui.horizontal(|ui| {
                if crate::icons::icon_button_ex(ui, crate::icons::Icon::Play, "运行", true) { want_run = true; }
                let cancel_label = if self.cancelling { "强制停止" } else { "取消" };
                if crate::icons::icon_button(ui, crate::icons::Icon::Stop, cancel_label) { want_cancel = true; }
                ui.separator();
                if t.show_kpi {
                    let (cur, total, _) = self_progress(&self.progress);
                    ui.label(format!("进度 {}/{}", cur, total));
                }
            });

            let (cur, total, item) = self_progress(&self.progress);
            if total > 0 {
                ui.add(egui::ProgressBar::new(cur as f32 / total as f32)
                    .desired_height(14.0)
                    .text(format!("{}/{} {}", cur, total, item)));
            }
            ui.separator();

            let tabs = if t.output_tabs.is_empty() { vec!["result".to_string(), "log".to_string()] }
                       else { t.output_tabs.clone() };
            ui.horizontal(|ui| {
                let accent = crate::theme::accent(dark);
                for tab in &tabs {
                    let active = self.active_tab == *tab;
                    let label = tab_label(tab);
                    let font = egui::FontId::proportional(12.5);
                    let color = if active { ui.visuals().text_color() } else { ui.visuals().weak_text_color() };
                    let galley = ui.painter().layout_no_wrap(label, font, color);
                    let tw = galley.size().x + 16.0;
                    let th = 26.0;
                    let (rect, resp) = ui.allocate_exact_size(egui::vec2(tw, th), egui::Sense::click());
                    // 悬停不铺底，只把字提亮；选中靠底部 2px 线
                    let color = if resp.hovered() && !active { ui.visuals().text_color() } else { color };
                    ui.painter().galley(
                        egui::pos2(rect.center().x - galley.size().x / 2.0, rect.center().y - galley.size().y / 2.0 - 1.0),
                        galley, color);
                    if active {
                        // 选中的标签底下压一条 2px 强调线，方角
                        let bar = egui::Rect::from_min_size(
                            egui::pos2(rect.left(), rect.bottom() - 2.0),
                            egui::vec2(rect.width(), 2.0));
                        ui.painter().rect_filled(bar, egui::Rounding::same(0.0), accent);
                    }
                    if resp.clicked() {
                        want_tab = Some(tab.clone());
                    }
                }
            });
            ui.separator();

            let cols = if self.result_cols.is_empty() {
                (1..=self.result_rows.first().map(|r| r.len()).unwrap_or(1)).map(|i| format!("列{}", i)).collect::<Vec<_>>()
            } else { self.result_cols.clone() };
            // 筛选和排序（U6）我只在内存里动展示，原始数据不碰，导出也用原始行
            let filter_lc = self.filter_text.trim().to_lowercase();
            let view_rows = self.visible_indices();
            let logs = &self.logs;
            let ctrl = &self.control;
            let charts = &self.charts;
            let hs = &self.hostscan;
            let smb = self.smb_enabled;
            let active = self.active_tab.clone();
            let sort_col = self.sort_col;
            let sort_asc = self.sort_asc;
            let filter = &mut self.filter_text;
            let status_filter = &mut self.status_filter;
            let exp_path = &mut self.export_path;
            let exp_msg = &self.export_msg;
            let ui_scale = self.ui_scale;
        let chart_expanded = self.chart_expanded;
            let total_rows = self.result_rows.len();
            let cur_tool = self.selected.clone().unwrap_or_default();
            egui::ScrollArea::vertical().show(ui, |ui| {
                match active.as_str() {
                    "result" => render_result_panel(ui, &cols, &self.result_rows, &view_rows, sort_col, sort_asc,
                        filter, status_filter, exp_path, exp_msg, &mut want_sort,
                        &mut want_export_kind, &mut want_history, &mut want_open_dir,
                        ui_scale, total_rows, running_here, &cur_tool),
                    "log" => render_logs(ui, logs, &mut want_export_log, &mut want_clear_logs),
                    "summary" => render_summary(ui, ctrl),
                    "chart" => render_charts(ui, charts, chart_expanded, &mut want_expand_chart),
                    "hostscan" => render_hostscan(ui, hs, smb, &mut want_deep, &mut want_toggle_smb),
                    _ => { ui.label("未知标签页"); }
                }
            });
        });

        // 定时和凭证窗口：画界面时我只改状态和记意图，真动手放外层做
        let mut want_save_daily = false;
        let mut sched_op: Option<(String, String, String, bool)> = None; // (op,key,at,enabled)
        let mut want_save_cred = false;
        let mut want_del_cred: Option<String> = None;
        render_daily_window(ctx, &mut self.daily_dlg, &mut want_save_daily);
        render_schedule_window(ctx, &mut self.schedule_dlg, &mut sched_op,
                               &sched_label, &self.sched_logs);
        render_credential_window(ctx, &mut self.cred_dlg, &mut want_save_cred, &mut want_del_cred);
        let mut want_load_history: Option<String> = None;
        render_history_window(ctx, &mut self.history_dlg, &mut want_load_history);

        // 开发中工具的提示。别的弹窗（参数有误/任务失败）开着的时候我先让位，
        // 两个窗口叠在一起谁也看不清
        if let Some(name) = self.wip_notice.clone() {
            if !self.notice.open {
            egui::Window::new("功能开发中").collapsible(false).resizable(false).show(ctx, |ui| {
                ui.label(format!("「{}」功能还在开发中，敬请期待。", name));
                if ui.button("知道了").clicked() { self.wip_notice = None; }
            });
            }
        }

        // 通用通知弹窗：error/done/校验失败都走这儿（替代 Python 的 Messagebox）
        if self.notice.open {
            let title = self.notice.title.clone();
            let body = self.notice.body.clone();
            let kind = self.notice.kind;
            let mut close = false;
            egui::Window::new(&title).collapsible(false).resizable(true)
                .default_size(egui::vec2(440.0, 180.0))
                .show(ctx, |ui| {
                    let color = match kind {
                        NoticeKind::Error => crate::theme::ERR,
                        NoticeKind::Warn => crate::theme::WARN,
                        NoticeKind::Info => crate::theme::INFO,
                    };
                    let icon = match kind {
                        NoticeKind::Error => "✕", NoticeKind::Warn => "!", _ => "i",
                    };
                    ui.horizontal(|ui| {
                        ui.label(egui::RichText::new(icon).size(20.0).strong().color(color));
                        ui.label(egui::RichText::new(&title).size(14.0).strong());
                    });
                    ui.separator();
                    egui::ScrollArea::vertical().max_height(160.0).show(ui, |ui| {
                        ui.label(&body);
                    });
                    ui.add_space(6.0);
                    if ui.button("知道了").clicked() { close = true; }
                });
            if close { self.notice.open = false; }
        }

        // 文件/目录选择器
        let mut picker_confirm = false;
        render_file_picker(ctx, &mut self.picker, &mut picker_confirm);
        if picker_confirm { self.confirm_picker(); }

        // 环境体检窗口
        let mut want_selfcheck_rerun = false;
        render_selfcheck_window(ctx, &mut self.selfcheck, &mut want_selfcheck_rerun);
        if want_selfcheck_rerun { self.start_selfcheck(); }

        // ===== 到这儿把记下的意图统一执行掉 =====
        if want_toggle_theme { self.dark = !self.dark; }
        if let Some(dz) = want_zoom {
            self.ui_scale = (self.ui_scale + dz).max(0.7).min(2.0);
            ctx.set_zoom_factor(self.ui_scale);
        }
        if want_toggle_fullscreen {
            self.fullscreen = !self.fullscreen;
            ctx.send_viewport_cmd(egui::ViewportCommand::Fullscreen(self.fullscreen));
        }
        if want_retry {
            self.load_manifest();
            self.sched_duplicate = false;
            self.sched_restarts = 0;
            self.sched_restart_at = None;
            self.start_scheduler_daemon();
        }
        if want_open_daily { self.daily_dlg.open = true; self.load_daily_config(); }
        if want_open_schedule { self.schedule_dlg.open = true; self.load_schedule(); }
        if want_open_cred { self.cred_dlg.open = true; self.load_credentials(); }
        if want_save_daily { self.save_daily_config(); }
        if let Some((op, key, at, enabled)) = sched_op { self.schedule_op(&op, key, at, enabled); }
        if want_save_cred { self.save_credential(); }
        if let Some(name) = want_del_cred { self.delete_credential(name); }
        if let Some(ci) = want_sort {
            if self.sort_col == Some(ci) { self.sort_asc = !self.sort_asc; }
            else { self.sort_col = Some(ci); self.sort_asc = true; }
        }
        if let Some(kind) = want_export_kind {
            self.export_kind = kind;
            // 用户没填路径时我给个默认文件名，后缀跟导出类型走
            if self.export_path.trim().is_empty() {
                let ext = if kind == ExportKind::Excel { "xlsx" } else { "csv" };
                self.export_path = format!("{}/{}.{}", self.app_dir, self.selected.clone().unwrap_or_else(|| "result".into()), ext);
            }
            self.export_current_result();
        }
        if want_open_dir { self.open_result_dir(); }
        if want_history { self.history_dlg.open = true; self.load_history(); }
        if let Some(dir) = want_load_history { self.load_history_result(dir); }
        if let Some(id) = want_select { self.select_tool(&id); }
        if let Some(tab) = want_tab { self.active_tab = tab; }
        if want_toggle_smb { self.smb_enabled = !self.smb_enabled; }
        if let Some((ip, ttl)) = want_deep { self.start_deep_scan(ip, ttl); }
        for key in want_refresh_opts {
            if let Some(id) = form_tool_id.clone() { self.fetch_dyn_options(id, key); }
        }
        // 先把这一帧改动的表单值写回 self.forms，再处理选择文件/运行。
        // 以前写回放在最后，点"运行"时校验用的是上一帧的旧值——这里我挪到前面修掉。
        if let Some(id) = &form_tool_id {
            let form = self.forms.entry(id.clone()).or_default();
            for (key, _, val, _) in form_local {
                form.insert(key, val);
            }
        }
        if let Some(path) = want_load_file { self.load_tool_result_file(path); }
        if want_fold_form { self.form_collapsed = !self.form_collapsed; }
        if let Some(i) = want_expand_chart {
            self.chart_expanded = if self.chart_expanded == Some(i) { None } else { Some(i) };
        }
        if want_clear_logs { self.logs.clear(); }
        if want_export_log {
            // 原版弹保存框；我没引系统对话框，直接落到这个工具的输出目录，
            // 文件名带时间戳，导完把路径写进日志里，用户顺着点就行。
            let tool_id = self.selected.clone().unwrap_or_default();
            let dir = std::path::PathBuf::from(&self.app_dir).join("output").join(&tool_id);
            let _ = std::fs::create_dir_all(&dir);
            let ts = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
            let path = dir.join(format!("run_{}.log", ts));
            let content = self.logs.iter()
                .map(|(l, m)| format!("[{}] {}", l, m))
                .collect::<Vec<_>>().join("\r\n");
            match std::fs::write(&path, content) {
                Ok(_) => self.push_log("INFO", format!("日志已导出：{}", path.display())),
                Err(e) => self.push_log("ERROR", format!("导出日志失败：{}", e)),
            }
        }
        if want_refresh_files {
            let id = self.selected.clone().unwrap_or_default();
            self.load_result_files(id, String::new());
        }
        if let Some((key, spec)) = want_pick { self.open_picker(key, &spec); }
        if want_selfcheck { self.start_selfcheck(); }
        if want_run { self.start_run(); }
        if want_cancel { self.cancel_run(); }
    }
}

fn tab_label(tab: &str) -> String {
    match tab {
        "result" => "结果".into(),
        "log" => "日志".into(),
        "summary" => "汇总".into(),
        "chart" => "图表".into(),
        "hostscan" => "扫描".into(),
        other => other.to_string(),
    }
}

/// enabled_when 我在本地判：从表单局部值里取条件字段，这样不用去借 self。
fn enabled_when_local(p: &ParamSpec, _keys: &[String], form: &HashMap<String, FormValue>) -> bool {
    // 具体规则我放到 model::ParamSpec::enabled_by 里了（跨平台可单测）。
    // 这里只把界面值 {key->FormValue} 摊平成 {key->字符串} 交过去。
    if p.enabled_when.is_none() { return true; }
    let vals: HashMap<String, String> = form.iter()
        .map(|(k, v)| (k.clone(), v.as_param())).collect();
    p.enabled_by(&vals)
}

/// 我把工具树某个分类下的条目画出来；点一下我只记 id，真选中放外层做。
/// 选中的铺浅灰底、左边一条 2px 强调竖线（不整条上色）；开发中的右边弱化小字。
fn render_tree_items(
    ui: &mut egui::Ui,
    tree: &[(String, String, String, bool, bool)],
    cat: &str,
    want_select: &mut Option<String>,
) {
    let dark = ui.visuals().dark_mode;
    for (c, id, name, wip, selected) in tree {
        if c != cat { continue; }
        let h = 24.0;
        let width = ui.available_width();
        let (rect, resp) = ui.allocate_exact_size(egui::vec2(width, h), egui::Sense::click());
        if *selected {
            // 选中的：浅灰底（比悬停深一档）+ 左侧 2px 强调条，方角
            let a = crate::theme::accent(dark);
            let sel_bg = egui::Color32::from_rgba_unmultiplied(a.r(), a.g(), a.b(), if dark { 0x2e } else { 0x24 });
            ui.painter().rect_filled(rect, egui::Rounding::same(0.0), sel_bg);
            let bar = egui::Rect::from_min_size(rect.min, egui::vec2(2.0, rect.height()));
            ui.painter().rect_filled(bar, egui::Rounding::same(0.0), crate::theme::accent(dark));
        } else if resp.hovered() {
            ui.painter().rect_filled(rect, egui::Rounding::same(0.0), ui.visuals().faint_bg_color);
        }
        // 工具图标：选中强调色，其余次要色，开发中更淡
        let icon_color = if *selected {
            crate::theme::accent(dark)
        } else if *wip {
            ui.visuals().weak_text_color()
        } else {
            crate::theme::txt2(dark)
        };
        let ir = egui::Rect::from_center_size(
            egui::pos2(rect.left() + 16.0, rect.center().y), egui::vec2(15.0, 15.0));
        crate::icons::draw(ui.painter(), crate::icons::tool_icon(id), ir, icon_color);
        // 名字（开发中我就画淡点）
        let text_color = if *wip {
            ui.visuals().weak_text_color()
        } else {
            ui.visuals().text_color()
        };
        ui.painter().text(
            egui::pos2(rect.left() + 30.0, rect.center().y),
            egui::Align2::LEFT_CENTER,
            name,
            egui::FontId::proportional(12.5),
            text_color,
        );
        if *wip {
            // 「开发中」只留弱化小字，不套胶囊底
            let font = egui::FontId::proportional(11.0);
            let galley = ui.painter().layout_no_wrap("开发中".to_owned(), font, egui::Color32::PLACEHOLDER);
            ui.painter().galley(
                egui::pos2(rect.right() - galley.size().x - 8.0, rect.center().y - galley.size().y / 2.0),
                galley, ui.visuals().weak_text_color());
        }
        if resp.clicked() {
            *want_select = Some(id.clone());
        }
    }
}

fn self_progress(p: &(i64, i64, String)) -> (i64, i64, String) {
    (p.0, p.1, p.2.clone())
}

/// 画一个参数的控件，我写成纯函数，不碰 self。返回 true 就是让我去刷新动态选项。
/// 动态选项（U5）的下拉我显示 label、提交 value，跟 form_builder 的 _choice_map 一个意思。
/// 一个参数控件这一帧产生的意图：要么要重拉动态选项，要么要打开文件选择器。
#[derive(Default)]
struct ParamIntent {
    refresh_dyn: bool,
    pick_file: bool,
}

fn render_param(
    ui: &mut egui::Ui,
    p: &ParamSpec,
    val: &mut FormValue,
    dyn_opts: Option<&Vec<(String, String)>>,
    device_count: Option<&(i64, Vec<String>)>,
) -> ParamIntent {
    let mut intent = ParamIntent::default();
    let opts = p.options_str();
    match p.kind.as_str() {
        "bool" => { if let FormValue::Bool(b) = val { ui.checkbox(b, ""); } }
        "int" => {
            if let FormValue::Int(s) = val {
                let mut n: i64 = s.parse().unwrap_or(0);
                let min = p.min.unwrap_or(i64::MIN as f64) as i64;
                let max = p.max.unwrap_or(i64::MAX as f64) as i64;
                if ui.add(egui::DragValue::new(&mut n).clamp_range(min..=max)).changed() {
                    *s = n.to_string();
                }
            }
        }
        "choice" | "combo" => {
            if let FormValue::Choice(s) = val {
                if !opts.is_empty() {
                    // 静态选项里显示的字就是值本身
                    egui::ComboBox::from_id_source(&p.key).selected_text(s.as_str()).show_ui(ui, |ui| {
                        for o in &opts { if ui.selectable_label(s == o, o).clicked() { *s = o.clone(); } }
                    });
                } else if let Some(dopts) = dyn_opts.filter(|o| !o.is_empty()) {
                    // 动态选项我显示 label，实际存的是 value
                    let cur_label = dopts.iter().find(|(_, v)| v == s)
                        .map(|(l, _)| l.clone()).unwrap_or_else(|| s.clone());
                    egui::ComboBox::from_id_source(&p.key).selected_text(cur_label).show_ui(ui, |ui| {
                        for (l, v) in dopts { if ui.selectable_label(v == s, l).clicked() { *s = v.clone(); } }
                    });
                } else {
                    egui::ComboBox::from_id_source(&p.key)
                        .selected_text(if p.dynamic_options { "（选项加载中…）" } else { s.as_str() })
                        .show_ui(ui, |ui| { ui.label("（选项加载中…）"); });
                }
                if p.dynamic_options {
                    // 历史缓存预热好了就重拉一次（对应原来的 refresh_dynamic_options）
                    if ui.small_button("⟳").on_hover_text("重新拉取选项（历史数据预热完成后点击）").clicked() {
                        intent.refresh_dyn = true;
                    }
                }
            }
        }
        "file" | "dir" | "device_list" => {
            if let FormValue::Text(s) = val {
                ui.horizontal(|ui| {
                    // 宽度得留出"选择…"的位置：Grid 单元格里 available_width 是整列剩余，
                    // 直接减 62 在窄窗口下会把按钮和回显全挤出可视区（真机截过才发现）
                    let w = (ui.available_width() - 90.0).clamp(120.0, 430.0);
                    ui.add(egui::TextEdit::singleline(s).desired_width(w));
                    if ui.button("选择…").on_hover_text("打开文件选择窗口").clicked() {
                        intent.pick_file = true;
                    }
                });
                // 设备清单选完立即回显"已加载 N 台"（对齐 form_builder）
                if p.kind == "device_list" {
                    if let Some((count, errs)) = device_count {
                        // 文字短一点：长句子在窄窗口会被右边缘切掉，异常详情放进悬浮提示
                        let txt = if errs.is_empty() {
                            format!("已加载 {} 台", count)
                        } else {
                            format!("已加载 {} 台 · {} 条提示", count, errs.len())
                        };
                        let tip = errs.join("\n");
                        let rt = egui::RichText::new(&txt).small().color(
                            if errs.is_empty() { crate::theme::OK } else { crate::theme::WARN });
                        ui.label(rt).on_hover_text(if tip.is_empty() { txt } else { tip });
                    }
                }
            }
        }
        _ => {
            if let FormValue::Text(s) = val {
                if p.multiline { ui.text_edit_multiline(s); }
                else { ui.text_edit_singleline(s); }
                if !p.placeholder.is_empty() && s.is_empty() {
                    ui.label(egui::RichText::new(&p.placeholder).small().weak());
                }
            }
        }
    }
    if !p.help.is_empty() { ui.label(egui::RichText::new(&p.help).small().weak()); }
    intent
}

fn render_logs(
    ui: &mut egui::Ui,
    logs: &[(String, String)],
    want_export: &mut bool,
    want_clear: &mut bool,
) {
    // 原版日志页有条工具栏：行数、清空、导出日志。之前我只画了正文，
    // 跑完想把日志发给别人都没法存，这回补上。
    ui.horizontal(|ui| {
        ui.label(egui::RichText::new(format!("运行日志 · {} 行", logs.len())).small().weak());
        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
            if ui.small_button("导出日志").clicked() { *want_export = true; }
            if ui.small_button("清空").clicked() { *want_clear = true; }
        });
    });
    ui.separator();
    if logs.is_empty() {
        ui.label(egui::RichText::new("暂无日志").weak());
        return;
    }
    // 日志最多攒 5000 行，全画出来每帧都卡：虚拟滚动只画可见行，
    // 超长行截断、悬浮看全文，导出日志仍是完整内容。
    egui::ScrollArea::vertical().auto_shrink([false, false])
        .max_height(ui.available_height().max(240.0))
        .show_rows(ui, 20.0, logs.len(), |ui, range| {
            for i in range {
                let (level, msg) = &logs[i];
                let color = match level.as_str() {
                    "ERROR" => crate::theme::ERR,
                    "WARN" => crate::theme::WARN,
                    _ => crate::theme::INFO,
                };
                ui.horizontal(|ui| {
                    ui.colored_label(color, format!("[{}]", level));
                    let resp = ui.add(egui::Label::new(msg.as_str()).truncate(true));
                    if msg.chars().count() > 120 {
                        resp.on_hover_text(msg.as_str());
                    }
                });
            }
        });
}

/// 终态中文文案（汇总页）：原始枚举保留在括号里便于对账 summary.json。
fn state_label(state: &str) -> String {
    match state {
        "SUCCEEDED" => "成功（SUCCEEDED）".into(),
        "PARTIAL" => "部分完成（PARTIAL）".into(),
        "FAILED" => "失败（FAILED）".into(),
        "CANCELLED" => "已取消（CANCELLED）".into(),
        "CANCELLING" => "取消中（CANCELLING）".into(),
        other => other.to_string(),
    }
}

fn render_summary(ui: &mut egui::Ui, ctrl: &Option<ControlInfo>) {
    if let Some(c) = ctrl {
        ui.label(format!("任务 ID：{}", c.task_id));
        ui.label(format!("状态：{}", state_label(&c.state)));
        ui.label(format!("退出码：{}", c.exit_code));
        ui.label(format!("输出目录：{}", c.output_dir));
        ui.separator();
        // stats 是结果行口径，tool_summary 才是真实工作量，分开标注
        if let Some(obj) = c.tool_summary.as_object() {
            if !obj.is_empty() {
                ui.label("工具统计（真实工作量）：");
                for (k, v) in obj {
                    ui.label(format!("  {}：{}", k, v));
                }
                ui.separator();
            }
        }
        ui.label(format!("结果行 总数 {} / 成功 {} / 部分 {} / 失败 {} / 跳过 {}",
            c.stats.total, c.stats.success, c.stats.partial, c.stats.fail, c.stats.skipped));
        if !c.warnings.is_empty() {
            ui.separator();
            ui.label("部分完成：");
            for w in &c.warnings {
                ui.label(format!("  {}", w));
            }
        }
        if !c.chart_files.is_empty() {
            ui.label(format!("图表文件：{}", c.chart_files.join("、")));
        }
    } else { ui.label("暂无汇总"); }
}

/// 图表页：我按 chartdata 画成一张张网格卡片。
/// line 走 egui_plot，悬浮取值和框选放大都是它自带的；bar 我用带颜色的条画，这样跨版本稳。
fn render_charts(ui: &mut egui::Ui, charts: &[ChartData], expanded: Option<usize>, want_expand: &mut Option<usize>) {
    if charts.is_empty() {
        ui.centered_and_justified(|ui| {
            ui.label("暂无图表数据（运行 crc_trend / ping_check 后显示）");
        });
        return;
    }
    // 图多的时候我一行放一张，窄屏也看得清
    for (i, c) in charts.iter().enumerate() {
        let is_expanded = expanded == Some(i);
        ui.push_id(format!("chart_{}_{}", c.key, i), |ui| {
            egui::Frame::none()
                .fill(ui.visuals().extreme_bg_color)
                .stroke(egui::Stroke::new(1.0, ui.visuals().widgets.noninteractive.bg_stroke.color))
                .rounding(egui::Rounding::same(2.0))
                .inner_margin(egui::Margin::same(8.0))
                .show(ui, |ui| {
                    ui.horizontal(|ui| {
                        // 仪表盘风：标题左对齐大号加粗
                        ui.label(egui::RichText::new(&c.title).size(14.0).strong());
                        if !c.key.is_empty() {
                            ui.label(egui::RichText::new(&c.key).small().weak());
                        }
                        // 原版卡片右上角那个 ⤢ 放大。egui 0.26 里在 horizontal 内做
                        // right_to_left 实测画不出来（试了 with_layout 和 add_space 两种
                        // 都被挤到可视区外），索性跟着标题走，位置不如原版但一定能看见。
                        // 顺带一提：⤢/⤡ 这俩符号 Noto CJK 里没字形，得用汉字。
                        ui.add_space(8.0);
                        let label = if is_expanded { "还原" } else { "放大" };
                        if ui.small_button(label)
                            .on_hover_text(if is_expanded { "还原高度" } else { "放大这张图" })
                            .clicked() {
                            *want_expand = Some(i);
                        }
                    });
                    if !c.subtitle.is_empty() {
                        ui.label(egui::RichText::new(&c.subtitle).small().weak());
                    }
                    ui.separator();
                    let h = if is_expanded { 420.0 } else { 220.0 };
                    match c.kind.as_str() {
                        "line" => render_line_chart(ui, c, h),
                        "bar" => render_bar_chart(ui, c),
                        "notice" => {
                            // 提示卡（历史不够或没数据）我把字居中摆着，不上坐标轴
                            ui.vertical_centered(|ui| {
                                for (i, line) in c.lines.iter().enumerate() {
                                    if i == 0 {
                                        ui.label(egui::RichText::new(line).strong().color(crate::theme::WARN));
                                    } else {
                                        ui.label(egui::RichText::new(line).small().weak());
                                    }
                                }
                            });
                        }
                        _ => { ui.label("未知图表类型"); }
                    }
                });
            ui.add_space(8.0);
        });
    }
}



/// 折线图（ping 的延迟走势、crc 的多接口对比）我用 egui_plot 画，悬浮取值和框选放大它原生就支持。
fn render_line_chart(ui: &mut egui::Ui, c: &ChartData, height: f32) {
    if c.series.is_empty() {
        ui.label("（无数据点）");
        return;
    }
    let y_label = if c.y_label.is_empty() { "值".to_string() } else { c.y_label.clone() };
    let x_label = if c.x_label.is_empty() { "序号".to_string() } else { c.x_label.clone() };
    // 10 色循环（与 Python chart_style 同口径的降饱和分类色）
    let color_list = crate::theme::CHART_SERIES;
    // 全正数据把 y 轴下限钉到 0：自动定界会给出负刻度，
    // 用户会以为数据里有负数；真有负差值（计数器重置）才显示负区
    let all_nonneg = c.series.iter()
        .flat_map(|s| s.points.iter())
        .filter(|p| p.len() >= 2)
        .all(|p| p[1] >= 0.0)
        && c.secondary.iter().all(|v| *v >= 0.0);
    let (mut min_x, mut max_x, mut max_y) = (f64::MAX, 0.0_f64, 0.0_f64);
    for s in &c.series { for p in &s.points { if p.len() >= 2 { min_x = min_x.min(p[0]); max_x = max_x.max(p[0]); max_y = max_y.max(p[1]); } } }
    for (i, v) in c.secondary.iter().enumerate() { min_x = min_x.min(i as f64); max_x = max_x.max(i as f64); max_y = max_y.max(*v); }
    if !min_x.is_finite() { min_x = 0.0; }
    let mut plot = egui_plot::Plot::new(format!("plot_{}", c.key))
        .height(height)
        .legend(egui_plot::Legend::default())
        .x_axis_label(x_label)
        .y_axis_label(y_label)
        .allow_zoom(true)
        .allow_scroll(true);
    if all_nonneg {
        // y 下限钉 0；x 从第一个数据点起（Ping 序号从 1 开始贴左轴，
        // 以前 include_x(0) 硬塞个 0 刻度，数据离纵轴老远看着别扭）。
        plot = plot.include_y(0.0).include_y(max_y * 1.15).include_x(min_x).include_x(max_x + (max_x - min_x).max(1.0) * 0.02)
            .set_margin_fraction(egui::vec2(0.0, 0.0));
    }
    plot
        .show(ui, |plot_ui| {
            if all_nonneg {
                // 每帧钳制可视范围：拖动/滚轮缩放后也不许露出 y<0 或 x<首点，
                // 以前只在定界时钉 0，鼠标一拖负数区就出来了。
                let b = plot_ui.plot_bounds();
                let (mut lo, mut hi) = (b.min(), b.max());
                let mut changed = false;
                if lo[1] < 0.0 { hi[1] -= lo[1]; lo[1] = 0.0; changed = true; }
                if lo[0] < min_x { hi[0] += min_x - lo[0]; lo[0] = min_x; changed = true; }
                if changed { plot_ui.set_plot_bounds(egui_plot::PlotBounds::from_min_max(lo, hi)); }
            }
            for (idx, s) in c.series.iter().enumerate() {
                let pts: Vec<[f64; 2]> = s.points.iter()
                    .filter(|p| p.len() >= 2)
                    .map(|p| [p[0], p[1]])
                    .collect();
                if pts.is_empty() { continue; }
                plot_ui.line(
                    egui_plot::Line::new(egui_plot::PlotPoints::new(pts))
                        .name(&s.label)
                        .color(color_list[idx % color_list.len()])
                        .width(2.0),
                );
            }
            // crc_trend 走势图里，每日 diff 之外我再补一条累计线
            if !c.secondary.is_empty() {
                let pts: Vec<[f64; 2]> = c.secondary.iter().enumerate()
                    .map(|(i, v)| [i as f64, *v]).collect();
                plot_ui.line(
                    egui_plot::Line::new(egui_plot::PlotPoints::new(pts))
                        .name(if c.secondary_label.is_empty() { "累计" } else { &c.secondary_label })
                        .color(crate::theme::CHART_CUM)
                        .width(2.0),
                );
            }
        });
    if !c.no_reply.is_empty() {
        ui.colored_label(crate::theme::ERR,
            format!("无回包目标：{}", c.no_reply.join("、")));
    }
}

/// 条形图（crc_trend 排行、ping 丢包率）我用带色条画，悬浮能看 note。
fn render_bar_chart(ui: &mut egui::Ui, c: &ChartData) {
    if c.labels.is_empty() {
        ui.label("（无数据）");
        return;
    }
    let max_abs = c.values.iter().map(|v| v.abs()).fold(0.0_f64, f64::max).max(1.0);
    let min_pos = c.values.iter().map(|v| v.abs())
        .filter(|v| *v > 0.0).fold(f64::MAX, f64::min);
    // CRC 差值跨 3~4 个数量级：线性条长下除第一名外全是看不见的细线，
    // 跟 Python 版一样走对数缩放（log_axis 标记或跨度 >100 倍时自动）
    let use_log = c.log_axis || (min_pos.is_finite() && max_abs / min_pos > 100.0);
    let vl = if c.value_label.is_empty() { "值".to_string() } else { c.value_label.clone() };
    ui.label(egui::RichText::new(format!(
        "单位：{}{}", vl, if use_log { "（对数坐标）" } else { "" }
    )).small().weak());
    let avail = ui.available_width();
    let label_w = (avail * 0.26).clamp(110.0, 210.0);
    // 数值单独占一列定宽右对齐，备注再占一列：以前数值画在条尾，
    // 长条的数值直接压到右侧设备名上重叠，短条数值又飘在中间不对齐。
    let value_w = 72.0_f32;
    let note_w = (avail * 0.24).clamp(0.0, 240.0);
    let bar_w = (avail - label_w - value_w - note_w - 32.0).clamp(90.0, 560.0);
    // 对数刻度位置：每个数量级一条网格线 + 刻度标签（1千/1万/10万…），
    // 与 Python 版排行图同一口径；全正数据不出现负刻度
    let decade_ticks: Vec<(f32, String)> = if use_log {
        let mut v = Vec::new();
        let mut k = 3;
        while (10f64).powi(k) <= max_abs {
            let tick = (10f64).powi(k);
            let frac = ((1.0 + tick).log10() / (1.0 + max_abs).log10()) as f32;
            v.push((frac, fmt_axis_cn(tick)));
            k += 1;
        }
        v
    } else {
        Vec::new()
    };
    let is_loss = vl.contains("丢包率");
    // 走势柱（纵向图 horizontal=false）和丢包柱太粗看着突兀（用户反馈），
    // 与 Python 版同口径调窄；横向排行柱高保持不变
    let bar_h = if is_loss || !c.horizontal { 11.0 } else { 15.0 };
    for (i, label) in c.labels.iter().enumerate() {
        let raw_val = c.values.get(i).copied().unwrap_or(0.0);
        // 丢包率钳 0~100 且负值不是「计数器重置」，那是 CRC 差值才有的语义
        let val = if is_loss { raw_val.clamp(0.0, 100.0) } else { raw_val };
        let note = c.notes.get(i).cloned().unwrap_or_default();
        let frac = if use_log {
            ((1.0 + val.abs()).log10() / (1.0 + max_abs).log10()).min(1.0) as f32
        } else {
            (val.abs() / max_abs).min(1.0) as f32
        };
        // 仪表盘风：排行前三名红/橙/黄突出，其余蓝；负差值橙
        // （计数器重置，靠「（重置）」文字与第 2 名区分）、零灰；
        // 丢包率按严重度着色（轻微橙、严重红），不套 Top3
        let color = if is_loss {
            if val == 0.0 {
                crate::theme::CHART_ZERO
            } else if val < 20.0 {
                crate::theme::CHART_RESET
            } else {
                crate::theme::CHART_ALERT
            }
        } else if val < 0.0 {
            crate::theme::CHART_RESET
        } else if val == 0.0 {
            crate::theme::CHART_ZERO
        } else if c.horizontal && i < 3 {
            crate::theme::CHART_TOP[i]
        } else {
            crate::theme::CHART_PRIMARY
        };
        ui.horizontal(|ui| {
            // 标签定宽截断 + 悬浮看全名：长接口名以前把条和备注挤出卡片
            let shown = truncate_chars(label, 24);
            ui.allocate_ui_with_layout(
                egui::vec2(label_w, 17.0),
                egui::Layout::left_to_right(egui::Align::Center),
                |ui| {
                    ui.label(egui::RichText::new(shown).small().monospace())
                        .on_hover_text(label);
                },
            );
            // 自定义画条：底槽 + 数量级网格线 + 填充 + 完整数值标注，
            // ProgressBar 的文字会被条宽截断且没法画网格
            let (rect, resp) = ui.allocate_exact_size(
                egui::vec2(bar_w, bar_h), egui::Sense::hover());
            let painter = ui.painter();
            painter.rect_filled(rect, egui::Rounding::same(0.0),
                ui.visuals().widgets.inactive.bg_fill);
            for (tfrac, _) in &decade_ticks {
                let x = rect.left() + rect.width() * tfrac;
                painter.line_segment(
                    [egui::pos2(x, rect.top()), egui::pos2(x, rect.bottom())],
                    egui::Stroke::new(1.0, ui.visuals().weak_text_color()));
            }
            let fill = egui::Rect::from_min_size(rect.min,
                egui::vec2(rect.width() * frac, rect.height()));
            painter.rect_filled(fill, egui::Rounding::same(0.0), color);
            let val_text = if val < 0.0 && !is_loss {
                format!("{}（重置）", fmt_num_cn(val))
            } else {
                fmt_num_cn(val)
            };
            resp.on_hover_text(format!("{}：{}", label, fmt_num(val)));
            // 数值列定宽右对齐，所有行数值右边缘齐平
            ui.allocate_ui_with_layout(
                egui::vec2(value_w, 17.0),
                egui::Layout::right_to_left(egui::Align::Center),
                |ui| {
                    ui.label(egui::RichText::new(val_text).size(
                        if is_loss || (c.horizontal && i < 3 && val > 0.0) { 12.0 } else { 11.0 }));
                },
            );
            if note_w > 40.0 {
                // 备注列定宽截断+悬浮全名，不再被数值压住
                ui.allocate_ui_with_layout(
                    egui::vec2(note_w, 17.0),
                    egui::Layout::left_to_right(egui::Align::Center),
                    |ui| {
                        if !note.is_empty() {
                            ui.label(egui::RichText::new(truncate_chars(&note, 24)).small().weak())
                                .on_hover_text(&note);
                        }
                    },
                );
            }
        });
    }
    // 刻度行：与条区同宽对齐，标出每个数量级的位置
    if !decade_ticks.is_empty() {
        ui.horizontal(|ui| {
            ui.add_space(label_w + ui.spacing().item_spacing.x);
            let (rect, _) = ui.allocate_exact_size(
                egui::vec2(bar_w, 14.0), egui::Sense::hover());
            let painter = ui.painter();
            for (tfrac, text) in &decade_ticks {
                let x = rect.left() + rect.width() * tfrac;
                painter.text(
                    egui::pos2(x, rect.center().y),
                    egui::Align2::CENTER_CENTER, text,
                    egui::FontId::proportional(10.0),
                    ui.visuals().weak_text_color());
            }
        });
    }
    // 纵向图带累计第二条序列时，我也拿 egui_plot 补一条对比线
    if !c.secondary.is_empty() {
        ui.separator();
        ui.label(egui::RichText::new(format!(
            "{}走势", if c.secondary_label.is_empty() { "累计" } else { &c.secondary_label }
        )).small().weak());
        let pts: Vec<[f64; 2]> = c.secondary.iter().enumerate()
            .map(|(i, v)| [i as f64, *v]).collect();
        // 累计是非负量：下限钉 0 + 边距清零，自动定界不许拖出负刻度
        egui_plot::Plot::new(format!("plot_bar2_{}", c.key))
            .height(160.0)
            .legend(egui_plot::Legend::default())
            .x_axis_label("日期序号")
            .y_axis_label(if c.secondary_label.is_empty() { "累计" } else { &c.secondary_label })
            .include_y(0.0)
            .include_x(0.0)
            .set_margin_fraction(egui::vec2(0.0, 0.0))
            .show(ui, |plot_ui| {
                // 同折线图：拖动/缩放后钳制，不露负数区
                let b = plot_ui.plot_bounds();
                let (mut lo, mut hi) = (b.min(), b.max());
                let mut changed = false;
                if lo[1] < 0.0 { hi[1] -= lo[1]; lo[1] = 0.0; changed = true; }
                if lo[0] < 0.0 { hi[0] -= lo[0]; lo[0] = 0.0; changed = true; }
                if changed { plot_ui.set_plot_bounds(egui_plot::PlotBounds::from_min_max(lo, hi)); }
                plot_ui.line(
                    egui_plot::Line::new(egui_plot::PlotPoints::new(pts))
                        .name(if c.secondary_label.is_empty() { "累计" } else { &c.secondary_label })
                        .color(crate::theme::CHART_CUM)
                        .width(2.0),
                );
            });
    }
}

/// 按字符数截断（中文按一个字符算），超长加省略号。
fn truncate_chars(s: &str, max: usize) -> String {
    if s.chars().count() <= max {
        s.to_string()
    } else {
        let head: String = s.chars().take(max.saturating_sub(1)).collect();
        format!("{}…", head)
    }
}

/// 万/亿简写：6576999 显示成 658万，条里塞得下也读得快。
fn fmt_num_cn(v: f64) -> String {
    let a = v.abs();
    if a >= 100_000_000.0 {
        format!("{:.1}亿", v / 100_000_000.0)
    } else if a >= 1_000_000.0 {
        format!("{:.0}万", v / 10_000.0)
    } else if a >= 10_000.0 {
        format!("{:.1}万", v / 10_000.0)
    } else {
        fmt_num(v)
    }
}

/// 坐标轴刻度简写：整数量级写 1千/1万/10万/100万，与 Python 版一致。
fn fmt_axis_cn(v: f64) -> String {
    if v == 0.0 {
        return "0".to_string();
    }
    let sign = if v < 0.0 { "-" } else { "" };
    let a = v.abs();
    for (unit, name) in [(100_000_000.0, "亿"), (10_000.0, "万"), (1_000.0, "千")] {
        if a >= unit && a % unit == 0.0 {
            return format!("{}{}{}", sign, fmt_num(a / unit), name);
        }
    }
    format!("{}{}", sign, fmt_num_cn(a))
}

fn fmt_num(v: f64) -> String {
    if v.fract() == 0.0 { format!("{}", v as i64) } else { format!("{:.2}", v) }
}

/// 网段扫描那一页：16×16 的格子、图例、SMB 开关，再加深度扫描的详情。
fn render_hostscan(
    ui: &mut egui::Ui,
    hs: &HostScanState,
    smb: bool,
    want_deep: &mut Option<(String, i64)>,
    want_toggle_smb: &mut bool,
) {
    if hs.ips.is_empty() {
        ui.centered_and_justified(|ui| {
            ui.label("暂无扫描数据（运行「网段存活IP扫描」后显示 16×16 网格）");
        });
        return;
    }
    // 顶上我放统计数、SMB 开关和图例
    ui.horizontal_wrapped(|ui| {
        ui.strong(format!("扫描 {} 个IP：存活 {} / 离线 {} / 已处理 {}",
            hs.total, hs.alive, hs.dead, hs.cells.len()));
        ui.separator();
        let smb_label = if smb { "SMB探测：开" } else { "SMB探测：关" };
        let smb_color = if smb { crate::theme::ERR } else { ui.visuals().weak_text_color() };
        if ui.add(egui::Button::new(egui::RichText::new(smb_label).color(smb_color))).clicked() {
            *want_toggle_smb = true;
        }
    });
    ui.horizontal_wrapped(|ui| {
        for (txt, color) in [
            ("存活", crate::theme::OK),
            ("离线", crate::theme::ERR),
            ("未扫描", egui::Color32::from_rgb(128, 128, 128)),
            ("扫描中", crate::theme::INFO),
        ] {
            ui.colored_label(color, "■");
            ui.label(egui::RichText::new(txt).small());
        }
    });
    ui.separator();

    // 左边格子、右边详情，我按 2:1 分
    ui.horizontal_top(|ui| {
        let grid_w = ui.available_width() * 0.62;
        ui.allocate_ui_with_layout(
            egui::Vec2::new(grid_w, 0.0),
            egui::Layout::top_down(egui::Align::Min),
            |ui| {
                let cols = 16usize;
                let cell_w = ((grid_w - 8.0) / cols as f32).max(28.0);
                egui::Grid::new("host_grid").num_columns(cols).spacing([2.0, 2.0]).show(ui, |ui| {
                    for (i, ip) in hs.ips.iter().enumerate() {
                        let (alive, _rtt, ttl, _name) = hs.cells.get(ip)
                            .cloned()
                            .unwrap_or((false, None, None, String::new()));
                        let scanned = hs.cells.contains_key(ip);
                        let is_scanning = hs.scanning.as_deref() == Some(ip.as_str());
                        let (fill, text_color) = if is_scanning {
                            (crate::theme::INFO, egui::Color32::WHITE)
                        } else if !scanned {
                            (egui::Color32::from_rgb(82, 82, 82), egui::Color32::LIGHT_GRAY)
                        } else if alive {
                            (crate::theme::OK, egui::Color32::from_rgb(16, 28, 20))
                        } else {
                            (crate::theme::ERR, egui::Color32::from_rgb(32, 16, 16))
                        };
                        let last = ip.rsplit('.').next().unwrap_or(ip);
                        let btn = egui::Button::new(egui::RichText::new(last).small().color(text_color))
                            .fill(fill)
                            .min_size(egui::Vec2::new(cell_w, 26.0));
                        let clickable = scanned && alive;
                        let resp = ui.add(btn);
                        if clickable && resp.clicked() {
                            *want_deep = Some((ip.clone(), ttl.unwrap_or(255)));
                        }
                        if resp.hovered() && clickable {
                            resp.on_hover_text(format!("{}（存活，点击深度扫描）", ip));
                        } else if resp.hovered() {
                            resp.on_hover_text(format!("{}（{}）", ip,
                                if scanned { if alive { "存活" } else { "离线" } } else { "未扫描" }));
                        }
                        if (i + 1) % cols == 0 { ui.end_row(); }
                    }
                });
            },
        );
        ui.separator();
        ui.allocate_ui_with_layout(
            egui::Vec2::new(ui.available_width(), 0.0),
            egui::Layout::top_down(egui::Align::Min),
            |ui| render_scan_detail(ui, hs),
        );
    });
}

/// 深度扫描详情这一块：主机信息卡、服务徽章、端口列表，展示的东西跟原 Python 那版对齐。
fn render_scan_detail(ui: &mut egui::Ui, hs: &HostScanState) {
    ui.strong("主机详情");
    if let Some(ip) = &hs.scanning {
        ui.colored_label(crate::theme::INFO, format!("深度扫描中：{} …", ip));
        return;
    }
    let Some(info) = &hs.detail else {
        ui.label("点击存活格查看 OS/厂商/端口详情");
        return;
    };
    ui.label(format!("IP：{}", info.ip));
    let hostname = if info.hostname.is_empty() { "-" } else { &info.hostname };
    ui.label(format!("主机名：{}", hostname));
    let vendor = if info.vendor.is_empty() { "-" } else { &info.vendor };
    ui.label(format!("厂商：{}", vendor));
    ui.label(format!("OS推测：{}（TTL {:?}）", info.os, info.ttl));
    if !info.sysdescr.is_empty() {
        ui.label(egui::RichText::new(&info.sysdescr).small().weak());
    }
    if !info.error.is_empty() {
        ui.colored_label(crate::theme::ERR, &info.error);
    }
    ui.separator();
    // 服务徽标，按常见端口认出来的
    const BADGES: [(i64, &str); 12] = [
        (22, "SSH"), (3389, "RDP"), (5900, "VNC"), (21, "FTP"),
        (23, "Telnet"), (512, "Rlogin"), (80, "HTTP"), (443, "HTTPS"),
        (445, "SMB"), (3306, "MySQL"), (6379, "Redis"), (8080, "8080"),
    ];
    // ✓/✗ 在目标字体里没字形，画出来是 □，用户看不懂；改汉字开/关 + 底色徽章
    ui.label(egui::RichText::new("常见服务（绿=开放，灰=未开放）：").small());
    ui.horizontal_wrapped(|ui| {
        for (port, name) in BADGES {
            let open = info.ports.contains(&port);
            let (txt, fg, bg) = if open {
                (format!("{} 开", name), egui::Color32::WHITE, crate::theme::OK)
            } else {
                (format!("{} 关", name), ui.visuals().weak_text_color(),
                 ui.visuals().widgets.inactive.bg_fill)
            };
            egui::Frame::none().fill(bg).rounding(egui::Rounding::same(2.0))
                .inner_margin(egui::Margin::symmetric(5.0, 2.0))
                .show(ui, |ui| {
                    ui.label(egui::RichText::new(txt).small().color(fg));
                });
        }
    });
    ui.separator();
    if info.ports.is_empty() {
        ui.label("无开放端口");
    } else {
        ui.label(format!("开放端口（{} 个）：", info.ports.len()));
        // 三列网格定宽排齐：以前 4 个挤一行用 | 分隔，长短不一看着乱
        egui::Grid::new("open_ports").num_columns(3)
            .spacing([14.0, 3.0]).striped(true).show(ui, |ui| {
            for (i, p) in info.ports.iter().enumerate() {
                let svc = common_service(*p);
                let txt = if svc.is_empty() { format!("{}", p) }
                          else { format!("{} {}", p, svc) };
                ui.label(egui::RichText::new(txt).small().monospace());
                if (i + 1) % 3 == 0 { ui.end_row(); }
            }
        });
    }
    if let Some(smb) = &info.smb {
        ui.separator();
        ui.label("SMB 探测：");
        ui.label(egui::RichText::new(smb.to_string()).small().weak());
    }
}

/// 常见端口对应服务名，我照着 infra/host_scan.py 里 common_service 那些常用项来。
fn common_service(port: i64) -> &'static str {
    match port {
        20 => "FTP-DATA", 21 => "FTP", 22 => "SSH", 23 => "Telnet", 25 => "SMTP",
        53 => "DNS", 80 => "HTTP", 110 => "POP3", 123 => "NTP", 135 => "RPC",
        139 => "NetBIOS", 143 => "IMAP", 161 => "SNMP", 179 => "BGP", 389 => "LDAP",
        443 => "HTTPS", 445 => "SMB", 512 => "rlogin", 513 => "rsh", 514 => "syslog",
        631 => "IPP", 873 => "rsync", 993 => "IMAPS", 995 => "POP3S", 1080 => "SOCKS",
        1433 => "MSSQL", 1521 => "Oracle", 1723 => "PPTP", 1883 => "MQTT", 2049 => "NFS",
        3306 => "MySQL", 3389 => "RDP", 5432 => "PostgreSQL", 5900 => "VNC",
        6379 => "Redis", 8080 => "HTTP-8080", 8443 => "HTTPS-8443", 27017 => "MongoDB",
        _ => "",
    }
}

/// 定时设置窗口：我在里头编辑每天的流水线配置，保存还是交给 Python。
fn render_daily_window(ctx: &egui::Context, st: &mut DailyDialogState, want_save: &mut bool) {
    if !st.open { return; }
    egui::Window::new("定时任务设置")
        .open(&mut st.open)
        .resizable(true)
        .default_size(egui::Vec2::new(560.0, 420.0))
        .show(ctx, |ui| {
            ui.label("每日流水线：采集接口数据 + 备份配置 + CRC 对比");
            ui.separator();
            egui::Grid::new("daily_cfg").num_columns(2).spacing([8.0, 6.0]).show(ui, |ui| {
                ui.label("设备清单"); ui.text_edit_singleline(&mut st.cfg.devices); ui.end_row();
                ui.label("归档根目录"); ui.text_edit_singleline(&mut st.cfg.archive_root); ui.end_row();
                ui.label("并发数"); ui.add(egui::DragValue::new(&mut st.cfg.concurrency).clamp_range(1..=50)); ui.end_row();
                ui.label("超时(秒)"); ui.add(egui::DragValue::new(&mut st.cfg.timeout).clamp_range(5..=300)); ui.end_row();
                ui.label("每日时间"); ui.text_edit_singleline(&mut st.cfg.daily_time); ui.end_row();
                ui.label("跳过采集"); ui.checkbox(&mut st.cfg.skip_collect, ""); ui.end_row();
                ui.label("备份配置"); ui.checkbox(&mut st.cfg.backup_enabled, ""); ui.end_row();
                ui.label("备份目录"); ui.text_edit_singleline(&mut st.cfg.backup_root); ui.end_row();
            });
            ui.checkbox(&mut st.cfg.auto_enabled,
                        "应用开着时每天自动执行（到「每日时间」触发，关掉应用不执行）");
            ui.separator();
            ui.horizontal(|ui| {
                if ui.button("保存配置").clicked() { *want_save = true; }
                if ui.button("重新打开以加载最新").clicked() { st.msg = "请关闭窗口后再次打开「定时设置」".into(); }
                if !st.msg.is_empty() { ui.label(&st.msg); }
            });
        });
}

/// 定时总览窗口：我列出所有定时任务，能立即跑、删掉、改时间。
fn render_schedule_window(
    ctx: &egui::Context,
    st: &mut ScheduleDialogState,
    op_out: &mut Option<(String, String, String, bool)>,
    daemon_status: &str,
    daemon_logs: &[String],
) {
    if !st.open { return; }
    egui::Window::new("定时任务总览")
        .open(&mut st.open)
        .resizable(true)
        .default_size(egui::Vec2::new(680.0, 560.0))
        .show(ctx, |ui| {
            ui.label(egui::RichText::new(format!(
                "{}（应用保持打开，到点自动执行；关闭应用后不执行）",
                daemon_status)).small());
            if !st.running.is_empty() {
                ui.colored_label(crate::theme::WARN, &st.running);
            }
            if st.entries.is_empty() {
                ui.label("暂无定时任务（在「定时设置」里配置）");
            } else {
                egui::Grid::new("sched_grid").num_columns(5).striped(true).show(ui, |ui| {
                    ui.strong("任务"); ui.strong("时间"); ui.strong("状态"); ui.strong("下次"); ui.strong("操作");
                    ui.end_row();
                    for e in st.entries.iter() {
                        ui.label(&e.title);
                        ui.label(&e.at);
                        ui.label(if !e.status.is_empty() { e.status.as_str() }
                                 else if e.enabled { "启用" } else { "停用" });
                        ui.label(&e.next_run);
                        ui.horizontal(|ui| {
                            // 启用/停用走 set：顺带把当前表单参数同步进快照（F7）
                            let toggle = if e.enabled { "停用" } else { "启用" };
                            if ui.button(toggle).clicked() {
                                *op_out = Some(("set".into(), e.key.clone(),
                                                e.at.clone(), !e.enabled));
                            }
                            if ui.button("立即运行").clicked() {
                                *op_out = Some(("run_now".into(), e.key.clone(), String::new(), false));
                            }
                            if ui.button("删除").clicked() {
                                *op_out = Some(("remove".into(), e.key.clone(), String::new(), false));
                            }
                        });
                        ui.end_row();
                    }
                });
            }
            ui.separator();
            ui.horizontal(|ui| {
                if ui.button("重新打开以刷新").clicked() { st.msg = "请关闭窗口后再次打开「定时总览」".into(); }
                if !st.msg.is_empty() { ui.label(&st.msg); }
            });
            ui.label(egui::RichText::new("状态详情（最近执行/下次时间）来自 Python 调度器").small().weak());
            ui.separator();
            ui.strong("调度日志");
            egui::ScrollArea::vertical()
                .id_source("sched_daemon_logs")
                .max_height(140.0)
                .stick_to_bottom(true)
                .show(ui, |ui| {
                    if daemon_logs.is_empty() {
                        ui.label(egui::RichText::new("暂无日志").small().weak());
                    }
                    for line in daemon_logs.iter().rev().take(200).collect::<Vec<_>>().iter().rev() {
                        ui.label(egui::RichText::new(line.as_str()).small().monospace());
                    }
                });
        });
}

/// 凭证管理窗口：列表加增删改；密码只让填，不回显。
fn render_credential_window(
    ctx: &egui::Context,
    st: &mut CredentialDialogState,
    want_save: &mut bool,
    want_del: &mut Option<String>,
) {
    if !st.open { return; }
    egui::Window::new("凭证管理")
        .open(&mut st.open)
        .resizable(true)
        .default_size(egui::Vec2::new(620.0, 440.0))
        .show(ctx, |ui| {
            ui.label(egui::RichText::new("凭证加密存储于本机（DPAPI），密码不回显、不落明文。").small());
            ui.separator();
            if st.items.is_empty() {
                ui.label("暂无凭证");
            } else {
                egui::Grid::new("cred_grid").num_columns(4).striped(true).show(ui, |ui| {
                    ui.strong("名称"); ui.strong("用户名"); ui.strong("类型"); ui.strong("操作");
                    ui.end_row();
                    let mut to_del: Option<String> = None;
                    let mut to_edit: Option<CredItem> = None;
                    for c in st.items.iter() {
                        ui.label(&c.name);
                        ui.label(&c.username);
                        ui.label(&c.auth_type);
                        ui.horizontal(|ui| {
                            if ui.button("编辑").clicked() { to_edit = Some(c.clone()); }
                            if ui.button("删除").clicked() { to_del = Some(c.name.clone()); }
                        });
                        ui.end_row();
                    }
                    if let Some(n) = to_del { *want_del = Some(n); }
                    if let Some(c) = to_edit {
                        st.edit_name = c.name;
                        st.edit_user = c.username;
                        // enable 明文不回显：留空保存保留原值
                        st.edit_enable.clear();
                        st.edit_has_enable = c.has_enable;
                        st.clear_enable = false;
                        st.edit_secret.clear();
                    }
                });
            }
            ui.separator();
            egui::Grid::new("cred_edit").num_columns(2).show(ui, |ui| {
                ui.label("名称"); ui.text_edit_singleline(&mut st.edit_name); ui.end_row();
                ui.label("用户名"); ui.text_edit_singleline(&mut st.edit_user); ui.end_row();
                ui.label("密码"); ui.add(egui::TextEdit::singleline(&mut st.edit_secret).password(true)
                    .hint_text("编辑已有凭证时留空保留原值")); ui.end_row();
                ui.label("启用串"); ui.add(egui::TextEdit::singleline(&mut st.edit_enable).password(true)
                    .hint_text(if st.edit_has_enable { "已设置，留空保留原值" } else { "可选" })); ui.end_row();
                if st.edit_has_enable {
                    ui.label(""); ui.checkbox(&mut st.clear_enable, "清除已保存的启用串"); ui.end_row();
                }
            });
            ui.horizontal(|ui| {
                if ui.button("保存").clicked() { *want_save = true; }
                if ui.button("清空").clicked() {
                    st.edit_name.clear(); st.edit_user.clear();
                    st.edit_secret.clear(); st.edit_enable.clear();
                    st.edit_has_enable = false; st.clear_enable = false;
                }
                if !st.msg.is_empty() { ui.label(&st.msg); }
            });
        });
}

/// 结果表面板：筛选框、能点的排序表头、导出按钮，还有个历史入口。
fn render_result_panel(
    ui: &mut egui::Ui,
    cols: &[String],
    all_rows: &[Vec<String>],
    view: &[usize],
    sort_col: Option<usize>,
    sort_asc: bool,
    filter: &mut String,
    status_filter: &mut StatusFilter,
    exp_path: &mut String,
    exp_msg: &str,
    want_sort: &mut Option<usize>,
    want_export_kind: &mut Option<ExportKind>,
    want_history: &mut bool,
    want_open_dir: &mut bool,
    ui_scale: f32,
    total_rows: usize,
    running: bool,
    tool_id: &str,
) {
    ui.horizontal_wrapped(|ui| {
        ui.label("状态：");
        for (f, label) in [(StatusFilter::All, "全部"), (StatusFilter::Success, "成功"), (StatusFilter::Fail, "失败")] {
            let selected = *status_filter == f;
            let btn = egui::Button::new(label).selected(selected).small();
            if ui.add(btn).clicked() { *status_filter = f; }
        }
        ui.separator();
        ui.label("查找：");
        ui.add(egui::TextEdit::singleline(filter).desired_width(130.0).hint_text("关键字"));
    });
    ui.horizontal_wrapped(|ui| {
        if crate::icons::icon_button(ui, crate::icons::Icon::Download, "导出 CSV") {
            *want_export_kind = Some(ExportKind::Csv);
        }
        if crate::icons::icon_button(ui, crate::icons::Icon::Table, "导出 Excel") {
            *want_export_kind = Some(ExportKind::Excel);
        }
        ui.add(egui::TextEdit::singleline(exp_path).desired_width(190.0).hint_text("导出路径（.csv/.xlsx）"));
        ui.separator();
        if crate::icons::icon_button(ui, crate::icons::Icon::Folder, "历史结果") { *want_history = true; }
        if crate::icons::icon_button(ui, crate::icons::Icon::Folder, "打开结果目录") { *want_open_dir = true; }
        ui.separator();
        ui.label(egui::RichText::new(format!("共 {} 行（显示 {}）· 字号 {:.0}%", total_rows, view.len(), ui_scale * 100.0)).small().weak());
    });
    if !exp_msg.is_empty() {
        ui.label(egui::RichText::new(exp_msg).small().weak());
    }
    ui.separator();

    if view.is_empty() {
        // 跑着的时候空表最容易被当成"卡死了"：给个明确的等待态，
        // 说明结果是一条条出来的，不是攒到最后才显示。
        if running {
            ui.horizontal(|ui| {
                ui.spinner();
                // 等待文案按工具区分：以前写死 Ping 的持续模式说明，
                // CRC 对比等模块运行中也显示 Ping 的话，用户以为串台了。
                ui.label(match tool_id {
                    "ping_check" => "运行中，正在等首批结果…（每个目标跑完先出一行，持续模式默认 60 秒收尾）",
                    "crc_compare" => "运行中，正在对比昨日/今日日志…（进度见上方，结果跑完一次性出表）",
                    "crc_trend" => "运行中，正在统计历史趋势…（跑完在图表页出排行图）",
                    "host_scan" => "运行中，正在扫描存活 IP…（格子在扫描页实时点亮）",
                    "iface_collect" | "iface_desc" => "运行中，正在逐台采集…（每台跑完先出一行）",
                    "batch_backup" => "运行中，正在逐台备份配置…（每台跑完先出一行）",
                    _ => "运行中，正在等首批结果…",
                });
            });
        } else {
            ui.label(if filter.is_empty() && *status_filter == StatusFilter::All { "本次未产生结果数据" } else { "无匹配结果" });
        }
        return;
    }
    // 列宽按表头和前 200 行采样估算并固定：虚拟滚动时只画可见行，
    // 列宽若跟着可见行变，滚动时整表会左右跳。超长单元格截断显示，
    // 悬浮看全文，导出仍是完整数据。
    let ncol = cols.len().max(1);
    let mut col_w: Vec<f32> = cols.iter().map(|c| est_text_w(c) + 28.0).collect();
    col_w.resize(ncol, 90.0);
    for &ri in view.iter().take(200) {
        if let Some(row) = all_rows.get(ri) {
            for (ci, cell) in row.iter().enumerate().take(ncol) {
                col_w[ci] = col_w[ci].max((est_text_w(cell) + 16.0).min(320.0));
            }
        }
    }
    let row_h = 24.0_f32;
    // 表头固定在滚动区外，点表头排序
    ui.horizontal(|ui| {
        ui.spacing_mut().item_spacing.x = 8.0;
        for (i, c) in cols.iter().enumerate() {
            let marker = if sort_col == Some(i) { if sort_asc { " ▲" } else { " ▼" } } else { "" };
            let color = if sort_col == Some(i) {
                crate::theme::accent(ui.visuals().dark_mode)
            } else {
                ui.visuals().text_color()
            };
            let rt = egui::RichText::new(format!("{}{}", c, marker)).strong().color(color);
            let btn = egui::Button::new(rt).frame(false);
            if ui.add_sized([col_w[i], row_h], btn).clicked() {
                *want_sort = Some(i);
            }
        }
    });
    ui.separator();
    // 虚拟化滚动：5000 行也只渲染屏幕里那几十行，滚动不卡。
    egui::ScrollArea::both().auto_shrink([false, false])
        .max_height((ui.available_height()).max(240.0))
        .show_rows(ui, row_h, view.len(), |ui, range| {
            for vi in range {
                let row = &all_rows[view[vi]];
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing.x = 8.0;
                    for col in 0..ncol {
                        let text = row.get(col).map(|x| x.as_str()).unwrap_or("");
                        let color = if text.contains("部分成功") {
                            Some(crate::theme::WARN)
                        } else {
                            match status_class(text) {
                                Some(true) => Some(crate::theme::OK),
                                Some(false) => Some(crate::theme::ERR),
                                None => None,
                            }
                        };
                        let mut rt = egui::RichText::new(text);
                        if let Some(c) = color { rt = rt.color(c); }
                        let label = egui::Label::new(rt).truncate(true);
                        let resp = ui.add_sized([col_w[col], row_h], label);
                        if est_text_w(text) + 16.0 > col_w[col] {
                            resp.on_hover_text(text);
                        }
                    }
                });
            }
        });
}

/// 估算文本显示宽度：中文/全角按 12.5px，ASCII 按 7px，够列宽估算用。
fn est_text_w(s: &str) -> f32 {
    s.chars().map(|c| if (c as u32) > 0x2E7F { 12.5 } else { 7.0 }).sum()
}

/// 历史结果窗口：我列出以前那些批次，点一下就加载进来盖掉当前结果表。
fn render_history_window(
    ctx: &egui::Context,
    st: &mut HistoryDialogState,
    load_out: &mut Option<String>,
) {
    if !st.open { return; }
    egui::Window::new("历史结果")
        .open(&mut st.open)
        .resizable(true)
        .default_size(egui::Vec2::new(560.0, 420.0))
        .show(ctx, |ui| {
            if st.items.is_empty() {
                ui.label("暂无历史结果");
            } else {
                egui::ScrollArea::vertical().show(ui, |ui| {
                    for it in st.items.iter() {
                        let stats = it.stats.as_object();
                        let total = stats.and_then(|o| o.get("total")).and_then(|v| v.as_i64()).unwrap_or(0);
                        let ok = stats.and_then(|o| o.get("success")).and_then(|v| v.as_i64()).unwrap_or(0);
                        let fail = stats.and_then(|o| o.get("fail")).and_then(|v| v.as_i64()).unwrap_or(0);
                        ui.horizontal(|ui| {
                            if ui.button("加载").clicked() { *load_out = Some(it.dir.clone()); }
                            ui.strong(&it.started_at);
                            ui.label(format!("[{}] 总{} 成功{} 失败{}", it.status, total, ok, fail));
                        });
                    }
                });
            }
            if !st.msg.is_empty() {
                ui.separator();
                ui.colored_label(crate::theme::ERR, &st.msg);
            }
        });
}

/// 从 Python 的 stderr 里挑出真正有用的报错段。
/// 平时 stderr 里混着 logging 的 INFO 行，整段丢给用户等于没说；
/// 我先找 Traceback 起头的那一段，没有就退回最后几条含 Error/Exception 的行。
fn stderr_error_tail(text: &str) -> String {
    let lines: Vec<&str> = text.lines().collect();
    let mut start: Option<usize> = None;
    for (i, l) in lines.iter().enumerate().rev() {
        if l.trim_start().starts_with("Traceback (most recent call last)") { start = Some(i); break; }
    }
    let picked: Vec<&str> = match start {
        Some(i) => lines[i..].iter().copied().filter(|l| !l.trim().is_empty()).collect(),
        None => {
            let tail: Vec<&str> = lines.iter().rev()
                .filter(|l| {
                    let t = l.to_lowercase();
                    t.contains("error") || t.contains("exception") || t.contains("traceback")
                        || t.contains("no module") || t.contains("cannot")
                })
                .take(12).copied().collect();
            tail.into_iter().rev().collect()
        }
    };
    let mut s = picked.join("\n");
    // 异常栈可能上千行，我留最后 1500 字，关键信息都在末尾
    let n = s.chars().count();
    if n > 1500 {
        s = s.chars().skip(n - 1500).collect();
    }
    s
}

/// 环境体检窗口。报告是 Python 侧生成的纯文本，我按行画出来，
/// 用户点"复制报告"就能整段发出来——省得再问"你那边到底是什么环境"。
fn render_selfcheck_window(
    ctx: &egui::Context,
    st: &mut SelfCheckState,
    want_rerun: &mut bool,
) {
    if !st.open { return; }
    egui::Window::new("环境自检")
        .open(&mut st.open)
        .resizable(true)
        .default_size(egui::vec2(720.0, 560.0))
        .show(ctx, |ui| {
            ui.horizontal(|ui| {
                if ui.button("重新检测").clicked() { *want_rerun = true; }
                if ui.button("复制报告").clicked() {
                    ui.output_mut(|o| o.copied_text = st.text.clone());
                    st.msg = "已复制到剪贴板".into();
                }
                if st.running { ui.spinner(); ui.label("检测中…"); }
            });
            if !st.msg.is_empty() {
                ui.label(egui::RichText::new(&st.msg).small().weak());
            }
            ui.separator();
            egui::ScrollArea::both().auto_shrink([false, false]).show(ui, |ui| {
                if st.text.is_empty() {
                    ui.label(if st.running { "正在检测环境…" } else { "点「重新检测」生成报告" });
                } else {
                    for line in st.text.lines() {
                        ui.label(egui::RichText::new(line).monospace().size(12.0));
                    }
                }
            });
        });
}

/// 我自绘的文件/目录选择器。不引 rfd 是为了守住 Win7 兼容和 Rust 1.77 的 MSRV。
/// 用 std::fs 列目录：路径框可直接粘贴，列表双击进子目录/选文件，确定回填。

/// Windows 系统自带文件/目录选择框（IFileOpenDialog），选目录时加 FOS_PICKFOLDERS。
fn native_pick(start_dir: &std::path::Path, folder: bool) -> Option<std::path::PathBuf> {
    use windows::core::HSTRING;
    use windows::Win32::System::Com::{CoCreateInstance, CoInitializeEx, CoTaskMemFree, CLSCTX_INPROC_SERVER, COINIT_APARTMENTTHREADED};
    use windows::Win32::UI::Shell::{FileOpenDialog, IFileOpenDialog, IShellItem, FOS_FORCEFILESYSTEM, FOS_PATHMUSTEXIST, FOS_PICKFOLDERS, SIGDN_FILESYSPATH};
    unsafe {
        let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
        let dlg: IFileOpenDialog = CoCreateInstance(&FileOpenDialog, None, CLSCTX_INPROC_SERVER).ok()?;
        let mut opts = dlg.GetOptions().ok()?;
        opts |= FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST;
        if folder { opts |= FOS_PICKFOLDERS; }
        let _ = dlg.SetOptions(opts);
        if start_dir.is_dir() {
            if let Ok(item) = windows::Win32::UI::Shell::SHCreateItemFromParsingName::<_, _, IShellItem>(&HSTRING::from(start_dir.to_string_lossy().as_ref()), None) {
                let _ = dlg.SetFolder(&item);
            }
        }
        dlg.Show(None).ok()?;
        let item = dlg.GetResult().ok()?;
        let pw = item.GetDisplayName(SIGDN_FILESYSPATH).ok()?;
        let path = pw.to_string().ok()?;
        CoTaskMemFree(Some(pw.0 as *const _));
        Some(std::path::PathBuf::from(path))
    }
}

fn render_file_picker(ctx: &egui::Context, st: &mut FilePickerState, confirm: &mut bool) {
    if !st.open { return; }
    let title = match st.kind {
        PickerKind::Dir => "选择目录",
        PickerKind::DeviceList => "选择设备清单",
        PickerKind::File => "选择文件",
    };
    // 目录导航的意图我在闭包里记下来，出来再改 st，避免借用打架
    let mut nav_into: Option<String> = None;
    let mut nav_up = false;
    let mut do_refresh = false;
    let mut from_input = false; // 这次刷新是不是路径框改出来的（要拿 path_input 当目录）
    egui::Window::new(title).collapsible(false).resizable(true)
        .default_size(egui::vec2(560.0, 460.0))
        .show(ctx, |ui| {
            ui.label("路径（可直接输入或粘贴）：");
            let changed = ui.text_edit_singleline(&mut st.path_input).changed();
            if changed { do_refresh = true; from_input = true; }
            ui.horizontal(|ui| {
                if ui.button("↑ 上级").clicked() { nav_up = true; }
                if ui.button("刷新列表").clicked() { do_refresh = true; }
                ui.label(egui::RichText::new(&st.current).small().weak());
            });
            ui.separator();
            egui::ScrollArea::vertical().max_height(300.0).show(ui, |ui| {
                if st.entries.is_empty() && st.err.is_empty() {
                    ui.label("（空目录）");
                }
                for (name, is_dir) in st.entries.clone() {
                    let label = if is_dir { format!("[目录] {}", name) } else { name.clone() };
                    if ui.selectable_label(false, label).clicked() {
                        let full = std::path::Path::new(&st.current).join(&name)
                            .to_string_lossy().into_owned();
                        st.path_input = full.clone();
                        if is_dir { nav_into = Some(full); }
                    }
                }
            });
            if !st.err.is_empty() {
                ui.colored_label(crate::theme::ERR, &st.err);
            }
            ui.separator();
            ui.horizontal(|ui| {
                if ui.button("确定").clicked() { *confirm = true; }
                if ui.button("取消").clicked() { st.open = false; }
            });
        });
    if nav_up {
        if let Some(parent) = std::path::Path::new(&st.current).parent() {
            st.current = parent.to_string_lossy().into_owned();
            st.path_input = st.current.clone();
        }
        do_refresh = true;
    }
    if let Some(dir) = nav_into {
        st.current = dir.clone();
        st.path_input = dir;
        do_refresh = true;
    }
    if do_refresh {
        // 复用已有的列目录逻辑：这里直接内联，因为 refresh_picker_entries 在 impl 里
        // 关键：从路径框改出来的刷新必须拿 path_input 当目录。以前这里永远读 current，
        // 用户粘贴的路径根本没生效，列表和报错都对着那个旧目录。
        let raw = if from_input { st.path_input.clone() } else { st.current.clone() };
        let dir = clean_path(&raw);
        st.current = dir.clone();
        st.path_input = dir.clone();
        match std::fs::read_dir(&dir) {
            Ok(rd) => {
                let mut dirs = Vec::new();
                let mut files = Vec::new();
                for ent in rd.flatten() {
                    let name = ent.file_name().to_string_lossy().into_owned();
                    if ent.path().is_dir() { dirs.push((name, true)); }
                    else { files.push((name, false)); }
                }
                dirs.sort_by(|a, b| a.0.to_lowercase().cmp(&b.0.to_lowercase()));
                files.sort_by(|a, b| a.0.to_lowercase().cmp(&b.0.to_lowercase()));
                dirs.extend(files);
                st.entries = dirs;
                st.err.clear();
            }
            Err(e) => {
                st.entries.clear();
                st.err = format!("无法读取目录：{}（当前路径：{}）", e, dir);
            }
        }
    }
}

