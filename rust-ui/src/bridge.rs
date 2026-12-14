//! 这层是我用来驱动 Python 子进程的：把 `--bridge` 拉起来，开个线程逐行读 stdout 解消息，
//! 再通过 mpsc 递给界面线程；要停就往 stdin 写 cancel；进程退了把它回收掉。
//! 目标是 Rust 1.77.2 跑 Win7，所以我只用了标准库，没碰任何只在 unix 上才有的接口。
use crate::model::{parse_line, Manifest, RawMessage};
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{self, Receiver, Sender};

#[cfg(windows)]
use std::os::windows::process::CommandExt;
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// 我同步跑一次 `python main.py --list-tools-json`，把 stdout 的 JSON 解析成工具清单。
/// 工具表我没写死在 Rust 里，这样 Python 那边丢个 .py 文件进来就自动接入，这个特性我得留着。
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

/// 界面线程从 channel 里捞到的事件。
#[derive(Debug)]
pub enum BridgeEvent {
    Message(RawMessage),
    /// 进程正常收场，带着退出码（0/1/2）回来。
    Exited(i32),
    /// 协议流里读到的坏行，我忽略掉但照样报上去，好排查，不耽误主流程。
    BadLine(String),
    /// 读 stdout 读崩了。
    IoError(String),
}

/// 公共的那套我拎出来了：起个线程逐行读子进程的 stdout 解消息，完了 wait 回收，再推进 channel。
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

/// 我同步调一次管理类的桥接命令，把 __action_result__ 里的 data（JSON 串）拿回来。
/// 定时、凭证这种一下子就能出结果的活儿用它，界面要立刻看到值，走异步流不合适。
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

/// 一次性的桥接命令（比如 deep_scan）：`python main.py --bridge-action <action> k=v ...`
/// 我返回一个 receiver，调用方在界面帧里非阻塞地抽，抽到 Exited 为止。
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

/// 一个正在跑的 bridge 会话，我拿这个句柄管它。
pub struct BridgeSession {
    stdin: Option<ChildStdin>,
    rx: Receiver<BridgeEvent>,
}

impl BridgeSession {
    /// 我把 `python <app_dir>/main.py --bridge <tool_id> k=v ...` 拉起来
    /// python_path 是解释器路径（打包时换成便携版 python.exe）
    /// app_dir 就是 main.py 待的那个目录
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

    /// 非阻塞地把当前已经到的事件捞出来。
    pub fn try_recv(&self) -> Vec<BridgeEvent> {
        let mut out = Vec::new();
        while let Ok(ev) = self.rx.try_recv() { out.push(ev); }
        out
    }

    /// 给子进程下发一条取消指令。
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

    /// 这个我做了端到端：真把 Python bridge 拉起来跑一遍 demo_scan，验消息流和终态。
    /// 它要求机器上有 python3、工作目录还得指到仓库根，所以默认 ignore，
    /// 只在我手动或 CI 上跑，免得纯界面环境里 cargo test 还去依赖外部解释器。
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
