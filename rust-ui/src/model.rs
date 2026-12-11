//! 数据模型与协议解析。
//! 严格对应 Python 侧 `--list-tools-json` 与 `--bridge` 输出（见 core/bridge.py）。
//! 目标 Rust 1.77.2 / Win7：不用 1.78+ 特性。
use serde::Deserialize;
use serde_json::Value;

// ---------- Manifest（工具清单）----------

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
}

// ---------- 消息流（bridge stdout 逐行 JSON）----------

/// bridge 输出的原始消息：{"type": "...", "payload": {...}}
#[derive(Debug, Clone, Deserialize)]
pub struct RawMessage {
    #[serde(rename = "type")]
    pub msg_type: String,
    #[serde(default)]
    pub payload: Value,
}

/// 解析一行 JSON。空行/非法行返回 Err，调用方决定忽略还是记日志。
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
    /// 结果行转字符串（数字/布尔/字符串统一展示）。
    pub fn row_to_strings(row: &[Value]) -> Vec<String> {
        row.iter().map(|v| match v {
            Value::Null => String::new(),
            Value::String(s) => s.clone(),
            other => other.to_string(),
        }).collect()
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
    fn bad_lines_are_errors() {
        assert!(parse_line("").is_err());
        assert!(parse_line("not json").is_err());
    }
}
