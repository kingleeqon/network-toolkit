//! network-toolkit Rust UI 的跨平台核心层。
//! - model: manifest 与 bridge 消息协议的数据结构 + 解析
//! - bridge: Python 子进程驱动（spawn / 消息流 / cancel）
//! GUI（app）不在此 crate 的 Linux 构建中，仅在 Windows 目标编译进二进制。
pub mod model;
pub mod bridge;
