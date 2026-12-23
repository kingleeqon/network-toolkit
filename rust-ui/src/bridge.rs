//! 这层是我用来驱动 Python 子进程的：把 `--bridge` 拉起来，开个线程逐行读 stdout 解消息，
//! 再通过 mpsc 递给界面线程；要停就创建取消文件（stdin 参数写完必须关，见 spawn），
//! Python 受理后回 cancelling 确认、优雅收尾到 CANCELLED 终态；进程退了把它回收掉。
//! 目标是 Rust 1.77.2 跑 Win7，所以我只用了标准库，没碰任何只在 unix 上才有的接口。
use crate::model::{parse_line, Manifest, RawMessage};
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc::{self, Receiver, Sender}, Arc};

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
    cmd.env("PYTHONUTF8", "1");
    // U4：同步等清单必须有超时，Python 环境坏时不能把界面卡死；
    // stderr 落文件，失败时把尾巴带进错误信息（以前丢弃，只剩退出码）
    let err_path = stderr_log_path(app_dir, "manifest");
    let err_stdio = match err_path.as_ref().and_then(|p| std::fs::File::create(p).ok()) {
        Some(f) => Stdio::from(f),
        None => Stdio::null(),
    };
    let mut child = cmd
        .arg("-u")
        .arg(std::path::Path::new(app_dir).join("main.py"))
        .arg("--list-tools-json")
        .current_dir(app_dir)
        .stdout(Stdio::piped())
        .stderr(err_stdio)
        .spawn()
        .map_err(|e| format!("无法执行清单导出: {}", e))?;
    // stdout 用线程读：清单 JSON 超过管道缓冲时子进程会写阻塞，
    // 主线程光轮询 try_wait 会假死到超时
    let stdout_thread = child.stdout.take().map(|mut out| {
        std::thread::spawn(move || {
            use std::io::Read;
            let mut buf = Vec::new();
            let _ = out.read_to_end(&mut buf);
            buf
        })
    });
    let deadline = std::time::Instant::now() + std::time::Duration::from_secs(30);
    let status = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st,
            Ok(None) => {
                if std::time::Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err("清单导出超时（30 秒），已终止子进程；                                请检查 Python 环境".to_string());
                }
                std::thread::sleep(std::time::Duration::from_millis(50));
            }
            Err(e) => return Err(format!("清单导出等待失败: {}", e)),
        }
    };
    let stdout_buf = stdout_thread
        .and_then(|t| t.join().ok()).unwrap_or_default();
    if !status.success() {
        let tail = err_path.as_ref().map(|p| tail_of(p, 2048)).unwrap_or_default();
        return Err(format!("清单导出退出码: {:?} {}", status.code(), tail.trim()));
    }
    let text = String::from_utf8_lossy(&stdout_buf);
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
    /// Python 的 stderr 原文（进程退出后我读文件尾巴塞进来）。
    /// 以前这里是 Stdio::null()，Windows 上一崩全无声，用户只看到"没结果"。
    Stderr(String),
}

/// 我把子进程的 stderr 落到 `output/_ui/stderr_<tag>_<时间>.log`。
/// 拿不到目录或建不了文件就退回 null，绝不因为排障影响主流程。
fn stderr_log_path(app_dir: &str, tag: &str) -> Option<std::path::PathBuf> {
    let dir = std::path::Path::new(app_dir).join("output").join("_ui");
    std::fs::create_dir_all(&dir).ok()?;
    prune_stderr_logs(&dir);
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    // tag 里可能有路径分隔符等，我统一换成下划线，免得文件名非法
    let safe: String = tag.chars()
        .map(|c| if c.is_alphanumeric() || c == '_' || c == '-' { c } else { '_' })
        .collect();
    Some(dir.join(format!("stderr_{}_{}.log", safe, stamp)))
}

/// 取消优雅收尾宽限（秒）：点取消后先等 Python 确认并收尾到 CANCELLED，
/// 超过这个时间进程还没退才强杀进程树兜底。以前是 5 秒直接强杀，
/// summary/result 都来不及落盘。环境变量 NTK_CANCEL_GRACE_SECS 可调
/// （自测用小值），钳在 2..=600。
pub const CANCEL_GRACE_SECS: u64 = 60;

