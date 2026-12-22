//! 我给界面定的调子是「成熟桌面工具」：真中性灰打底，颜色只表意。
//! 干的是原 Python ui/theme.py 语义色板的活儿，在 egui 里把
//! Visuals（控件、选区、填充）和 Style（间距、圆角、字号）一次性配好。
//!
//! 几条我自己卡的约束（参考 Rerun / gitui / bottom / VS Code 的克制做法）：
//! 底色不带蓝调也不带暖纸色，深浅都是纯中性灰；强调色只有一个克制蓝，
//! 只用在选中、链接和主按钮边框上；语义色降饱和，只表状态不抢眼；
//! 圆角压到 0-2px、无胶囊无发光，靠细边框、分隔线和留白分层。

use eframe::egui;

// 语义色：深浅两个主题共用这一套，降过饱和，只表状态
pub const OK: egui::Color32 = egui::Color32::from_rgb(111, 162, 135);
pub const ERR: egui::Color32 = egui::Color32::from_rgb(196, 106, 100);
pub const WARN: egui::Color32 = egui::Color32::from_rgb(194, 161, 92);
pub const INFO: egui::Color32 = egui::Color32::from_rgb(122, 156, 192);

// 图表配色与 Python core/chart_style.py 同口径：仪表盘风（用户选定）。
// 排行前三名红/橙/黄突出，其余蓝；多线分类色；这里整体降一档饱和，
// 跟中性灰底搭着不刺眼。重置橙（靠「（重置）」文字与第 2 名区分）、零灰、严重丢包红。
pub const CHART_PRIMARY: egui::Color32 = egui::Color32::from_rgb(91, 132, 174);
pub const CHART_TOP: [egui::Color32; 3] = [
    egui::Color32::from_rgb(184, 84, 78),
    egui::Color32::from_rgb(176, 122, 74),
    egui::Color32::from_rgb(194, 154, 63),
];
pub const CHART_ALERT: egui::Color32 = egui::Color32::from_rgb(184, 84, 78);
pub const CHART_RESET: egui::Color32 = egui::Color32::from_rgb(176, 122, 74);
pub const CHART_CUM: egui::Color32 = egui::Color32::from_rgb(176, 122, 74);
pub const CHART_ZERO: egui::Color32 = egui::Color32::from_rgb(154, 154, 154);
pub const CHART_SERIES: [egui::Color32; 10] = [
    egui::Color32::from_rgb(91, 132, 174),
    egui::Color32::from_rgb(176, 122, 74),
    egui::Color32::from_rgb(94, 150, 104),
    egui::Color32::from_rgb(132, 116, 158),
    egui::Color32::from_rgb(184, 84, 78),
    egui::Color32::from_rgb(84, 142, 158),
    egui::Color32::from_rgb(168, 112, 130),
    egui::Color32::from_rgb(188, 128, 72),
    egui::Color32::from_rgb(112, 118, 160),
    egui::Color32::from_rgb(128, 156, 84),
];

// 唯一强调色：克制蓝，只给选中 / 链接 / 主按钮边框
const ACCENT_DARK: egui::Color32 = egui::Color32::from_rgb(106, 150, 196);
const ACCENT_LIGHT: egui::Color32 = egui::Color32::from_rgb(62, 105, 160);

/// 当前主题用哪个强调色，我从这儿取。
pub fn accent(dark: bool) -> egui::Color32 {
    if dark { ACCENT_DARK } else { ACCENT_LIGHT }
}

/// 正文的主色：纯中性，不带蓝调。
pub fn txt(dark: bool) -> egui::Color32 {
    if dark { egui::Color32::from_rgb(230, 230, 230) } else { egui::Color32::from_rgb(38, 38, 38) }
}

/// 次要文字的颜色。
pub fn txt2(dark: bool) -> egui::Color32 {
    if dark { egui::Color32::from_rgb(166, 166, 166) } else { egui::Color32::from_rgb(102, 102, 102) }
}

fn rgba(c: egui::Color32, a: u8) -> egui::Color32 {
    egui::Color32::from_rgba_unmultiplied(c.r(), c.g(), c.b(), a)
}

