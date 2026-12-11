//! 视觉主题：「精密仪器面板」风 —— 深墨蓝底 + 琥珀强调。
//! 对应原 Python ui/theme.py 的语义色板职责，在 egui 里一次配齐
//! Visuals（控件/选区/填充）与 Style（间距/圆角/字号层级）。
//!
//! 设计约束：Win7 + glow 渲染，不用特效；避开纯黑 #000 与
//! 青紫渐变/霓虹这类泛 AI 配色，选暖琥珀做唯一强调色，
//! 绿/红/黄只作状态语义色（对齐网络运维的通行读法）。

use eframe::egui;

// —— 语义色（两主题共用）——
pub const OK: egui::Color32 = egui::Color32::from_rgb(95, 191, 139);
pub const ERR: egui::Color32 = egui::Color32::from_rgb(229, 112, 107);
pub const WARN: egui::Color32 = egui::Color32::from_rgb(232, 184, 77);
pub const INFO: egui::Color32 = egui::Color32::from_rgb(126, 168, 216);

const ACCENT_DARK: egui::Color32 = egui::Color32::from_rgb(240, 164, 92);   // 深色主题琥珀
const ACCENT_LIGHT: egui::Color32 = egui::Color32::from_rgb(186, 112, 38);  // 浅色主题加深保证对比

/// 当前主题下的强调色。
pub fn accent(dark: bool) -> egui::Color32 {
    if dark { ACCENT_DARK } else { ACCENT_LIGHT }
}

/// 正文主色。
pub fn txt(dark: bool) -> egui::Color32 {
    if dark { egui::Color32::from_rgb(228, 232, 238) } else { egui::Color32::from_rgb(42, 47, 54) }
}

/// 次要文字。
pub fn txt2(dark: bool) -> egui::Color32 {
    if dark { egui::Color32::from_rgb(150, 160, 173) } else { egui::Color32::from_rgb(108, 116, 128) }
}

fn rgba(c: egui::Color32, a: u8) -> egui::Color32 {
    egui::Color32::from_rgba_unmultiplied(c.r(), c.g(), c.b(), a)
}