fn cancel_grace() -> std::time::Duration {
    let secs = std::env::var("NTK_CANCEL_GRACE_SECS").ok()
        .and_then(|v| v.trim().parse::<u64>().ok())
        .map(|v| v.clamp(2, 600))
        .unwrap_or(CANCEL_GRACE_SECS);
    std::time::Duration::from_secs(secs)
}

/// 本次运行专属的取消文件路径 `output/_ui/cancel_<工具>_<时间>_<pid>.flag`。
/// 路径经环境变量 NTK_CANCEL_FILE 传给 Python，点取消时我创建该文件，
/// Python 轮询到就受理。唯一名避免上一轮残留文件误杀新任务；
/// 建不了目录返回 None（取消退化为宽限后强杀，界面会明说）。
fn cancel_file_path(app_dir: &str, tool_id: &str) -> Option<std::path::PathBuf> {
    let dir = std::path::Path::new(app_dir).join("output").join("_ui");
    std::fs::create_dir_all(&dir).ok()?;
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    let safe: String = tool_id.chars()
        .map(|c| if c.is_alphanumeric() || c == '_' || c == '-' { c } else { '_' })
        .collect();
    let path = dir.join(format!("cancel_{}_{}_{}.flag", safe, stamp, std::process::id()));
    let _ = std::fs::remove_file(&path); // 同毫秒同 pid 重跑的残留先清掉
    Some(path)
}

/// 把取消请求落成文件。内容只作留痕，Python 只看文件是否存在。
fn write_cancel_file(path: &std::path::Path) -> Result<(), String> {
    std::fs::write(path, b"cancel\n").map_err(|e| format!("写入取消文件失败: {}", e))
}

/// stderr 日志只增不减会把 output/_ui 堆满（U4）：保留最近 50 个、
/// 删除 7 天前的。失败静默，不影响主流程。
fn prune_stderr_logs(dir: &std::path::Path) {
    let mut files: Vec<(std::time::SystemTime, std::path::PathBuf)> = Vec::new();
    if let Ok(rd) = std::fs::read_dir(dir) {
        for e in rd.flatten() {
            let p = e.path();
            let name = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
            if name.starts_with("stderr_") && name.ends_with(".log") {
                let mtime = e.metadata().and_then(|m| m.modified())
                    .unwrap_or(std::time::UNIX_EPOCH);
                files.push((mtime, p));
            }
        }
    }
    files.sort_by(|a, b| b.0.cmp(&a.0));
    let cutoff = std::time::SystemTime::now()
        - std::time::Duration::from_secs(7 * 24 * 3600);
    for (i, (mtime, p)) in files.into_iter().enumerate() {
        if i >= 50 || mtime < cutoff {
            let _ = std::fs::remove_file(p);
        }
    }
}

/// 读文件尾部（最多 max_bytes），给界面显示异常栈最后一段。
fn tail_of(path: &std::path::Path, max_bytes: u64) -> String {
    use std::io::{Read, Seek, SeekFrom};
    let mut f = match std::fs::File::open(path) { Ok(f) => f, Err(_) => return String::new() };
    let len = f.metadata().map(|m| m.len()).unwrap_or(0);
    if len == 0 { return String::new(); }
    let start = if len > max_bytes { len - max_bytes } else { 0 };
    if f.seek(SeekFrom::Start(start)).is_err() { return String::new(); }
    let mut buf = Vec::new();
    if f.read_to_end(&mut buf).is_err() { return String::new(); }
    String::from_utf8_lossy(&buf).into_owned()
}

