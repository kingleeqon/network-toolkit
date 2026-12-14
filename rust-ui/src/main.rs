//! 程序入口。Windows 目标启动 egui GUI；非 Windows 目标仅作为逻辑层占位
//! （核心逻辑在 lib crate，单元测试跨平台可跑）。
#[cfg(windows)]
mod app;
#[cfg(windows)]
mod icons;
#[cfg(windows)]
mod theme;

fn main() {
    #[cfg(windows)]
    {
        app::run();
    }
    #[cfg(not(windows))]
    {
        eprintln!(
            "network-toolkit-ui: GUI 仅支持 Windows 目标。\
             核心逻辑库（model/bridge）可跨平台测试：cargo test"
        );
    }
}
