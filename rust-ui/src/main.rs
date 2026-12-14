//! 程序从这儿进。Windows 上我把 egui 界面拉起来；
//! 别的系统这里只留个空壳，真正的核心都在 lib 里，单元测试照样跨平台跑。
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