/// 公共的那套我拎出来了：起个线程逐行读子进程的 stdout 解消息，完了 wait 回收，再推进 channel。
fn spawn_stdout_reader(
    mut child: Child,
    stdout: std::process::ChildStdout,
    tx: Sender<BridgeEvent>,
    stderr_path: Option<std::path::PathBuf>,
    exited: Arc<AtomicBool>,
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
        // 标记已退出：取消强杀/Drop 兜底靠它避免误杀被复用的 pid
        exited.store(true, Ordering::SeqCst);
        // 退出先把 stderr 尾巴递上去，再报退出码：界面收到时异常栈已经在日志里了
        if let Some(p) = stderr_path.as_ref() {
            let tail = tail_of(p, 8192);
            if !tail.trim().is_empty() {
                let _ = tx.send(BridgeEvent::Stderr(tail));
            }
        }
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
    let handle = run_action(python_path, app_dir, action, params)?;
    let rx = &handle.rx;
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
    if result.is_none() && !handle.exited.load(Ordering::SeqCst) {
        // U4：超时必须杀子进程。以前超时后进程继续跑，credential_set
        // 可能在界面报失败之后才生效，语义不可信
        kill_process_tree(handle.pid);
        return Err("操作超时（30 秒），已终止子进程；该操作未确认生效，                    请刷新后核对".to_string());
    }
    result.ok_or_else(|| "未收到 action_result".to_string())
}

/// 一次性桥接命令的句柄：receiver + pid + 退出标记（超时强杀用）。
pub struct ActionHandle {
    pub rx: Receiver<BridgeEvent>,
    pub pid: u32,
    pub exited: Arc<AtomicBool>,
}

/// 参数打包成 stdin 首行 JSON：敏感值（凭证 secret/enable 等）不进进程命令行。
fn params_stdin_line(params: &[(String, String)]) -> String {
    let mut map = serde_json::Map::new();
    for (k, v) in params {
        map.insert(k.clone(), serde_json::Value::String(v.clone()));
    }
    let mut root = serde_json::Map::new();
    root.insert("cmd".to_string(), serde_json::Value::String("params".to_string()));
    root.insert("params".to_string(), serde_json::Value::Object(map));
    serde_json::Value::Object(root).to_string() + "\n"
}

/// 一次性的桥接命令（比如 deep_scan）：`python main.py --bridge-action <action> --params-stdin`
/// 参数经 stdin 首行 JSON 传入。我返回一个 receiver，调用方在界面帧里非阻塞地抽。
pub fn run_action(
    python_path: &str,
    app_dir: &str,
    action: &str,
    params: &[(String, String)],
) -> Result<ActionHandle, String> {
    let mut cmd = Command::new(python_path);
    cmd.arg("-u")
        .arg(std::path::Path::new(app_dir).join("main.py"))
        .arg("--bridge-action")
        .arg(action)
        .arg("--params-stdin");
    cmd.env("PYTHONIOENCODING", "utf-8");
    cmd.env("PYTHONUTF8", "1"); // 3.7+ 直接把文件系统/标准流都按 UTF-8，别再让 GBK 掺和
    let err_path = stderr_log_path(app_dir, action);
    let err_stdio = match err_path.as_ref().and_then(|p| std::fs::File::create(p).ok()) {
        Some(f) => Stdio::from(f),
        None => Stdio::null(),
    };
    cmd.current_dir(app_dir)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(err_stdio);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let mut child = cmd.spawn().map_err(|e| format!("无法启动桥接命令: {}", e))?;
    if let Some(mut fd) = child.stdin.take() {
        let _ = fd.write_all(params_stdin_line(params).as_bytes());
        let _ = fd.flush();
        // fd 在此 drop 关闭 stdin，Python 读完首行即开始执行
    }
    let stdout = child.stdout.take().ok_or("桥接命令无 stdout")?;
    let pid = child.id();
    let exited = Arc::new(AtomicBool::new(false));
    let (tx, rx): (Sender<BridgeEvent>, Receiver<BridgeEvent>) = mpsc::channel();
    spawn_stdout_reader(child, stdout, tx, err_path, exited.clone());
    Ok(ActionHandle { rx, pid, exited })
}

