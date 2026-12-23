//! 协议里来来回回那些数据的结构，我都放这儿解析了。
//! 字段是照着 Python 那边 `--list-tools-json` 和 `--bridge` 的输出一个个对出来的（见 core/bridge.py）。
//! 跑的是 Rust 1.77.2 加 Win7，所以 1.78 以后的特性我一个没用。
use serde::Deserialize;
use serde_json::Value;
use std::collections::HashMap;

/// 结果表排序比较：数值按数字比（认千分位逗号、百分号、ms 后缀），
/// IPv4 按四段数值比（不然 192.168.1.10 会排到 .2 前面），
/// 其余按字符串比。空值排最后（升序时）。
pub fn cmp_cells(a: &str, b: &str) -> std::cmp::Ordering {
    use std::cmp::Ordering;
    let (a, b) = (a.trim(), b.trim());
    match (a.is_empty(), b.is_empty()) {
        (true, true) => return Ordering::Equal,
        (true, false) => return Ordering::Greater,
        (false, true) => return Ordering::Less,
        _ => {}
    }
    // 先分桶再桶内比，保证全序：混合数值/文本直接两两比会成环
    // （9 < 10 < "2a" < "9"），排序结果随初始顺序漂移。
    fn bucket(s: &str) -> (u8, f64) {
        if parse_ipv4(s).is_some() { return (0, 0.0); }
        if let Some(v) = parse_num_cell(s) { return (1, v); }
        (2, 0.0)
    }
    let (ba, va) = bucket(a);
    let (bb, vb) = bucket(b);
    if ba != bb { return ba.cmp(&bb); }
    match ba {
        0 => parse_ipv4(a).cmp(&parse_ipv4(b)),
        1 => va.partial_cmp(&vb).unwrap_or(Ordering::Equal),
        _ => a.cmp(b),
    }
}

fn parse_ipv4(s: &str) -> Option<[u8; 4]> {
    let parts: Vec<&str> = s.split('.').collect();
    if parts.len() != 4 { return None; }
    let mut out = [0u8; 4];
    for (i, p) in parts.iter().enumerate() {
        if p.is_empty() || !p.bytes().all(|c| c.is_ascii_digit()) { return None; }
        out[i] = p.parse().ok()?;
    }
    Some(out)
}

fn parse_num_cell(s: &str) -> Option<f64> {
    let t = s.replace(',', "");
    let t = t.trim_end_matches('%').trim_end_matches("ms").trim();
    if t.is_empty() { return None; }
    // NaN/inf 不算数值，不然跟一切都相等把排序搅乱
    t.parse::<f64>().ok().filter(|v| v.is_finite())
}

/// 状态词分类：Some(true)=成功，Some(false)=需关注（失败/离线/超时/
/// 部分成功/已跳过），None=中性。以前用子串判断，部分成功含"成功"
/// 被算进成功筛选、已跳过两边都不进，跟汇总统计对不上。
pub fn status_class(s: &str) -> Option<bool> {
    let s = s.trim();
    if s.contains("部分成功") || s.contains("失败") || s.contains("离线")
        || s.contains("超时") || s.contains("错误") || s.contains("跳过")
        || s.eq_ignore_ascii_case("FAIL") || s.eq_ignore_ascii_case("FAILED") {
        return Some(false);
    }
    if s.contains("成功") || s.contains("存活") || s.contains("在线")
        || s.eq_ignore_ascii_case("OK") {
        return Some(true);
    }
    None
}

// ---------- 工具清单 ----------

#[derive(Debug, Clone, Deserialize)]
pub struct Manifest {
    pub app_version: String,
    #[serde(default = "def_version")]
    pub tool_api_version: String,
    #[serde(default)]
    pub tools: Vec<Tool>,
    #[serde(default)]
    pub category_order: Vec<String>,
    #[serde(default)]
    pub load_errors: Vec<LoadError>,
}
fn def_version() -> String { "1.0".into() }

