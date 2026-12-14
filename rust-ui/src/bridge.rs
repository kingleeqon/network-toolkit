//! bridge 子进程驱动：spawn Python `--bridge`，异步逐行读 stdout 解析消息，
//! 通过 mpsc 推给 UI 线程；stdin 写 cancel 指令；进程退出回收。
//! 目标 Rust 1.77.2 / Win7：只用 std，不依赖 unix-only API。
use crate::model::{parse_line, Manifest, RawMessage};
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{self, Receiver, Sender};

#[cfg(windows)]
use std::os::windows::process::CommandExt;
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// 同步加载工具清单：运行 `python main.py --list-tools-json`，解析 stdout JSON。
/// 工具表不写死在 Rust，保住 Python 侧「丢 .py 即接入」的特性。
pub fn load_manifest(python_path: &str, app_dir: &str) -> Result<Manifest, String> {
    #[cfg(windows)]
    let mut cmd = {
        let mut c = Command::new(python_path);
        c.creation_flags(CREATE_NO_WINDOW);
        c
    };
    #[cfg(not(windows))]
    let mut cmd = Command::new(python_path);

    cmd.env("PYTHONIOENCODING", "utf-8"); // Windows 默认 GBK 会毁掉协议 UTF-8
    let output = cmd
        .arg("-u")
        .arg(std::path::Path::new(app_dir).join("main.py"))
        .arg("--list-tools-json")
        .current_dir(app_dir)
        .stderr(Stdio::null())
        .output()
        .map_err(|e| format!("无法执行清单导出: {}", e))?;
    if !output.status.success() {
        return Err(format!("清单导出退出码: {:?}", output.status.code()));
    }
    let text = String::from_utf8_lossy(&output.stdout);
    serde_json::from_str::<Manifest>(text.trim()).map_err(|e| format!("清单 JSON 解析失败: {}", e))
}

/// UI 线程从 channel 收到的事件。
#[derive(Debug)]
pub enum BridgeEvent {
    Message(RawMessage),
    /// 进程正常结束，携带退出码（0/1/2）。
    Exited(i32),
    /// 协议流中的坏行（忽略但上报，便于排查），不影响主流程。
    BadLine(String),
    /// 读取 stdout 失败。
    IoError(String),
}

/// 公共：起一个线程逐行读 child stdout 解析消息，结束后 wait 回收，推到 channel。
fn spawn_stdout_reader(
    mut child: Child,
    stdout: std::process::ChildStdout,
    tx: Sender<BridgeEvent>,
) {
    std::thread::spawn(move || {
        let mut reader = BufReader::new(stdout);
        let mut line = String::new();
        loop {
            line.clear();
            match reader.read_line(&mut line) {
                Ok(0) => break,
                Ok(_) => match parse_line(&line) {
                    Ok(msg) => { let _ = tx.send(BridgeEvent::Message(msg)); }
                    Err(_) if line.trim().is_empty() => {}
                    Err(e) => { let _ = tx.send(BridgeEvent::BadLine(format!("{} | {}", e, line.trim()))); }
                },
                Err(e) => { let _ = tx.send(BridgeEvent::IoError(e.to_string())); break; }
            }
        }
        let code = child.wait().map(|s| s.code().unwrap_or(-1)).unwrap_or(-1);
        let _ = tx.send(BridgeEvent::Exited(code));
    });
}

/// 同步调用管理类桥接命令，返回 __action_result__ 的 data（JSON 字符串）。
/// 用于定时/凭证等快速命令：UI 需要立即拿到结果，不适合异步流。
pub fn call_action(
    python_path: &str,
    app_dir: &str,
    action: &str,
    params: &[(String, String)],
) -> Result<serde_json::Value, String> {
    let rx = run_action(python_path, app_dir, action, params)?;
    let deadline = std::time::Instant::now() + std::time::Duration::from_secs(30);
    let mut result: Option<serde_json::Value> = None;
    while std::time::Instant::now() < deadline {
        match rx.recv_timeout(std::time::Duration::from_millis(100)) {
            Ok(BridgeEvent::Message(m)) => {
                if m.msg_type == "__action_result__" {
                    let payload = m.payload;
                    let ok = payload.get("ok").and_then(|v| v.as_bool()).unwrap_or(false);
                    if !ok {
                        let err = payload.get("error").and_then(|v| v.as_str()).unwrap_or("未知错误");
                        return Err(err.to_string());
                    }
                    result = Some(payload.get("data").cloned().unwrap_or(serde_json::Value::Null));
                }
            }
            Ok(BridgeEvent::Exited(_)) => break,
            Ok(_) => {}
            Err(std::sync::mpsc::RecvTimeoutError::Timeout) => continue,
            Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => break,
        }
    }
    result.ok_or_else(|| "未收到 action_result".to_string())
}