/// 强杀子进程树（取消兜底）：Windows 用 taskkill /T 连子孙一起杀
/// （工具可能再拉 ping 等子进程），非 Windows 用 kill -9。
/// 只在进程未退出时调用（exited 标记把关），避免误杀复用的 pid。
fn kill_process_tree(pid: u32) {
    #[cfg(windows)]
    {
        let mut cmd = Command::new("taskkill");
        cmd.args(["/PID", &pid.to_string(), "/T", "/F"])
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        cmd.creation_flags(CREATE_NO_WINDOW);
        let _ = cmd.status();
    }
    #[cfg(not(windows))]
    {
        let _ = Command::new("kill")
            .args(["-9", &pid.to_string()])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
}

/// 点一次「取消」的结果，界面据此给用户准确文案。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CancelOutcome {
    /// 已下发优雅取消，等 Python 回 cancelling 确认并收尾到 CANCELLED；
    /// 宽限到期还没退才强杀。再次点取消可立即强杀。
    Requested,
    /// 已在取消中又点了一次：按用户意愿立即强杀进程树。
    ForceKilled,
    /// 进程已经退了，没什么可取消的。
    AlreadyExited,
}

/// 一个正在跑的 bridge 会话，我拿这个句柄管它。
pub struct BridgeSession {
    rx: Receiver<BridgeEvent>,
    pid: u32,
    exited: Arc<AtomicBool>,
    cancel_file: Option<std::path::PathBuf>,
    cancel_requested: bool,
    grace: std::time::Duration,
}

impl BridgeSession {
    /// 我把 `python <app_dir>/main.py --bridge <tool_id> --params-stdin` 拉起来
    /// 参数经 stdin 首行 JSON 传入（敏感参数不进命令行），写完关 stdin；
    /// 取消走取消文件（NTK_CANCEL_FILE），不靠 stdin。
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
            .arg(tool_id)
            .arg("--params-stdin");
        cmd.env("PYTHONIOENCODING", "utf-8");
        cmd.env("PYTHONUTF8", "1");
        // 取消通道：唯一取消文件路径 + 强杀截止都经环境变量告诉 Python，
        // 它据此在截止前先强行落盘 CANCELLED，强杀只是最后兜底
        let grace = cancel_grace();
        let cancel_file = cancel_file_path(app_dir, tool_id);
        if let Some(p) = cancel_file.as_ref() {
            cmd.env("NTK_CANCEL_FILE", p);
        }
        cmd.env("NTK_CANCEL_GRACE_SECS", grace.as_secs().to_string());
        // stderr 落盘：Windows 上 import 失败、编码炸、ping 子进程起不来，全在这儿留证
        let err_path = stderr_log_path(app_dir, tool_id);
        let err_stdio = match err_path.as_ref().and_then(|p| std::fs::File::create(p).ok()) {
            Some(f) => Stdio::from(f),
            None => Stdio::null(),
        };
        cmd.current_dir(app_dir)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(err_stdio);
        #[cfg(windows)]
        cmd.creation_flags(CREATE_NO_WINDOW); // Win7 不弹控制台黑框