#[derive(Debug, Clone, Deserialize)]
pub struct LoadError {
    pub file: String,
    pub error: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Tool {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub version: String,
    #[serde(default)]
    pub category: String,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub api_version: String,
    #[serde(default)]
    pub params: Vec<ParamSpec>,
    #[serde(default)]
    pub result_columns: Vec<String>,
    #[serde(default)]
    pub output_tabs: Vec<String>,
    #[serde(default = "def_true")]
    pub show_kpi: bool,
    #[serde(default = "def_true")]
    pub empty_result_ok: bool,
    #[serde(default)]
    pub device_list_no_credential: bool,
    #[serde(default)]
    pub wip: bool,
    #[serde(default)]
    pub result_files_param: String,
}
fn def_true() -> bool { true }

#[derive(Debug, Clone, Deserialize)]
pub struct ParamSpec {
    pub key: String,
    #[serde(default)]
    pub label: String,
    #[serde(rename = "type", default)]
    pub kind: String,
    #[serde(default)]
    pub required: bool,
    #[serde(default)]
    pub default: Value,
    #[serde(default)]
    pub options: Vec<Value>,
    /// 参数要是挂了 options_provider（像 crc_trend 的日期、设备下拉），
    /// 我就把这个标记设上，界面看到它才去向 param_options 要实时选项。
    #[serde(default)]
    pub dynamic_options: bool,
    #[serde(default)]
    pub ext: String,
    #[serde(default)]
    pub min: Option<f64>,
    #[serde(default)]
    pub max: Option<f64>,
    #[serde(default)]
    pub placeholder: String,
    #[serde(default)]
    pub help: String,
    #[serde(default)]
    pub enabled_when: Option<Value>,
    #[serde(default = "def_one")]
    pub span: usize,
    #[serde(default)]
    pub multiline: bool,
}
fn def_one() -> usize { 1 }

impl ParamSpec {
    pub fn default_str(&self) -> String {
        match &self.default {
            Value::Null => String::new(),
            Value::String(s) => s.clone(),
            Value::Bool(b) => if *b { "true".into() } else { "false".into() },
            other => other.to_string(),
        }
    }
    pub fn options_str(&self) -> Vec<String> {
        self.options.iter().map(|v| match v {
            Value::String(s) => s.clone(),
            Value::Object(m) => m.get("label").or_else(|| m.get("value"))
                .map(|x| x.as_str().unwrap_or("").to_string()).unwrap_or_default(),
            other => other.to_string(),
        }).collect()
    }

    /// 运行前校验一个参数值，对齐原 Python 的 form_builder.validate()。
    /// 我把规则放这儿而不是界面里，好让 Linux 单测也能覆盖——之前校验逻辑
    /// 埋在 Windows-only 的 app.rs 里，根本没法自动测。
    /// 返回 Some(错误文案) 表示不通过，None 表示 OK。
    pub fn validate_value(&self, raw: &str) -> Option<String> {
        let val = raw.trim();
        if self.kind == "bool" { return None; }
        if self.required && val.is_empty() {
            return Some(format!("「{}」为必填项", self.label));
        }
        if self.kind == "int" && !val.is_empty() {
            match val.parse::<f64>() {
                Ok(n) => {
                    if let Some(min) = self.min {
                        if n < min { return Some(format!("「{}」不能小于 {}", self.label, min as i64)); }
                    }
                    if let Some(max) = self.max {
                        if n > max { return Some(format!("「{}」不能大于 {}", self.label, max as i64)); }
                    }
                }
                Err(_) => return Some(format!("「{}」必须为整数", self.label)),
            }
        }
        // 文件/清单填了却不存在，本地就拦；目录类原 Python 不校验，保持一致
        if (self.kind == "file" || self.kind == "device_list") && !val.is_empty()
            && !std::path::Path::new(val).exists() {
            return Some(format!("「{}」文件不存在：{}", self.label, val));
        }
        None
    }

