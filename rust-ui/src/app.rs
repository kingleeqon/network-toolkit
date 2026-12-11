//! Windows 目标下的 egui 主界面。
//! 复用 Python 逻辑层：启动即读 manifest，运行工具即 spawn `--bridge` 子进程。
//! 覆盖对账清单 UI 层 U1-U10 / U20 / U21；U11 图表、U13 扫描可视化在 B4 数据化后接入。
use network_toolkit_ui::bridge::{load_manifest, BridgeEvent, BridgeSession};
use network_toolkit_ui::model::{ControlInfo, Manifest, ParamSpec, RawMessage, Tool};
use eframe::egui;
use std::collections::HashMap;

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

/// 加载 CJK 字体（微软雅黑/宋体），否则 egui 默认字体显示中文为方块。
/// 只做一次，字体定义在 App::new 里通过 ctx 设置。
fn configure_fonts_once() {
    // 实际设置在 MainApp::new 的 ctx 上完成，这里保留扩展点。
}

fn install_cjk_font(ctx: &egui::Context) {
    let candidates = [
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/simsun.ttc",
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

struct MainApp {
    // 环境与清单
    python: String,
    app_dir: String,
    manifest: Option<Manifest>,
    manifest_error: Option<String>,
    // 选择状态
    selected: Option<String>,
    forms: HashMap<String, HashMap<String, FormValue>>,
    // 运行会话与结果
    session: Option<BridgeSession>,
    result_cols: Vec<String>,
    result_rows: Vec<Vec<String>>,
    logs: Vec<(String, String)>, // (level, msg)
    progress: (i64, i64, String),
    control: Option<ControlInfo>,
    active_tab: String,
    // 外观
    dark: bool,
    wip_notice: Option<String>,
}

impl MainApp {
    fn new() -> Self {
        let python = std::env::var("NT_PYTHON").unwrap_or_else(|_| "python.exe".into());
        let app_dir = std::env::var("NT_APP_DIR").unwrap_or_else(|_| {
            // 默认：exe 在 <repo>/rust-ui/target/... 时向上找仓库根；打包后与 exe 同目录
            let exe = std::env::current_exe().ok();
            let dir = exe
                .and_then(|p| p.parent().map(|x| x.to_path_buf()))
                .unwrap_or_default();
            dir.to_string_lossy().into_owned()
        });
        let mut app = Self {
            python,
            app_dir,
            manifest: None,
            manifest_error: None,
            selected: None,
            forms: HashMap::new(),
            session: None,
            result_cols: Vec::new(),
            result_rows: Vec::new(),
            logs: Vec::new(),
            progress: (0, 0, String::new()),
            control: None,
            active_tab: "result".into(),
            dark: true,
            wip_notice: None,
        };
        app.load_manifest();
        app
    }

    /// spawn `python --list-tools-json` 读取工具清单（保住「丢文件即接入」）。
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
        self.selected = Some(id.to_string());
        self.result_rows.clear();
        self.logs.clear();
        self.control = None;
        self.progress = (0, 0, String::new());
        let tool_clone = self.tool().cloned(); // 关键：clone 断开借用
        if let Some(t) = tool_clone {
            self.result_cols = t.result_columns.clone();
            self.active_tab = t.output_tabs.first().cloned().unwrap_or_else(|| "result".into());
            if !self.forms.contains_key(id) {
                let mut m = HashMap::new();
                for p in &t.params {
                    m.insert(p.key.clone(), FormValue::from_spec(p));
                }
                self.forms.insert(id.to_string(), m);
            }
            if t.wip {
                self.wip_notice = Some(t.name.clone());
            }
        }
    }

    fn start_run(&mut self) {
        let id = match self.selected.clone() { Some(x) => x, None => return };
        let tool = match self.tool() { Some(t) => t.clone(), None => return };
        if tool.wip {
            self.wip_notice = Some(tool.name.clone());
            return;
        }
        let params: Vec<(String, String)> = self
            .forms
            .get(&id)
            .map(|m| m.iter().map(|(k, v)| (k.clone(), v.as_param())).collect())
            .unwrap_or_default();
        match BridgeSession::spawn(&self.python, &self.app_dir, &id, &params) {
            Ok(s) => {
                self.session = Some(s);
                self.result_rows.clear();
                self.logs.clear();
                self.control = None;
                self.progress = (0, 0, String::new());
                self.push_log("INFO", format!("任务开始：{}", tool.name));
            }
            Err(e) => self.push_log("ERROR", e),
        }
    }

    fn cancel_run(&mut self) {
        if let Some(s) = self.session.as_mut() {
            match s.cancel() {
                Ok(_) => self.push_log("WARN", "已下发取消指令".into()),
                Err(e) => self.push_log("ERROR", format!("取消失败：{}", e)),
            }
        }
    }

    fn push_log(&mut self, level: &str, msg: String) {
        self.logs.push((level.to_string(), msg));
        if self.logs.len() > 5000 {
            self.logs.remove(0);
        }
    }

    fn drain_events(&mut self) {
        let events = self.session.as_ref().map(|s| s.try_recv()).unwrap_or_default();
        for ev in events {
            match ev {
                BridgeEvent::Message(m) => {
                    if let Some(l) = m.as_log() {
                        self.push_log(&l.level, l.msg);
                    } else if let Some(p) = m.as_progress() {
                        self.progress = (p.current, p.total, p.item);
                    } else if let Some(r) = m.as_result() {
                        self.result_rows.push(RawMessage::row_to_strings(&r.row));
                    } else if m.is_control() {
                        self.control = m.as_control();
                        if let Some(c) = &self.control {
                            self.push_log(
                                "INFO",
                                format!("任务结束：state={} exit={} 耗时统计 {:?}", c.state, c.exit_code, c.stats),
                            );
                        }
                    }
                }
                BridgeEvent::BadLine(line) => self.push_log("WARN", format!("忽略坏行：{}", line)),
                BridgeEvent::IoError(e) => self.push_log("ERROR", format!("读取失败：{}", e)),
                BridgeEvent::Exited(code) => {
                    self.push_log("INFO", format!("子进程退出码：{}", code));
                    self.session = None; // 进程已结束，释放句柄
                }
            }
        }
    }

    fn running(&self) -> bool { self.session.is_some() }
}

impl eframe::App for MainApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        install_cjk_font(ctx);
        ctx.set_visuals(if self.dark { egui::Visuals::dark() } else { egui::Visuals::light() });
        self.drain_events();

        // ===== 数据先行：把闭包要读的数据 clone 成局部量，闭包内不持有 &self =====
        let python_label = self.python.clone();
        let dark = self.dark;
        let running = self.running();
        let manifest_err = self.manifest_error.clone();
        // 工具树：[(category, id, name, wip, selected)]
        let mut tree: Vec<(String, String, String, bool, bool)> = Vec::new();
        if let Some(m) = &self.manifest {
            let mut cats: Vec<String> = m.category_order.clone();
            for t in &m.tools {
                if !cats.contains(&t.category) { cats.push(t.category.clone()); }
            }
            for cat in &cats {
                for t in m.tools.iter().filter(|t| &t.category == cat) {
                    tree.push((cat.clone(), t.id.clone(), t.name.clone(), t.wip,
                               self.selected.as_deref() == Some(t.id.as_str())));
                }
            }
        }
        let has_manifest = self.manifest.is_some();
        let tool = self.tool().cloned(); // Option<Tool> 局部所有权

        // 意图（闭包内只写，闭包外统一执行）
        let mut want_select: Option<String> = None;
        let mut want_retry = false;
        let mut want_run = false;
        let mut want_cancel = false;
        let mut want_toggle_theme = false;
        let mut want_tab: Option<String> = None;
        // 表单局部值：[(key, ParamSpec, FormValue, enabled)]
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

        // ===== 顶部栏 =====
        egui::TopBottomPanel::top("top").show(ctx, |ui| {
            ui.horizontal(|ui| {
                ui.heading("network-toolkit");
                ui.separator();
                ui.label(format!("Python: {}", python_label));
                ui.separator();
                if ui.button(if dark { "浅色主题" } else { "深色主题" }).clicked() { want_toggle_theme = true; }
                ui.separator();
                if running { ui.colored_label(egui::Color32::YELLOW, "运行中…"); }
                else { ui.label("空闲"); }
            });
        });

        // ===== 左侧工具树 =====
        egui::SidePanel::left("tools").default_width(230.0).show(ctx, |ui| {
            ui.heading("工具");
            ui.separator();
            egui::ScrollArea::vertical().show(ui, |ui| {
                if let Some(err) = &manifest_err {
                    ui.colored_label(egui::Color32::RED, format!("清单加载失败：{}", err));
                    if ui.button("重试").clicked() { want_retry = true; }
                } else if has_manifest {
                    let mut seen_cats: Vec<String> = Vec::new();
                    for (cat, _, _, _, _) in &tree {
                        if !seen_cats.contains(cat) {
                            seen_cats.push(cat.clone());
                            ui.collapsing(cat.clone(), |ui| render_tree_items(ui, &tree, cat, &mut want_select));
                        }
                    }
                } else {
                    ui.label("加载中…");
                }
            });
        });

        // ===== 中央区 =====
        egui::CentralPanel::default().show(ctx, |ui| {
            let Some(t) = &tool else {
                ui.centered_and_justified(|ui| { ui.label("请从左侧选择一个工具"); });
                return;
            };
            ui.heading(&t.name);
            if !t.description.is_empty() { ui.label(&t.description); }
            ui.separator();

            // 参数表单（Schema 驱动）
            egui::Grid::new("form").num_columns(2).spacing([10.0, 6.0]).show(ui, |ui| {
                for (key, spec, val, enabled) in form_local.iter_mut() {
                    ui.add_enabled(*enabled, egui::Label::new(&spec.label));
                    ui.add_enabled_ui(*enabled, |ui| render_param(ui, spec, val));
                    ui.end_row();
                    let _ = key;
                }
            });

            ui.horizontal(|ui| {
                if ui.button("▶ 运行").clicked() { want_run = true; }
                if ui.button("■ 取消").clicked() { want_cancel = true; }
                ui.separator();
                if t.show_kpi {
                    let (cur, total, _) = self_progress(&self.progress);
                    ui.label(format!("进度 {}/{}", cur, total));
                }
            });

            let (cur, total, item) = self_progress(&self.progress);
            if total > 0 {
                ui.add(egui::ProgressBar::new(cur as f32 / total as f32)
                    .text(format!("{}/{} {}", cur, total, item)));
            }
            ui.separator();

            let tabs = if t.output_tabs.is_empty() { vec!["result".to_string(), "log".to_string()] }
                       else { t.output_tabs.clone() };
            ui.horizontal(|ui| {
                for tab in &tabs {
                    if ui.selectable_label(self.active_tab == *tab, tab_label(tab)).clicked() {
                        want_tab = Some(tab.clone());
                    }
                }
            });
            ui.separator();

            let rows = &self.result_rows;
            let cols = if self.result_cols.is_empty() {
                (1..=rows.first().map(|r| r.len()).unwrap_or(1)).map(|i| format!("列{}", i)).collect::<Vec<_>>()
            } else { self.result_cols.clone() };
            let logs = &self.logs;
            let ctrl = &self.control;
            let active = self.active_tab.clone();
            egui::ScrollArea::vertical().show(ui, |ui| {
                match active.as_str() {
                    "result" | "hostscan" => render_result_table(ui, &cols, rows),
                    "log" => render_logs(ui, logs),
                    "summary" => render_summary(ui, ctrl),
                    "chart" => {
                        ui.colored_label(egui::Color32::YELLOW,
                            "图表数据化（B4）待接入：当前 bridge 仅对 Figure 做降级标记。");
                        ui.label("后续将 Figure 转为结构化数据后由 Rust 用 egui_plot 重绘。");
                    }
                    _ => { ui.label("未知标签页"); }
                }
            });
        });

        // wip 提示
        if let Some(name) = self.wip_notice.clone() {
            egui::Window::new("功能开发中").collapsible(false).resizable(false).show(ctx, |ui| {
                ui.label(format!("「{}」功能还在开发中，敬请期待。", name));
                if ui.button("知道了").clicked() { self.wip_notice = None; }
            });
        }

        // ===== 统一执行意图 =====
        if want_toggle_theme { self.dark = !self.dark; }
        if want_retry { self.load_manifest(); }
        if let Some(id) = want_select { self.select_tool(&id); }
        if let Some(tab) = want_tab { self.active_tab = tab; }
        if want_run { self.start_run(); }
        if want_cancel { self.cancel_run(); }
        // 把局部表单值写回 self.forms
        if let Some(id) = form_tool_id {
            let form = self.forms.entry(id).or_default();
            for (key, _, val, _) in form_local {
                form.insert(key, val);
            }
        }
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

/// enabled_when 本地判定：从 form 局部值里取条件字段，避免借用 self。
fn enabled_when_local(p: &ParamSpec, _keys: &[String], form: &HashMap<String, FormValue>) -> bool {
    let Some(cond) = &p.enabled_when else { return true; };
    let key = cond.get("key").and_then(|v| v.as_str()).unwrap_or("");
    let cur = form.get(key).map(|v| v.as_param()).unwrap_or_default();
    let target = cond.get("value").map(|v| v.to_string()).unwrap_or_default();
    let op = cond.get("op").and_then(|v| v.as_str()).unwrap_or("");
    match op {
        "==" | "=" => cur == target.trim_matches('"'),
        "!=" => cur != target.trim_matches('"'),
        ">" => cur.parse::<f64>().unwrap_or(0.0) > target.parse::<f64>().unwrap_or(0.0),
        "<" => cur.parse::<f64>().unwrap_or(0.0) < target.parse::<f64>().unwrap_or(0.0),
        "nonempty" | "truthy" => !cur.is_empty() && cur != "false" && cur != "0",
        _ => true,
    }
}

/// 工具树某一分类下的条目渲染；点击只记录 id，实际选择在外层执行。
fn render_tree_items(
    ui: &mut egui::Ui,
    tree: &[(String, String, String, bool, bool)],
    cat: &str,
    want_select: &mut Option<String>,
) {
    for (c, id, name, wip, selected) in tree {
        if c != cat { continue; }
        let label = if *wip { format!("{} (开发中)", name) } else { name.clone() };
        if ui.selectable_label(*selected, label).clicked() {
            *want_select = Some(id.clone());
        }
    }
}

fn self_progress(p: &(i64, i64, String)) -> (i64, i64, String) {
    (p.0, p.1, p.2.clone())
}

/// 参数控件渲染（纯函数，不碰 self）。
fn render_param(ui: &mut egui::Ui, p: &ParamSpec, val: &mut FormValue) {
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
                egui::ComboBox::from_id_source(&p.key).selected_text(s.as_str()).show_ui(ui, |ui| {
                    for o in &opts { if ui.selectable_label(s == o, o).clicked() { *s = o.clone(); } }
                });
            }
        }
        "file" | "dir" | "device_list" => {
            if let FormValue::Text(s) = val {
                ui.horizontal(|ui| {
                    ui.text_edit_singleline(s);
                    ui.label("← 输入或粘贴路径");
                });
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
}

fn render_result_table(ui: &mut egui::Ui, cols: &[String], rows: &[Vec<String>]) {
    if rows.is_empty() { ui.label("暂无结果"); return; }
    egui::Grid::new("result_grid").striped(true).num_columns(cols.len().max(1)).show(ui, |ui| {
        for c in cols { ui.strong(c); }
        ui.end_row();
        for row in rows {
            for col in 0..cols.len().max(1) {
                let text = row.get(col).cloned().unwrap_or_default();
                if text.contains("失败") || text.contains("FAIL") {
                    ui.colored_label(egui::Color32::RED, text);
                } else { ui.label(text); }
            }
            ui.end_row();
        }
    });
}

fn render_logs(ui: &mut egui::Ui, logs: &[(String, String)]) {
    for (level, msg) in logs {
        let color = match level.as_str() {
            "ERROR" => egui::Color32::RED,
            "WARN" => egui::Color32::YELLOW,
            _ => egui::Color32::LIGHT_GRAY,
        };
        ui.horizontal(|ui| {
            ui.colored_label(color, format!("[{}]", level));
            ui.label(msg);
        });
    }
}

fn render_summary(ui: &mut egui::Ui, ctrl: &Option<ControlInfo>) {
    if let Some(c) = ctrl {
        ui.label(format!("任务 ID：{}", c.task_id));
        ui.label(format!("状态：{}", c.state));
        ui.label(format!("退出码：{}", c.exit_code));
        ui.label(format!("输出目录：{}", c.output_dir));
        ui.separator();
        ui.label(format!("总数 {} / 成功 {} / 部分 {} / 失败 {} / 跳过 {}",
            c.stats.total, c.stats.success, c.stats.partial, c.stats.fail, c.stats.skipped));
    } else { ui.label("暂无汇总"); }
}