        let mut child: Child = cmd.spawn().map_err(|e| {
            format!("无法启动 Python 进程({:?}): {}", python_path, e)
        })?;
        let mut stdin = child.stdin.take();
        if let Some(fd) = stdin.as_mut() {
            // 首行参数 JSON。写完必须关 stdin：真机 A/B 探针证明 stdin 管道保持打开时
            // Python 子进程会卡在写 Excel 前的 pandas import（关 stdin 1.8 秒跑完）。
            // 所以取消不能靠 stdin 指令，改走取消文件（见 cancel()）。
            fd.write_all(params_stdin_line(params).as_bytes())
                .map_err(|e| format!("写入 bridge 参数失败: {}", e))?;
            fd.flush().map_err(|e| e.to_string())?;
        }
        drop(stdin);
        let pid = child.id();
        let stdout = child.stdout.take().ok_or("bridge 子进程无 stdout")?;
        let (tx, rx): (Sender<BridgeEvent>, Receiver<BridgeEvent>) = mpsc::channel();
        let exited = Arc::new(AtomicBool::new(false));
        spawn_stdout_reader(child, stdout, tx, err_path, exited.clone());
        Ok(Self { rx, pid, exited, cancel_file, cancel_requested: false, grace })
    }

    /// 非阻塞地把当前已经到的事件捞出来。
    pub fn try_recv(&self) -> Vec<BridgeEvent> {
        let mut out = Vec::new();
        while let Ok(ev) = self.rx.try_recv() { out.push(ev); }
        out
    }

    /// 是否已下发取消、正在等收尾（界面按钮文案/状态用）。
    pub fn is_cancelling(&self) -> bool { self.cancel_requested }

    /// 优雅取消：创建取消文件，Python 受理后回 cancelling 确认，
    /// 工具在检查点收尾、终态 CANCELLED 落盘后进程自行退出。
    /// 宽限（默认 60 秒）到期进程还没退，才强杀进程树兜底；
    /// 取消中再点一次 = 用户要求立即强杀。
    /// 取消文件写不进去时仍起宽限兜底并把错误报给界面，不假装已下发。
    pub fn cancel(&mut self) -> Result<CancelOutcome, String> {
        if self.exited.load(Ordering::SeqCst) {
            return Ok(CancelOutcome::AlreadyExited);
        }
        if self.cancel_requested {
            kill_process_tree(self.pid);
            return Ok(CancelOutcome::ForceKilled);
        }
        self.cancel_requested = true;
        let sent = match self.cancel_file.as_ref() {
            Some(p) => write_cancel_file(p),
            None => Err("取消文件路径不可用".into()),
        };
        let pid = self.pid;
        let exited = self.exited.clone();
        let grace = self.grace;
        std::thread::spawn(move || {
            let deadline = std::time::Instant::now() + grace;
            while std::time::Instant::now() < deadline {
                if exited.load(Ordering::SeqCst) { return; }
                std::thread::sleep(std::time::Duration::from_millis(100));
            }
            if !exited.load(Ordering::SeqCst) {
                kill_process_tree(pid);
            }
        });
        sent.map(|_| CancelOutcome::Requested)
    }
}

impl Drop for BridgeSession {
    /// 会话被丢弃时若子进程还在跑（关窗口/切工具），杀掉它，
    /// 不留后台孤儿进程继续写文件/连设备。
    fn drop(&mut self) {
        if !self.exited.load(Ordering::SeqCst) {
            kill_process_tree(self.pid);
        }
        if let Some(p) = self.cancel_file.as_ref() {
            let _ = std::fs::remove_file(p);
        }
    }
}

/// 常驻调度 sidecar 的句柄：界面开着期间它负责到点触发定时任务。
///
/// 以前 Rust 界面只有定时配置的增删改，没有常驻循环——界面开着到点
/// 也不会跑，「立即运行」的一次性进程还会把刚拉起的任务一起带走。
/// 现在启动界面就拉起 `python main.py --scheduler-daemon`，调度逻辑
/// 还是 Python 那份 SchedulerManager（和 Python 界面同一口径），
/// 事件（ready/log/status/run_done/duplicate）走 stdout JSON 行回来，
/// 指令（run_now/shutdown）走 stdin。stdin 关掉它就自己退出，
/// 界面关掉不留孤儿；万一没退干净，Drop 里强杀进程树兜底。
pub struct SchedulerDaemon {
    stdin: Option<ChildStdin>,
    rx: Receiver<BridgeEvent>,
    pid: u32,
    exited: Arc<AtomicBool>,
}

/// 调度指令打包成 stdin 一行 JSON（纯函数，方便单测协议格式）。
fn scheduler_cmd_line(cmd: &str, key: Option<&str>) -> String {
    let mut map = serde_json::Map::new();
    map.insert("cmd".to_string(), serde_json::Value::String(cmd.to_string()));
    if let Some(k) = key {
        map.insert("key".to_string(), serde_json::Value::String(k.to_string()));
    }
    serde_json::Value::Object(map).to_string() + "\n"
}