/// 一次性桥接命令（如 deep_scan）：`python main.py --bridge-action <action> k=v ...`
/// 返回 receiver，调用方在 UI 帧里非阻塞 drain，直到收到 Exited。
pub fn run_action(
    python_path: &str,
    app_dir: &str,
    action: &str,
    params: &[(String, String)],
) -> Result<Receiver<BridgeEvent>, String> {
    let mut cmd = Command::new(python_path);
    cmd.arg("-u")
        .arg(std::path::Path::new(app_dir).join("main.py"))
        .arg("--bridge-action")
        .arg(action);
    for (k, v) in params {
        cmd.arg(format!("{}={}", k, v));
    }
    cmd.env("PYTHONIOENCODING", "utf-8");
    cmd.current_dir(app_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let mut child = cmd.spawn().map_err(|e| format!("无法启动桥接命令: {}", e))?;
    let stdout = child.stdout.take().ok_or("桥接命令无 stdout")?;
    let (tx, rx): (Sender<BridgeEvent>, Receiver<BridgeEvent>) = mpsc::channel();
    spawn_stdout_reader(child, stdout, tx);
    Ok(rx)
}

/// 运行中的一个 bridge 会话句柄。
pub struct BridgeSession {
    stdin: Option<ChildStdin>,
    rx: Receiver<BridgeEvent>,
}

impl BridgeSession {
    /// 启动 `python <app_dir>/main.py --bridge <tool_id> k=v ...`
    /// python_path: Python 解释器（打包时为便携版 python.exe）
    /// app_dir: main.py 所在目录
    pub fn spawn(
        python_path: &str,
        app_dir: &str,
        tool_id: &str,
        params: &[(String, String)],
    ) -> Result<Self, String> {
        let mut cmd = Command::new(python_path);
        cmd.arg("-u") // 无缓冲 stdout，保证逐行即时到达
            .arg(std::path::Path::new(app_dir).join("main.py"))
            .arg("--bridge")
            .arg(tool_id);
        for (k, v) in params {
            cmd.arg(format!("{}={}", k, v));
        }
        cmd.env("PYTHONIOENCODING", "utf-8");
        cmd.current_dir(app_dir)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null()); // 日志走 stderr，UI 不需要；排错可改为文件
        #[cfg(windows)]
        cmd.creation_flags(CREATE_NO_WINDOW); // Win7 不弹控制台黑框

        let mut child: Child = cmd.spawn().map_err(|e| {
            format!("无法启动 Python 进程({:?}): {}", python_path, e)
        })?;
        let stdin = child.stdin.take();
        let stdout = child.stdout.take().ok_or("bridge 子进程无 stdout")?;
        let (tx, rx): (Sender<BridgeEvent>, Receiver<BridgeEvent>) = mpsc::channel();
        spawn_stdout_reader(child, stdout, tx);
        Ok(Self { stdin, rx })
    }

    /// 非阻塞拉取当前已到达的事件。
    pub fn try_recv(&self) -> Vec<BridgeEvent> {
        let mut out = Vec::new();
        while let Ok(ev) = self.rx.try_recv() { out.push(ev); }
        out
    }

    /// 向子进程下发取消指令。
    pub fn cancel(&mut self) -> Result<(), String> {
        if let Some(fd) = self.stdin.as_mut() {
            fd.write_all(b"{\"cmd\":\"cancel\"}\n").map_err(|e| e.to_string())?;
            fd.flush().map_err(|e| e.to_string())?;
            Ok(())
        } else {
            Err("stdin 不可用".into())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cancel_command_is_valid_json() {
        let bytes = b"{\"cmd\":\"cancel\"}\n";
        let v: serde_json::Value = serde_json::from_slice(&bytes[..bytes.len()-1]).unwrap();
        assert_eq!(v["cmd"], "cancel");
    }

    /// 端到端：真实启动 Python bridge 跑 demo_scan，校验消息流与终态。
    /// 需要环境有 python3 且工作目录指向仓库根；CI/本地手动运行，默认 ignore
    /// 以避免 cargo test 在纯 UI 环境依赖外部解释器。
    #[test]
    #[ignore]
    fn e2e_demo_scan_via_bridge() {
        let app_dir = std::env::var("NT_APP_DIR").unwrap_or_else(|_| "..".into());
        let py = std::env::var("NT_PYTHON").unwrap_or_else(|_| "python3".into());
        let params = vec![
            ("count".to_string(), "8".to_string()),
            ("concurrency".to_string(), "4".to_string()),
            ("fail_rate".to_string(), "50".to_string()),
        ];
        let session = BridgeSession::spawn(&py, &app_dir, "demo_scan", &params).unwrap();
        let mut results = 0usize;
        let mut control = None;
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(30);
        while std::time::Instant::now() < deadline {
            for ev in session.try_recv() {
                match ev {
                    BridgeEvent::Message(m) => {
                        if m.msg_type == "result" { results += 1; }
                        if m.is_control() { control = m.as_control(); }
                    }
                    BridgeEvent::Exited(_) => {}
                    _ => {}
                }
            }
            if control.is_some() { break; }
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        let c = control.expect("未收到终态控制消息");
        assert_eq!(results, 8, "应有 8 条结果");
        assert_eq!(c.stats.total, 8);
        assert!(c.state == "PARTIAL" || c.state == "SUCCEEDED");
    }
}
