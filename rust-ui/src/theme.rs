//! 我给界面定的调子是「精密仪器面板」：深墨蓝底，琥珀色做强调。
//! 干的是原 Python ui/theme.py 语义色板的活儿，在 egui 里把
//! Visuals（控件、选区、填充）和 Style（间距、圆角、字号）一次性配好。
//!
//! 几条我自己卡的约束：Win7 加 glow 渲染，不整花哨特效；
//! 纯黑和那种青紫渐变、霓虹色我特意避开，太像 AI 出的默认皮肤，
//! 就选暖琥珀当唯一强调色，绿红黄只拿来表状态，跟网络运维那边的习惯读法对齐。

use eframe::egui;

// 语义色：深浅两个主题共用这一套
pub const OK: egui::Color32 = egui::Color32::from_rgb(95, 191, 139);
pub const ERR: egui::Color32 = egui::Color32::from_rgb(229, 112, 107);
pub const WARN: egui::Color32 = egui::Color32::from_rgb(232, 184, 77);
pub const INFO: egui::Color32 = egui::Color32::from_rgb(126, 168, 216);

// 图表配色与 Python core/chart_style.py 同口径：仪表盘风。
// 排行前三名红/橙/黄突出，其余蓝；多线鲜明分类色（蓝/橙/绿/紫/红打头）；
// 重置橙（靠「（重置）」文字与第 2 名区分）、零灰、严重丢包红。
pub const CHART_PRIMARY: egui::Color32 = egui::Color32::from_rgb(59, 130, 246);
pub const CHART_TOP: [egui::Color32; 3] = [
    egui::Color32::from_rgb(220, 38, 38),
    egui::Color32::from_rgb(180, 110, 60),
    egui::Color32::from_rgb(245, 158, 11),
];
pub const CHART_ALERT: egui::Color32 = egui::Color32::from_rgb(220, 38, 38);
pub const CHART_RESET: egui::Color32 = egui::Color32::from_rgb(180, 110, 60);
pub const CHART_CUM: egui::Color32 = egui::Color32::from_rgb(180, 110, 60);
pub const CHART_ZERO: egui::Color32 = egui::Color32::from_rgb(203, 213, 225);
pub const CHART_SERIES: [egui::Color32; 10] = [
    egui::Color32::from_rgb(70, 110, 160),
    egui::Color32::from_rgb(180, 110, 60),
    egui::Color32::from_rgb(22, 163, 74),
    egui::Color32::from_rgb(120, 100, 150),
    egui::Color32::from_rgb(220, 38, 38),
    egui::Color32::from_rgb(8, 145, 178),
    egui::Color32::from_rgb(165, 90, 115),
    egui::Color32::from_rgb(217, 119, 6),
    egui::Color32::from_rgb(95, 100, 160),
    egui::Color32::from_rgb(101, 163, 13),
];

const ACCENT_DARK: egui::Color32 = egui::Color32::from_rgb(96, 140, 190);   // 深色主题琥珀
const ACCENT_LIGHT: egui::Color32 = egui::Color32::from_rgb(47, 95, 150);  // 浅色主题加深保证对比

/// 当前主题用哪个强调色，我从这儿取。
pub fn accent(dark: bool) -> egui::Color32 {
    if dark { ACCENT_DARK } else { ACCENT_LIGHT }
}

/// 正文的主色。
pub fn txt(dark: bool) -> egui::Color32 {
    if dark { egui::Color32::from_rgb(228, 232, 238) } else { egui::Color32::from_rgb(42, 47, 54) }
}

/// 次要文字的颜色。
pub fn txt2(dark: bool) -> egui::Color32 {
    if dark { egui::Color32::from_rgb(150, 160, 173) } else { egui::Color32::from_rgb(108, 116, 128) }
}

fn rgba(c: egui::Color32, a: u8) -> egui::Color32 {
    egui::Color32::from_rgba_unmultiplied(c.r(), c.g(), c.b(), a)
}

/// 我把 Visuals 和 Style 一把梭到 ctx 上，每帧调用也没关系，换的只是个 Arc。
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

    // 控件我做扁平的，圆角 4px；鼠标悬停抬亮，按下给琥珀实底配深字。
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
    w.noninteractive.rounding = egui::Rounding::same(2.0);

    w.inactive.bg_fill = inactive_bg;
    w.inactive.weak_bg_fill = inactive_bg;
    w.inactive.bg_stroke = stroke;
    w.inactive.fg_stroke = egui::Stroke::new(1.0, txt);
    w.inactive.rounding = egui::Rounding::same(2.0);

    w.hovered.bg_fill = hover_bg;
    w.hovered.weak_bg_fill = hover_bg;
    w.hovered.bg_stroke = egui::Stroke::new(1.0, rgba(accent, 0x99));
    w.hovered.fg_stroke = egui::Stroke::new(1.5, txt);
    w.hovered.rounding = egui::Rounding::same(2.0);
    w.hovered.expansion = 1.0;

    // 按下中的 active 态我用中性按压底，字走主题正文色。
    // 琥珀实底我抠着用，只给 primary 按钮（icon_button_ex 自己画）和选区、边框，
    // 不然容易出现琥珀底配同色 strong 字、看不清的情况。
    w.active.bg_fill = hover_bg;
    w.active.weak_bg_fill = hover_bg;
    w.active.bg_stroke = egui::Stroke::new(1.0, accent);
    // 这里有个坑我踩过：egui 的 strong_text_color() 读的是 active.fg_stroke，
    // 所以这个色必须跟着正文走（深色主题给暖白、浅色给深灰）。
    // 我一开始设岔了，浅色主题下 strong 文字直接跟背景一个色，整个人隐形。
    w.active.fg_stroke = egui::Stroke::new(1.5, txt);
    w.active.rounding = egui::Rounding::same(2.0);
    w.active.expansion = 1.0;

    v.window_rounding = egui::Rounding::same(3.0);
    v.slider_trailing_fill = true;

    // 间距我按 8/6 的节奏来，按钮内距 12/5，控件基准高 24。
    let mut style = (*ctx.style()).clone();
    style.spacing.item_spacing = egui::vec2(6.0, 4.0);
    style.spacing.button_padding = egui::vec2(8.0, 3.0);
    style.spacing.interact_size = egui::vec2(36.0, 22.0);
    style.spacing.indent = 18.0;
    // 字号我分了几档：标题 16、正文 13、按钮 13、小字 11.5
    style.text_styles.insert(egui::TextStyle::Heading, egui::FontId::new(16.0, egui::FontFamily::Proportional));
    style.text_styles.insert(egui::TextStyle::Body, egui::FontId::new(13.0, egui::FontFamily::Proportional));
    style.text_styles.insert(egui::TextStyle::Button, egui::FontId::new(13.0, egui::FontFamily::Proportional));
    style.text_styles.insert(egui::TextStyle::Small, egui::FontId::new(11.5, egui::FontFamily::Proportional));
    style.text_styles.insert(egui::TextStyle::Monospace, egui::FontId::new(12.5, egui::FontFamily::Monospace));

    ctx.set_style(style);
    ctx.set_visuals(v);
}