impl SchedulerDaemon {
    pub fn spawn(python_path: &str, app_dir: &str) -> Result<Self, String> {
        let mut cmd = Command::new(python_path);
        cmd.arg("-u")
            .arg(std::path::Path::new(app_dir).join("main.py"))
            .arg("--scheduler-daemon");
        cmd.env("PYTHONIOENCODING", "utf-8");
        cmd.env("PYTHONUTF8", "1");
        let err_path = stderr_log_path(app_dir, "scheduler");
        let err_stdio = match err_path.as_ref().and_then(|p| std::fs::File::create(p).ok()) {
            Some(f) => Stdio::from(f),
            None => Stdio::null(),
        };
        cmd.current_dir(app_dir)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(err_stdio);
        #[cfg(windows)]
        cmd.creation_flags(CREATE_NO_WINDOW); // 不弹控制台黑框
        let mut child: Child = cmd.spawn().map_err(|e| {
            format!("无法启动常驻调度进程({:?}): {}", python_path, e)
        })?;
        let stdin = child.stdin.take();
        let pid = child.id();
        let stdout = child.stdout.take().ok_or("常驻调度进程无 stdout")?;
        let (tx, rx): (Sender<BridgeEvent>, Receiver<BridgeEvent>) = mpsc::channel();
        let exited = Arc::new(AtomicBool::new(false));
        spawn_stdout_reader(child, stdout, tx, err_path, exited.clone());
        Ok(Self { stdin, rx, pid, exited })
    }

    /// 非阻塞捞事件，界面每帧调一次。
    pub fn try_recv(&self) -> Vec<BridgeEvent> {
        let mut out = Vec::new();
        while let Ok(ev) = self.rx.try_recv() { out.push(ev); }
        out
    }

    pub fn is_exited(&self) -> bool {
        self.exited.load(Ordering::SeqCst)
    }

    fn send(&mut self, cmd: &str, key: Option<&str>) -> Result<(), String> {
        let fd = self.stdin.as_mut().ok_or("常驻调度进程 stdin 已关闭")?;
        fd.write_all(scheduler_cmd_line(cmd, key).as_bytes())
            .map_err(|e| format!("写入调度指令失败: {}", e))?;
        fd.flush().map_err(|e| e.to_string())
    }

    /// 立即运行一个定时任务（手动触发，不占当日定时名额）。
    /// 受理结果经 run_now_result 事件回来，这里只保证指令送达。
    pub fn run_now(&mut self, key: &str) -> Result<(), String> {
        self.send("run_now", Some(key))
    }

    /// 优雅停机：发 shutdown 并关 stdin，它停掉调度循环自己退出
    /// （正在跑的工具子进程让它跑完，与 Python 界面关闭语义一致，
    /// 当日名额已在触发时占好、重开界面不会重复跑）；
    /// sidecar 本身 3 秒还没退才强杀进程树兜底，不留孤儿。
    pub fn shutdown(&mut self) {
        let _ = self.send("shutdown", None);
        drop(self.stdin.take());
        if !self.exited.load(Ordering::SeqCst) {
            let pid = self.pid;
            let exited = self.exited.clone();
            std::thread::spawn(move || {
                std::thread::sleep(std::time::Duration::from_secs(3));
                if !exited.load(Ordering::SeqCst) {
                    kill_process_tree(pid);
                }
            });
        }
    }
}