    /// 我按 Python form_builder 的口径解析 enabled_when：
    /// {"控制参数key": [允许的值...]}，所有条件都满足才启用。
    /// 抽到这儿是为了能单测——之前埋在 app.rs 里，结构写错了都发现不了。
    pub fn enabled_by(&self, values: &HashMap<String, String>) -> bool {
        let cond = match &self.enabled_when { Some(c) => c, None => return true };
        let obj = match cond.as_object() { Some(o) => o, None => return true };
        for (ctrl_key, allowed) in obj {
            let cur = values.get(ctrl_key).map(|s| s.as_str()).unwrap_or("");
            let ok = match allowed {
                Value::Array(arr) => arr.iter().any(|a| {
                    let s = match a { Value::String(x) => x.clone(), other => other.to_string() };
                    s == cur
                }),
                Value::String(s) => s == cur,
                other => other.to_string() == cur,
            };
            if !ok { return false; }
        }
        true
    }
}

// ---------- 消息流：bridge stdout 一行一条 JSON ----------

/// bridge 吐出来的原始消息，就是 {"type": "...", "payload": {...}} 这个样子
#[derive(Debug, Clone, Deserialize)]
pub struct RawMessage {
    #[serde(rename = "type")]
    pub msg_type: String,
    #[serde(default)]
    pub payload: Value,
}

/// 我解析一行 JSON，空行和坏行都当 Err 扔回去，忽略还是记日志让调用方自己定。
pub fn parse_line(line: &str) -> Result<RawMessage, String> {
    let trimmed = line.trim();
    if trimmed.is_empty() { return Err("empty line".into()); }
    serde_json::from_str::<RawMessage>(trimmed).map_err(|e| e.to_string())
}

pub const CONTROL: &str = "__control__";

#[derive(Debug, Clone, Deserialize)]
pub struct ControlInfo {
    #[serde(default)]
    pub event: String,
    #[serde(default)]
    pub state: String,
    #[serde(default)]
    pub exit_code: i32,
    #[serde(default)]
    pub task_id: String,
    #[serde(default)]
    pub output_dir: String,
    #[serde(default)]
    pub stats: Stats,
    /// 工具自报的真实工作量（设备数/记录数/图表数），stats 只是结果行口径
    #[serde(default)]
    pub tool_summary: Value,
    /// 部分完成原因，非空时状态为 PARTIAL
    #[serde(default)]
    pub warnings: Vec<String>,
    #[serde(default)]
    pub chart_files: Vec<String>,
    /// 终态是否为用户取消（state=CANCELLED 时 true）
    #[serde(default)]
    pub cancelled: bool,
    /// 取消宽限到期工具未收尾、引擎强行落盘（仍是 CANCELLED 终态）
    #[serde(default)]
    pub forced_cancel: bool,
}

#[derive(Debug, Clone, Default, Deserialize)]
pub struct Stats {
    #[serde(default)] pub total: i64,
    #[serde(default)] pub success: i64,
    #[serde(default)] pub partial: i64,
    #[serde(default)] pub fail: i64,
    #[serde(default)] pub skipped: i64,
}

#[derive(Debug, Clone, Deserialize)]
pub struct LogInfo {
    #[serde(default)] pub level: String,
    #[serde(default)] pub msg: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ProgressInfo {
    #[serde(default)] pub current: i64,
    #[serde(default)] pub total: i64,
    #[serde(default)] pub item: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ResultInfo {
    #[serde(default)] pub status: String,
    #[serde(default)] pub fail_reason: String,
    #[serde(default)] pub row: Vec<Value>,
}

// ---------- error / done：这两条我以前漏了，出错界面一片死寂就是这个原因 ----------

/// 工具的全局错误（文件不存在、清单读不了那种）。以前 drain_events 不认它，
/// 用户点了运行啥也看不到，我把它补上，弹出来还写进日志。
#[derive(Debug, Clone, Deserialize)]
pub struct ErrorInfo {
    #[serde(default)] pub code: String,
    #[serde(default)] pub msg: String,
    #[serde(default)] pub detail: String,
}

/// done 消息带的 summary。control 终态里也有 stats，但 done 的 summary 更全，
/// 我留着给汇总页用，顺便在 KPI 上兜底。
#[derive(Debug, Clone, Deserialize)]
pub struct DoneInfo {
    #[serde(default)] pub summary: Value,
    #[serde(default)] pub warnings: Vec<String>,
}

// ---------- 图表数据：Python 那边从 Figure/raw 里提好送过来的 ----------

#[derive(Debug, Clone, Deserialize)]
pub struct ChartData {
    #[serde(default)] pub kind: String,          // "bar" | "line"
    #[serde(default)] pub title: String,
    #[serde(default)] pub subtitle: String, // 仪表盘风灰色副标题
    #[serde(default)] pub key: String,
    #[serde(default)] pub horizontal: bool,
    #[serde(default)] pub value_label: String,
    #[serde(default)] pub labels: Vec<String>,
    #[serde(default)] pub values: Vec<f64>,
    #[serde(default)] pub notes: Vec<String>,
    #[serde(default)] pub secondary: Vec<f64>,  // 每日 diff + 累计 的第二条线
    #[serde(default)] pub secondary_label: String,
    #[serde(default)] pub series: Vec<ChartSeries>,
    #[serde(default)] pub x_label: String,
    #[serde(default)] pub y_label: String,
    #[serde(default)] pub no_reply: Vec<String>,
    #[serde(default)] pub lines: Vec<String>,   // "notice" 型提示卡的文字行
    #[serde(default)] pub log_axis: bool,       // 排行图对数坐标（条长按 log 缩放）
    #[serde(default)] pub x_labels: Vec<String>, // 折线图 x 轴日期标签（按序号对应）
}

#[derive(Debug, Clone, Deserialize)]
pub struct ChartSeries {
    #[serde(default)] pub label: String,
    #[serde(default)] pub points: Vec<Vec<f64>>, // [[x, y], ...]
}

#[derive(Debug, Clone, Deserialize)]
pub struct ChartPayload {
    #[serde(default)] pub title: String,
    #[serde(default)] pub key: String,
    #[serde(default)] pub chartdata: Option<ChartData>,
    #[serde(default)] pub chartdata_unavailable: bool,
}

// ---------- 网段扫描的消息 ----------

#[derive(Debug, Clone, Deserialize)]
pub struct HostScanPayload {
    #[serde(default)] pub action: String,   // targets | cell | summary | deep
    #[serde(default)] pub ips: Vec<String>,
    #[serde(default)] pub ip: String,
    /// 这个字段我拿 serde_json::Value 接着：cell 消息里是 bool（活没活），summary 里是 i64（活了几个）。
    #[serde(default)] pub alive: serde_json::Value,
    #[serde(default)] pub rtt: Option<f64>,
    #[serde(default)] pub ttl: Option<i64>,
    #[serde(default)] pub name: String,
    #[serde(default)] pub total: i64,
    #[serde(default)] pub dead: i64,
    #[serde(default)] pub info: Option<DeepInfo>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct DeepInfo {
    #[serde(default)] pub ip: String,
    #[serde(default)] pub os: String,
    #[serde(default)] pub ttl: Option<i64>,
    #[serde(default)] pub hostname: String,
    #[serde(default)] pub vendor: String,
    #[serde(default)] pub sysdescr: String,
    #[serde(default)] pub ports: Vec<i64>,
    #[serde(default)] pub error: String,
    #[serde(default)] pub smb: Option<serde_json::Value>,
}

// ---------- 定时和凭证管理 ----------

#[derive(Debug, Clone, Deserialize, Default)]
pub struct DailyConfig {
    #[serde(default)] pub devices: String,
    #[serde(default)] pub archive_root: String,
    #[serde(default)] pub concurrency: i64,
    #[serde(default)] pub timeout: i64,
    #[serde(default)] pub skip_collect: bool,
    #[serde(default)] pub backup_enabled: bool,
    #[serde(default)] pub backup_root: String,
    #[serde(default)] pub daily_time: String,
    // 应用开着时每天自动跑流水线；保存时同步成 daily_pipeline 定时条目
    #[serde(default)] pub auto_enabled: bool,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ScheduleEntry {
    #[serde(default)] pub key: String,
    #[serde(default)] pub title: String,
    #[serde(default)] pub at: String,
    #[serde(default)] pub enabled: bool,
    #[serde(default)] pub status: String,
    #[serde(default)] pub next_run: String,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct ScheduleData {
    #[serde(default)] pub entries: Vec<ScheduleEntry>,
    #[serde(default)] pub running: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CredItem {
    #[serde(default)] pub name: String,
    #[serde(default)] pub username: String,
    // secret/enable 明文永不回传，只告诉界面「已设置」与否
    #[serde(default)] pub auth_type: String,
    #[serde(default)] pub remark: String,
    #[serde(default)] pub has_secret: bool,
    #[serde(default)] pub has_enable: bool,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct CredentialData {
    #[serde(default)] pub items: Vec<CredItem>,
}

impl RawMessage {
    pub fn is_control(&self) -> bool { self.msg_type == CONTROL }
    pub fn as_control(&self) -> Option<ControlInfo> {
        if !self.is_control() { return None; }
        serde_json::from_value(self.payload.clone()).ok()
    }
    pub fn as_log(&self) -> Option<LogInfo> {
        if self.msg_type != "log" { return None; }
        serde_json::from_value(self.payload.clone()).ok()
    }
    pub fn as_progress(&self) -> Option<ProgressInfo> {
        if self.msg_type != "progress" { return None; }
        serde_json::from_value(self.payload.clone()).ok()
    }
    pub fn as_result(&self) -> Option<ResultInfo> {
        if self.msg_type != "result" { return None; }
        serde_json::from_value(self.payload.clone()).ok()
    }
    pub fn as_error(&self) -> Option<ErrorInfo> {
        if self.msg_type != "error" { return None; }
        serde_json::from_value(self.payload.clone()).ok()
    }
    pub fn as_done(&self) -> Option<DoneInfo> {
        if self.msg_type != "done" { return None; }
        serde_json::from_value(self.payload.clone()).ok()
    }
    pub fn as_chart(&self) -> Option<ChartPayload> {
        if self.msg_type != "chart" { return None; }
        serde_json::from_value(self.payload.clone()).ok()
    }
    pub fn as_hostscan(&self) -> Option<HostScanPayload> {
        if self.msg_type != "hostscan" { return None; }
        serde_json::from_value(self.payload.clone()).ok()
    }
    /// 结果行里的值我一律转成字符串，数字也好布尔也好，显示时不区分。
    pub fn row_to_strings(row: &[Value]) -> Vec<String> {
        row.iter().map(|v| match v {
            Value::Null => String::new(),
            Value::String(s) => s.clone(),
            other => other.to_string(),
        }).collect()
    }
}

/// 去掉首尾成对的引号（含中文引号）。
/// 从资源管理器右键"复制为路径"粘过来是带双引号的，直接喂给 Python 会变成
/// Windows 的 os error 123「文件名、目录名或卷标语法不正确」，而用户看到的
/// 只是"目录不存在"，根本想不到是引号在作怪。
fn strip_wrapping_quotes(t: &str) -> String {
    let s = t.trim();
    let count = s.chars().count();
    if count >= 2 {
        let first = s.chars().next().unwrap();
        let last = s.chars().last().unwrap();
        let paired = matches!((first, last),
            ('"', '"') | ('\'', '\'') | ('“', '”') | ('‘', '’'));
        if paired {
            let start = first.len_utf8();
            let end = s.len() - last.len_utf8();
            if end >= start {
                return s[start..end].trim().to_string();
            }
        }
    }
    s.to_string()
}

/// 路径类的清洗：去引号、去换行、去末尾多余的分隔符（盘符根 D:\ 保留）。
pub fn clean_path(raw: &str) -> String {
    let s = strip_wrapping_quotes(raw);
    // 粘贴多行时只取第一段，别把整段多行字符串塞进参数
    let first_line = s.split(['\n', '\r']).next().unwrap_or("").trim().to_string();
    let stripped = first_line.trim_end_matches(['\\', '/']);
    if stripped.len() >= 2 && stripped.ends_with(':') {
        format!("{}\\", stripped)   // "D:" 这种盘符根补回分隔符
    } else if stripped.is_empty() {
        first_line
    } else {
        stripped.to_string()
    }
}

/// 按参数类型清洗要发给 Python 的值。
/// 路径类走 clean_path，其它只去首尾空白——文本参数里的空格可能是用户故意填的。
pub fn clean_param(kind: &str, raw: &str) -> String {
    match kind {
        "file" | "dir" | "device_list" => clean_path(raw),
        _ => raw.trim().to_string(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const DEMO_MANIFEST: &str = r#"{
        "app_version":"2.0","tool_api_version":"1.0",
        "category_order":["示例","检测类"],"load_errors":[],
        "tools":[{
            "id":"demo_scan","name":"演示：批量模拟采集","version":"1.0.0",
            "category":"示例","description":"验证框架闭环","api_version":"1.0",
            "params":[
              {"key":"count","label":"模拟设备数","type":"int","required":false,
               "default":20,"options":[],"ext":"","min":1,"max":200,
               "placeholder":"","help":"生成虚拟设备数量","enabled_when":null,
               "span":1,"multiline":false},
              {"key":"mode","label":"模式","type":"choice","required":true,
               "default":"a","options":["a","b"],"ext":"","min":null,"max":null,
               "placeholder":"","help":"","enabled_when":{"key":"count","op":">","value":0},
               "span":2,"multiline":false}
            ],
            "result_columns":["IP","设备名","状态"],
            "output_tabs":["result","log","summary"],
            "show_kpi":true,"empty_result_ok":false,
            "device_list_no_credential":false,"wip":false,"result_files_param":""
        }]
    }"#;

    #[test]
    fn parse_manifest_all_fields() {
        let m: Manifest = serde_json::from_str(DEMO_MANIFEST).unwrap();
        assert_eq!(m.tools.len(), 1);
        let t = &m.tools[0];
        assert_eq!(t.id, "demo_scan");
        assert_eq!(t.params.len(), 2);
        assert_eq!(t.params[0].kind, "int");
        assert_eq!(t.params[0].default_str(), "20");
        assert_eq!(t.params[0].min, Some(1.0));
        assert_eq!(t.params[1].options_str(), vec!["a", "b"]);
        // 老清单里没这个字段，缺省我当 false，免得旧版本解析不了
        assert!(!t.params[0].dynamic_options);
        assert!(!t.params[1].dynamic_options);
        // 带 dynamic_options 标记的，界面要拿它去调 param_options（U5）
        let m2 = serde_json::from_str::<Manifest>(
            r#"{"app_version":"1","tool_api_version":"1.0","tools":[{
                "id":"crc_trend","name":"CRC","version":"1","category":"c",
                "params":[{"key":"date","label":"日期","type":"choice","default":"",
                           "options":[],"dynamic_options":true}],
                "result_columns":[],"output_tabs":[]}],"category_order":["c"],"load_errors":[]}"#)
            .unwrap();
        let t2 = &m2.tools[0];
        assert!(t2.params[0].dynamic_options);
        assert!(t2.params[0].options_str().is_empty());
        assert!(t.params[1].enabled_when.is_some());
        assert_eq!(t.params[1].span, 2);
        assert_eq!(t.output_tabs, vec!["result", "log", "summary"]);
        assert_eq!(t.result_columns.len(), 3);
        assert!(!t.empty_result_ok);
    }