/// 我把 Visuals 和 Style 一把梭到 ctx 上，每帧调用也没关系，换的只是个 Arc。
pub fn apply(ctx: &egui::Context, dark: bool) {
    let accent = accent(dark);
    let mut v = if dark { egui::Visuals::dark() } else { egui::Visuals::light() };

    if dark {
        // 真中性灰：panel #232323 / window #2b2b2b / extreme #1e1e1e / faint #2e2e2e
        v.panel_fill = egui::Color32::from_rgb(35, 35, 35);
        v.window_fill = egui::Color32::from_rgb(43, 43, 43);
        v.extreme_bg_color = egui::Color32::from_rgb(30, 30, 30);
        v.faint_bg_color = egui::Color32::from_rgb(46, 46, 46);
        v.code_bg_color = egui::Color32::from_rgb(30, 30, 30);
        v.hyperlink_color = accent;
        v.warn_fg_color = WARN;
        v.error_fg_color = ERR;
        v.selection.bg_fill = rgba(accent, 0x33);
        v.selection.stroke = egui::Stroke::new(1.0, accent);
        v.window_stroke = egui::Stroke::new(1.0, egui::Color32::from_rgb(61, 61, 61)); // #3d3d3d
    } else {
        // 中性灰白：去暖纸色
        v.panel_fill = egui::Color32::from_rgb(242, 242, 242);
        v.window_fill = egui::Color32::from_rgb(250, 250, 250);
        v.extreme_bg_color = egui::Color32::from_rgb(255, 255, 255);
        v.faint_bg_color = egui::Color32::from_rgb(238, 238, 238);
        v.code_bg_color = egui::Color32::from_rgb(242, 242, 242);
        v.hyperlink_color = accent;
        v.warn_fg_color = egui::Color32::from_rgb(150, 116, 44);
        v.error_fg_color = egui::Color32::from_rgb(172, 74, 68);
        v.selection.bg_fill = rgba(accent, 0x22);
        v.selection.stroke = egui::Stroke::new(1.0, accent);
        v.window_stroke = egui::Stroke::new(1.0, egui::Color32::from_rgb(212, 212, 212));
    }
    // 扁平：弹窗不要投影发光
    v.window_shadow = egui::epaint::Shadow::NONE;
    v.popup_shadow = egui::epaint::Shadow::NONE;

    // 控件扁平、圆角 2px、悬停只抬一档灰不描强调色、按下不膨胀。
    let txt = txt(dark);
    let txt2 = txt2(dark);
    let stroke = v.window_stroke;
    let hover_bg = if dark {
        egui::Color32::from_rgb(56, 56, 56)
    } else {
        egui::Color32::from_rgb(230, 230, 230)
    };
    let hover_stroke = egui::Stroke::new(1.0, if dark {
        egui::Color32::from_rgb(85, 85, 85)
    } else {
        egui::Color32::from_rgb(189, 189, 189)
    });
    let inactive_bg = if dark {
        egui::Color32::from_rgb(46, 46, 46)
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
    w.hovered.bg_stroke = hover_stroke;
    w.hovered.fg_stroke = egui::Stroke::new(1.0, txt);
    w.hovered.rounding = egui::Rounding::same(2.0);
    w.hovered.expansion = 0.0;

    // 按下中的 active 态用中性按压底，字走主题正文色。
    // 强调色我抠着用，只给选中、链接和 primary 按钮边框（icons.rs 里画）。
    w.active.bg_fill = hover_bg;
    w.active.weak_bg_fill = hover_bg;
    w.active.bg_stroke = hover_stroke;
    // 这里有个坑我踩过：egui 的 strong_text_color() 读的是 active.fg_stroke，
    // 所以这个色必须跟着正文走（深色主题给浅灰、浅色给深灰）。
    w.active.fg_stroke = egui::Stroke::new(1.0, txt);
    w.active.rounding = egui::Rounding::same(2.0);
    w.active.expansion = 0.0;

    // 下拉展开态同样中性，别漏出 egui 默认蓝
    w.open.bg_fill = hover_bg;
    w.open.weak_bg_fill = hover_bg;
    w.open.bg_stroke = hover_stroke;
    w.open.fg_stroke = egui::Stroke::new(1.0, txt);
    w.open.rounding = egui::Rounding::same(2.0);
    w.open.expansion = 0.0;

    v.window_rounding = egui::Rounding::same(2.0);
    v.slider_trailing_fill = true;

    // 间距紧凑：item 4/3，按钮内距 6/2，控件基准高 20
    let mut style = (*ctx.style()).clone();
    style.spacing.item_spacing = egui::vec2(4.0, 3.0);
    style.spacing.button_padding = egui::vec2(6.0, 2.0);
    style.spacing.interact_size = egui::vec2(36.0, 20.0);
    style.spacing.indent = 16.0;
    // 字号：标题 14、正文/按钮 12.5、小字 11、等宽 12
    style.text_styles.insert(egui::TextStyle::Heading, egui::FontId::new(14.0, egui::FontFamily::Proportional));
    style.text_styles.insert(egui::TextStyle::Body, egui::FontId::new(12.5, egui::FontFamily::Proportional));
    style.text_styles.insert(egui::TextStyle::Button, egui::FontId::new(12.5, egui::FontFamily::Proportional));
    style.text_styles.insert(egui::TextStyle::Small, egui::FontId::new(11.0, egui::FontFamily::Proportional));
    style.text_styles.insert(egui::TextStyle::Monospace, egui::FontId::new(12.0, egui::FontFamily::Monospace));

    ctx.set_style(style);
    ctx.set_visuals(v);
}