impl Drop for SchedulerDaemon {
    fn drop(&mut self) {
        // 关窗口/程序退出时先优雅停，兜底强杀见 shutdown
        if !self.exited.load(Ordering::SeqCst) {
            self.shutdown();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn params_stdin_line_is_json_with_params() {
        let params = vec![
            ("name".to_string(), "default".to_string()),
            ("secret".to_string(), "fake-secret".to_string()),
        ];
        let line = params_stdin_line(&params);
        let v: serde_json::Value = serde_json::from_str(line.trim()).unwrap();
        assert_eq!(v["cmd"], "params");
        assert_eq!(v["params"]["name"], "default");
        assert_eq!(v["params"]["secret"], "fake-secret");
    }

    #[test]
    fn cancel_file_write_creates_flag() {
        let dir = std::env::temp_dir().join(format!(
            "ntk-cancel-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("cancel.flag");
        let _ = std::fs::remove_file(&path);
        assert!(!path.exists());
        write_cancel_file(&path).unwrap();
        assert!(path.exists(), "取消文件应被创建，Python 靠它受理取消");
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn cancel_grace_is_generous_not_five_seconds() {
        // 优雅取消宽限必须给工具留足收尾时间，不再是 5 秒强杀
        assert!(CANCEL_GRACE_SECS >= 30);
        assert!(cancel_grace() >= std::time::Duration::from_secs(2));
    }

    #[test]
    fn cancelling_ack_and_cancelled_terminal_parse() {
        let ack = parse_line(
            r#"{"type":"__control__","payload":{"event":"cancelling","state":"CANCELLING","task_id":"abc","source":"cancel_file"}}"#)
            .unwrap();
        let c = ack.as_control().unwrap();
        assert_eq!(c.event, "cancelling");
        assert_eq!(c.state, "CANCELLING");
        let fin = parse_line(
            r#"{"type":"__control__","payload":{"event":"finished","state":"CANCELLED","exit_code":3,"cancelled":true,"forced_cancel":false,"stats":{"total":5,"success":5,"partial":0,"fail":0,"skipped":3}}}"#)
            .unwrap();
        let c = fin.as_control().unwrap();
        assert_eq!(c.state, "CANCELLED");
        assert_eq!(c.exit_code, 3);
        assert!(c.cancelled);
        assert!(!c.forced_cancel);
    }

    /// 端到端取消：真拉 Python bridge 跑 demo_scan，中途点取消，
    /// 应先收到 cancelling 确认、终态 CANCELLED/退出码 3，
    /// summary.json 落盘且状态一致，全程远小于强杀宽限。
    /// 与上面 e2e 同理默认 ignore，手动/CI 跑。
    #[test]
    #[ignore]
    fn e2e_cancel_demo_scan_via_cancel_file() {
        let app_dir = std::env::var("NT_APP_DIR").unwrap_or_else(|_| "..".into());
        let py = std::env::var("NT_PYTHON").unwrap_or_else(|_| "python3".into());
        let params = vec![
            ("count".to_string(), "200".to_string()),
            ("concurrency".to_string(), "1".to_string()),
            ("fail_rate".to_string(), "0".to_string()),
        ];
        let mut session = BridgeSession::spawn(&py, &app_dir, "demo_scan", &params).unwrap();
        std::thread::sleep(std::time::Duration::from_millis(800));
        let started = std::time::Instant::now();
        assert_eq!(session.cancel().unwrap(), CancelOutcome::Requested);
        assert!(session.is_cancelling());
        let mut ack = false;
        let mut finished = None;
        let mut exit_code = None;
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(30);
        while std::time::Instant::now() < deadline {
            for ev in session.try_recv() {
                match ev {
                    BridgeEvent::Message(m) if m.is_control() => {
                        if let Some(c) = m.as_control() {
                            if c.event == "cancelling" { ack = true; }
                            if c.event == "finished" { finished = Some(c); }
                        }
                    }
                    BridgeEvent::Exited(code) => exit_code = Some(code),
                    _ => {}
                }
            }
            if finished.is_some() && exit_code.is_some() { break; }
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        assert!(ack, "应先收到 cancelling 确认");
        let c = finished.expect("应收到 finished 终态");
        assert_eq!(c.state, "CANCELLED");
        assert_eq!(c.exit_code, 3);
        assert!(c.cancelled);
        assert_eq!(exit_code, Some(3));
        assert!(started.elapsed() < std::time::Duration::from_secs(20),
                "优雅收尾不该等满强杀宽限");
        let summary_path = std::path::Path::new(&c.output_dir).join("summary.json");
        let summary = std::fs::read_to_string(&summary_path)
            .expect("取消后 summary.json 应落盘");
        assert!(summary.contains("\"CANCELLED\""), "summary 状态应为 CANCELLED: {}", summary);
        // 进程已退，再点取消是 AlreadyExited，不误杀
        assert_eq!(session.cancel().unwrap(), CancelOutcome::AlreadyExited);
    }

    #[test]
    fn scheduler_cmd_line_is_json() {
        let v: serde_json::Value =
            serde_json::from_str(scheduler_cmd_line("run_now", Some("ping_check")).trim()).unwrap();
        assert_eq!(v["cmd"], "run_now");
        assert_eq!(v["key"], "ping_check");
        let v: serde_json::Value =
            serde_json::from_str(scheduler_cmd_line("shutdown", None).trim()).unwrap();
        assert_eq!(v["cmd"], "shutdown");
        assert!(v.get("key").is_none());
    }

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