    #[test]
    fn parse_message_variants() {
        let log = parse_line(r#"{"type":"log","payload":{"level":"INFO","msg":"任务开始"}}"#).unwrap();
        assert_eq!(log.as_log().unwrap().msg, "任务开始");

        let prog = parse_line(r#"{"type":"progress","payload":{"current":1,"total":6,"item":"10.0.0.1"}}"#).unwrap();
        let p = prog.as_progress().unwrap();
        assert_eq!((p.current, p.total), (1, 6));

        let res = parse_line(r#"{"type":"result","payload":{"status":"OK","fail_reason":"","row":["10.0.0.1","demo-01",160,""]}}"#).unwrap();
        let r = res.as_result().unwrap();
        let cells = RawMessage::row_to_strings(&r.row);
        assert_eq!(cells, vec!["10.0.0.1", "demo-01", "160", ""]);

        let ctrl = parse_line(r#"{"type":"__control__","payload":{"event":"finished","state":"PARTIAL","exit_code":2,"task_id":"abc","output_dir":"/tmp/x","stats":{"total":6,"success":3,"partial":0,"fail":3,"skipped":0}}}"#).unwrap();
        let c = ctrl.as_control().unwrap();
        assert_eq!(c.state, "PARTIAL");
        assert_eq!(c.exit_code, 2);
        assert_eq!(c.stats.fail, 3);
    }

    #[test]
    fn chart_unserializable_marker_does_not_break_parse() {
        let msg = parse_line(r#"{"type":"chart","payload":{"title":"趋势","figure":{"__unserializable__":"matplotlib.figure.Figure"}}}"#).unwrap();
        assert_eq!(msg.msg_type, "chart");
        assert!(msg.payload.get("figure").unwrap().get("__unserializable__").is_some());
    }

    #[test]
    fn ascii_escaped_protocol_line_round_trips_chinese() {
        // 协议线走的是 ensure_ascii 转义（当初为修 Windows 的 GBK 乱码），\uXXXX 得还原回中文
        let line = r#"{"type":"log","payload":{"level":"INFO","msg":"任务开始：演示"}}"#;
        let escaped = line.replace("任务开始：演示", "\\u4efb\\u52a1\\u5f00\\u59cb\\uff1a\\u6f14\\u793a");
        assert!(escaped.is_ascii(), "协议线应为纯 ASCII");
        let msg = parse_line(&escaped).unwrap();
        assert_eq!(msg.payload.get("msg").unwrap().as_str().unwrap(), "任务开始：演示");
    }

    #[test]
    fn bad_lines_are_errors() {
        assert!(parse_line("").is_err());
        assert!(parse_line("not json").is_err());
    }

    #[test]
    fn validate_value_required_int_and_file() {
        // 必填空值要拦住——用户点了运行没反应，很多时候就是必填项空着
        let required: ParamSpec = serde_json::from_str(
            r#"{"key":"devices","label":"设备清单","type":"device_list","required":true}"#).unwrap();
        assert!(required.validate_value("").unwrap().contains("必填"));
        assert!(required.validate_value("/no/such/file.xlsx").unwrap().contains("不存在"));
        assert!(required.validate_value("/etc/hosts").is_none());

        let intp: ParamSpec = serde_json::from_str(
            r#"{"key":"n","label":"并发数","type":"int","min":1,"max":50,"required":false}"#).unwrap();
        assert!(intp.validate_value("").is_none(), "非必填整数留空放行");
        assert!(intp.validate_value("abc").unwrap().contains("整数"));
        assert!(intp.validate_value("0").unwrap().contains("不能小于"));
        assert!(intp.validate_value("99").unwrap().contains("不能大于"));
        assert!(intp.validate_value("10").is_none());

        let boolp: ParamSpec = serde_json::from_str(
            r#"{"key":"b","label":"开关","type":"bool","required":true,"default":false}"#).unwrap();
        assert!(boolp.validate_value("false").is_none(), "bool 不参与必填校验");
    }

    #[test]
    fn enabled_when_matches_python_rule() {
        // ping_check 的真实结构：{"target_mode": ["单主机"]}。这里锁住联动口径。
        let single: ParamSpec = serde_json::from_str(
            r#"{"key":"single_target","label":"主机或IP","type":"text",
                "enabled_when":{"target_mode":["单主机"]}}"#).unwrap();
        let multi: ParamSpec = serde_json::from_str(
            r#"{"key":"multi_targets","label":"主机列表","type":"text",
                "enabled_when":{"target_mode":["多主机"]}}"#).unwrap();

        let mut vals = HashMap::new();
        vals.insert("target_mode".into(), "单主机".into());
        assert!(single.enabled_by(&vals), "单主机模式下主机输入框应启用");
        assert!(!multi.enabled_by(&vals), "单主机模式下多主机列表应置灰");

        vals.insert("target_mode".into(), "多主机".into());
        assert!(!single.enabled_by(&vals), "多主机模式下单主机输入框应置灰");
        assert!(multi.enabled_by(&vals), "多主机模式下主机列表应启用");

        // 多个条件同时成立才启用
        let two: ParamSpec = serde_json::from_str(
            r#"{"key":"x","label":"X","type":"text",
                "enabled_when":{"a":["1","2"],"b":["yes"]}}"#).unwrap();
        let mut v2 = HashMap::new();
        v2.insert("a".into(), "2".into());
        v2.insert("b".into(), "yes".into());
        assert!(two.enabled_by(&v2));
        v2.insert("b".into(), "no".into());
        assert!(!two.enabled_by(&v2));
    }

    #[test]
    fn parse_error_and_done_messages() {
        // 这两种消息以前被界面整个吞掉，用户点了运行啥也看不到，我加测试锁住
        let err = parse_line(r#"{"type":"error","payload":{"code":"BATCH_ERROR","msg":"任务执行失败：文件不存在","detail":"FileNotFoundError: x"}}"#).unwrap();
        let e = err.as_error().unwrap();
        assert_eq!(e.code, "BATCH_ERROR");
        assert!(e.msg.contains("文件不存在"));
        assert_eq!(e.detail, "FileNotFoundError: x");

        let done = parse_line(r#"{"type":"done","payload":{"summary":{"total":8,"success":6,"fail":2}}}"#).unwrap();
        assert!(done.as_error().is_none(), "done 不能被当成 error");
        let d = done.as_done().unwrap();
        assert_eq!(d.summary["total"], 8);
        assert_eq!(d.summary["success"], 6);
        assert_eq!(d.summary["fail"], 2);
    }

    #[test]
    fn parse_hostscan_messages() {
        let targets = parse_line(r#"{"type":"hostscan","payload":{"action":"targets","ips":["10.0.0.1","10.0.0.2"]}}"#).unwrap();
        let h = targets.as_hostscan().unwrap();
        assert_eq!(h.action, "targets");
        assert_eq!(h.ips.len(), 2);

        let cell = parse_line(r#"{"type":"hostscan","payload":{"action":"cell","ip":"10.0.0.1","alive":true,"rtt":12.3,"ttl":64,"name":"SW-01"}}"#).unwrap();
        let h = cell.as_hostscan().unwrap();
        assert_eq!(h.action, "cell");
        assert_eq!(h.alive.as_bool(), Some(true));

        let summary = parse_line(r#"{"type":"hostscan","payload":{"action":"summary","alive":5,"dead":3,"total":8}}"#).unwrap();
        let h = summary.as_hostscan().unwrap();
        assert_eq!(h.alive.as_i64(), Some(5));
        assert_eq!(h.total, 8);

        let deep = parse_line(r#"{"type":"hostscan","payload":{"action":"deep","ip":"10.0.0.1","info":{"ip":"10.0.0.1","os":"Linux","ports":[22,80],"hostname":"sw1","vendor":""}}}"#).unwrap();
        let h = deep.as_hostscan().unwrap();
        let info = h.info.unwrap();
        assert_eq!(info.os, "Linux");
        assert_eq!(info.ports, vec![22, 80]);
    }

    #[test]
    fn parse_chartdata_bar_and_line() {
        // bridge 送来的 chart 消息，payload 里是 title/key/chartdata，Figure 它带不过来
        let bar = parse_line(r#"{"type":"chart","payload":{"title":"全局排行","key":"",
            "chartdata":{"kind":"bar","title":"全局排行","horizontal":true,
            "value_label":"CRC差值","labels":["GE0/1","GE0/2"],"values":[6576999,3409],
            "notes":["SW-01","SW-02"]}}}"#).unwrap();
        let cd = bar.as_chart().unwrap().chartdata.unwrap();
        assert_eq!(cd.kind, "bar");
        assert!(cd.horizontal);
        assert_eq!(cd.labels, vec!["GE0/1", "GE0/2"]);
        assert_eq!(cd.values[0], 6576999.0);

        let line = parse_line(r#"{"type":"chart","payload":{"title":"延迟走势","key":"ping_latency",
            "chartdata":{"kind":"line","title":"延迟走势","key":"ping_latency",
            "series":[{"label":"10.0.0.1","points":[[1.0,12.3],[2.0,15.1]]}],
            "no_reply":["10.0.0.3"],"x_label":"序号","y_label":"RTT(ms)"}}}"#).unwrap();
        let cd2 = line.as_chart().unwrap().chartdata.unwrap();
        assert_eq!(cd2.kind, "line");
        assert_eq!(cd2.key, "ping_latency");
        assert_eq!(cd2.series[0].points.len(), 2);
        assert_eq!(cd2.no_reply, vec!["10.0.0.3"]);
    }

    #[test]
    fn clean_path_strips_resource_manager_quotes() {
        // 资源管理器"复制为路径"的原样：带双引号，Python 那边就是 os error 123
        assert_eq!(clean_path(r#""D:\test\CRC_OUT_2026-12-13""#), r"D:\test\CRC_OUT_2026-12-13");
        assert_eq!(clean_path("  \"D:\\test\\a b\"  "), r"D:\test\a b");
        assert_eq!(clean_path("‘C:\\x’"), r"C:\x");
    }

    #[test]
    fn clean_path_keeps_drive_root_and_drops_trailing_sep() {
        assert_eq!(clean_path("D:\\"), "D:\\");
        assert_eq!(clean_path("D:/"), "D:\\");
        assert_eq!(clean_path("D:\\test\\sub\\"), r"D:\test\sub");
        assert_eq!(clean_path(""), "");
    }

    #[test]
    fn clean_path_takes_first_line_of_multiline_paste() {
        assert_eq!(clean_path("D:\\a\r\nD:\\b"), r"D:\a");
    }

    #[test]
    fn clean_param_only_touches_path_kinds() {
        assert_eq!(clean_param("text", "  hello world  "), "hello world");
        assert_eq!(clean_param("dir", "\"D:\\out\""), r"D:\out");
        // 文本参数中间的空格不能被吃掉
        assert_eq!(clean_param("text", "a  b"), "a  b");
    }
}

/// 非负量图表坐标范围 (min, max)：下限钉 0。include_y(0) 只保证 0 在范围内，
/// egui_plot 自动定界仍拖出 -100 负刻度（Ping 延迟图实测），须显式 set_plot_bounds。
pub fn nonneg_bounds(max_x: f64, max_y: f64) -> ([f64; 2], [f64; 2]) {
    let mx = if max_x > 0.0 { max_x * 1.02 } else { 1.0 };
    let my = if max_y > 0.0 { max_y * 1.1 } else { 1.0 };
    ([0.0, 0.0], [mx, my])
}

#[cfg(test)]
mod bounds_tests {
    use super::{cmp_cells, nonneg_bounds, status_class};
    #[test]
    fn ping_latency_axis_never_negative() {
        let (mn, mx) = nonneg_bounds(3.0, 110.0);
        assert_eq!(mn, [0.0, 0.0]);
        assert!(mx[1] >= 110.0);
    }
    #[test]
    fn empty_bounds_sane() {
        let (mn, mx) = nonneg_bounds(0.0, 0.0);
        assert_eq!(mn, [0.0, 0.0]);
        assert!(mx[0] > 0.0 && mx[1] > 0.0);
    }
    #[test]
    fn cmp_cells_numeric_ip_and_empty() {
        use std::cmp::Ordering::*;
        assert_eq!(cmp_cells("9", "10"), Less);
        assert_eq!(cmp_cells("1,234", "999"), Greater);
        assert_eq!(cmp_cells("5%", "12%"), Less);
        assert_eq!(cmp_cells("3ms", "20ms"), Less);
        assert_eq!(cmp_cells("192.168.1.2", "192.168.1.10"), Less);
        assert_eq!(cmp_cells("10.0.0.1", "9.0.0.1"), Greater);
        assert_eq!(cmp_cells("", "x"), Greater);
        assert_eq!(cmp_cells("abc", "abd"), Less);
    }

    #[test]
    fn status_class_partial_and_skipped() {
        assert_eq!(status_class("成功"), Some(true));
        assert_eq!(status_class("存活"), Some(true));
        assert_eq!(status_class("部分成功"), Some(false));
        assert_eq!(status_class("已跳过"), Some(false));
        assert_eq!(status_class("失败"), Some(false));
        assert_eq!(status_class("处理中"), None);
    }
    #[test]
    fn cmp_cells_total_order_mixed() {
        use std::cmp::Ordering::*;
        // 数值桶在文本桶前，不成环
        assert_eq!(cmp_cells("9", "2a"), Less);
        assert_eq!(cmp_cells("2a", "10"), Greater);
        assert_eq!(cmp_cells("NaN", "1"), Greater);
    }

}