/// 一次性把 Visuals + Style 应用到 ctx（每帧调用开销可忽略，只换 Arc）。
pub fn apply(ctx: &egui::Context, dark: bool) {
    let accent = accent(dark);
    let mut v = if dark { egui::Visuals::dark() } else { egui::Visuals::light() };

    if dark {
        v.panel_fill = egui::Color32::from_rgb(20, 24, 30);          // 侧栏/面板
        v.window_fill = egui::Color32::from_rgb(26, 32, 40);         // 弹窗/中央
        v.extreme_bg_color = egui::Color32::from_rgb(16, 20, 25);    // 表格/代码底
        v.faint_bg_color = egui::Color32::from_rgb(28, 34, 43);      // 斑马纹
        v.code_bg_color = egui::Color32::from_rgb(16, 20, 25);
        v.hyperlink_color = accent;
        v.warn_fg_color = WARN;
        v.error_fg_color = ERR;
        v.selection.bg_fill = rgba(accent, 0x33);
        v.selection.stroke = egui::Stroke::new(1.0, accent);
        v.window_stroke = egui::Stroke::new(1.0, egui::Color32::from_rgb(42, 50, 61));
    } else {
        v.panel_fill = egui::Color32::from_rgb(244, 241, 236);       // 暖纸白，非纯白
        v.window_fill = egui::Color32::from_rgb(252, 250, 247);
        v.extreme_bg_color = egui::Color32::from_rgb(238, 234, 228);
        v.faint_bg_color = egui::Color32::from_rgb(236, 232, 225);
        v.code_bg_color = egui::Color32::from_rgb(238, 234, 228);
        v.hyperlink_color = accent;
        v.warn_fg_color = egui::Color32::from_rgb(168, 118, 12);
        v.error_fg_color = egui::Color32::from_rgb(186, 68, 62);
        v.selection.bg_fill = rgba(accent, 0x22);
        v.selection.stroke = egui::Stroke::new(1.0, accent);
        v.window_stroke = egui::Stroke::new(1.0, egui::Color32::from_rgb(219, 212, 201));
    }

    // 控件：扁平 + 4px 圆角；hover 抬亮、pressed 用琥珀实底深字。
    let txt = txt(dark);
    let txt2 = txt2(dark);
    let stroke = v.window_stroke;
    let hover_bg = if dark {
        egui::Color32::from_rgb(42, 51, 62)
    } else {
        egui::Color32::from_rgb(228, 222, 213)
    };
    let inactive_bg = if dark {
        egui::Color32::from_rgb(31, 38, 47)
    } else {
        egui::Color32::from_rgb(255, 255, 255)
    };

    let w = &mut v.widgets;
    w.noninteractive.fg_stroke = egui::Stroke::new(1.0, txt2);
    w.noninteractive.bg_stroke = stroke;
    w.noninteractive.rounding = egui::Rounding::same(4.0);

    w.inactive.bg_fill = inactive_bg;
    w.inactive.weak_bg_fill = inactive_bg;
    w.inactive.bg_stroke = stroke;
    w.inactive.fg_stroke = egui::Stroke::new(1.0, txt);
    w.inactive.rounding = egui::Rounding::same(4.0);

    w.hovered.bg_fill = hover_bg;
    w.hovered.weak_bg_fill = hover_bg;
    w.hovered.bg_stroke = egui::Stroke::new(1.0, rgba(accent, 0x99));
    w.hovered.fg_stroke = egui::Stroke::new(1.5, txt);
    w.hovered.rounding = egui::Rounding::same(4.0);
    w.hovered.expansion = 1.0;

    // active（按下中）：中性按压底 + 主题正文色。
    // 琥珀实底只留给 primary 按钮（icon_button_ex 自绘）与选区/边框，
    // 避免「琥珀底 + strong 同色文字」的对比度冲突。
    w.active.bg_fill = hover_bg;
    w.active.weak_bg_fill = hover_bg;
    w.active.bg_stroke = egui::Stroke::new(1.0, accent);
    // 注意：egui 的 strong_text_color() 取自 active.fg_stroke，
    // 必须跟随主题正文色（深色主题=暖白、浅色主题=深灰），
    // 否则 strong 文字与背景同色而隐形（浅色主题踩过）。
    w.active.fg_stroke = egui::Stroke::new(1.5, txt);
    w.active.rounding = egui::Rounding::same(4.0);
    w.active.expansion = 1.0;

    v.window_rounding = egui::Rounding::same(8.0);
    v.slider_trailing_fill = true;

    // 间距节奏 8/6，按钮内距 12/5，控件基准高 24。
    let mut style = (*ctx.style()).clone();
    style.spacing.item_spacing = egui::vec2(8.0, 6.0);
    style.spacing.button_padding = egui::vec2(12.0, 5.0);
    style.spacing.interact_size = egui::vec2(40.0, 24.0);
    style.spacing.indent = 18.0;
    // 字号层级：标题 16 / 正文 13 / 按钮 13 / 小字 11.5
    style.text_styles.insert(egui::TextStyle::Heading, egui::FontId::new(16.0, egui::FontFamily::Proportional));
    style.text_styles.insert(egui::TextStyle::Body, egui::FontId::new(13.0, egui::FontFamily::Proportional));
    style.text_styles.insert(egui::TextStyle::Button, egui::FontId::new(13.0, egui::FontFamily::Proportional));
    style.text_styles.insert(egui::TextStyle::Small, egui::FontId::new(11.5, egui::FontFamily::Proportional));
    style.text_styles.insert(egui::TextStyle::Monospace, egui::FontId::new(12.5, egui::FontFamily::Monospace));

    ctx.set_style(style);
    ctx.set_visuals(v);
}
