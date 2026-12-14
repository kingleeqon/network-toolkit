//! 这里放的是能跨平台跑、能单独测试的那部分。
//! model 我放协议的数据结构，manifest 和 bridge 的消息都在这儿解析；
//! bridge 是我用来驱动 Python 子进程的（拉起来、读消息、喊停）。
//! 界面那部分（app）Linux 下不编进来，只有 Windows 目标才打进二进制。
pub mod model;
pub mod bridge;
