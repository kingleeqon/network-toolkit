//! 图标我这版是运行时拿线条画出来的（U18，跟 Python 那套 ui/icons.py 对着来）。
//! Python 那边用 Pillow 在内存里画 24x24 的线性图标，我这边直接用 egui 的 Painter 画线，
//! 不用图片、不引第三方，主题一换颜色跟着变，缩放也不糊。
//! 坐标我照抄 ui/icons.py 的 24x24 设计稿，画的时候缩到目标矩形里。

use eframe::egui;

#[derive(Clone, Copy, Debug, PartialEq)]
#[allow(dead_code)] // 图标全集对齐 ui/icons.py，部分留给后续标签页/工具栏使用
pub enum Icon {
    Play, Stop, Sun, Contrast, Clock, Layers, Key, Download, Folder, Refresh,
    Search, Shield, Chart, Filter, Info, Check, X, Alert, Scan, Terminal, Table,
    Activity, Save, List, Globe, Calc, FileText, Compare, Refresh2,
}

/// 我把 24x24 的设计坐标换算到实际要画的矩形上。
fn s(rect: &egui::Rect, x: f32, y: f32) -> egui::Pos2 {
    egui::pos2(
        rect.left() + x / 24.0 * rect.width(),
        rect.top() + y / 24.0 * rect.height(),
    )
}

/// 画一个图标，线宽我跟 ui/icons.py 的 _STROKE=1.8 对齐。
pub fn draw(p: &egui::Painter, icon: Icon, rect: egui::Rect, color: egui::Color32) {
    let w = (rect.width() / 24.0 * 1.8).max(1.0);
    let st = egui::Stroke::new(w, color);
    let st2 = egui::Stroke::new((w * 1.25).max(1.2), color);
    match icon {
        Icon::Play => {
            let pts = vec![s(&rect, 8.0, 5.0), s(&rect, 19.5, 12.0), s(&rect, 8.0, 19.0)];
            p.add(egui::Shape::convex_polygon(pts, color, egui::Stroke::NONE));
        }
        Icon::Stop => {
            p.rect_stroke(
                egui::Rect::from_two_pos(s(&rect, 7.0, 7.0), s(&rect, 17.0, 17.0)),
                0.0,
                st,
            );
        }
        Icon::Sun => {
            let c = s(&rect, 12.0, 12.0);
            let r = rect.width() * 4.0 / 24.0;
            p.circle_stroke(c, r, st);
            let d = rect.width() * 3.2 / 24.0;
            let o = rect.width() * 7.5 / 24.0;
            for (dx, dy) in [
                (0.0, -1.0), (0.0, 1.0), (-1.0, 0.0), (1.0, 0.0),
                (-0.707, -0.707), (0.707, -0.707), (-0.707, 0.707), (0.707, 0.707),
            ] {
                let cx = c.x + dx * o;
                let cy = c.y + dy * o;
                p.line_segment(
                    [egui::pos2(cx - dx * d, cy - dy * d), egui::pos2(cx + dx * d, cy + dy * d)],
                    st2,
                );
            }
        }
        Icon::Contrast => {
            // 一个圆，左半边填实（跟 ui/icons.py 的 i_contrast 一个画法）
            let c = s(&rect, 12.0, 12.0);
            let r = rect.width() * 8.0 / 24.0;
            p.circle_stroke(c, r, st);
            let mut pts = Vec::new();
            for i in 0..=24 {
                let a = std::f32::consts::PI * (0.5 + i as f32 / 24.0);
                pts.push(egui::pos2(c.x + r * a.cos(), c.y + r * a.sin()));
            }
            p.add(egui::Shape::convex_polygon(pts, color, egui::Stroke::NONE));
        }
        Icon::Clock => {
            let c = s(&rect, 12.0, 12.0);
            let r = rect.width() * 8.5 / 24.0;
            p.circle_stroke(c, r, st);
            p.line_segment([c, s(&rect, 12.0, 6.5)], st);
            p.line_segment([c, s(&rect, 16.0, 13.5)], st);
        }
        Icon::Layers => {
            for dy in [0.0, 6.5] {
                let pts = vec![
                    s(&rect, 12.0, 4.0 + dy), s(&rect, 20.0, 8.5 + dy),
                    s(&rect, 12.0, 13.0 + dy), s(&rect, 4.0, 8.5 + dy),
                ];
                let mut all = pts.clone();
                all.push(pts[0]);
                p.add(egui::Shape::line(all, st));
            }
        }
        Icon::Key => {
            let c = s(&rect, 8.0, 12.0);
            let r = rect.width() * 3.5 / 24.0;
            p.circle_stroke(c, r, st);
            p.line_segment([s(&rect, 11.5, 12.0), s(&rect, 20.0, 12.0)], st);
            p.line_segment([s(&rect, 16.0, 12.0), s(&rect, 16.0, 15.5)], st);
            p.line_segment([s(&rect, 19.5, 12.0), s(&rect, 19.5, 15.5)], st);
        }
        Icon::Download => {
            p.line_segment([s(&rect, 12.0, 4.0), s(&rect, 12.0, 13.5)], st);
            p.add(egui::Shape::line(vec![s(&rect, 8.0, 10.5), s(&rect, 12.0, 14.5), s(&rect, 16.0, 10.5)], st));
            p.add(egui::Shape::line(vec![
                s(&rect, 5.0, 17.5), s(&rect, 5.0, 20.0), s(&rect, 19.0, 20.0), s(&rect, 19.0, 17.5),
            ], st));
        }
        Icon::Folder => {
            let pts = vec![
                s(&rect, 3.0, 6.5), s(&rect, 9.5, 6.5), s(&rect, 11.5, 4.5),
                s(&rect, 21.0, 4.5), s(&rect, 21.0, 19.0), s(&rect, 3.0, 19.0),
            ];
            let mut all = pts.clone();
            all.push(pts[0]);
            p.add(egui::Shape::line(all, st));
        }
        Icon::Refresh => {
            let c = s(&rect, 12.0, 12.0);
            let r = rect.width() * 7.0 / 24.0;
            let mut pts = Vec::new();
            for i in 0..=20 {
                let a = std::f32::consts::PI * 2.0 * (i as f32 / 20.0) - 0.6;
                pts.push(egui::pos2(c.x + r * a.cos(), c.y + r * a.sin()));
            }
            p.add(egui::Shape::line(pts, st));
            let tip = s(&rect, 12.0 + 7.0 * (-0.6f32).cos(), 12.0 + 7.0 * (-0.6f32).sin());
            p.add(egui::Shape::line(vec![
                egui::pos2(tip.x - 3.0, tip.y - 2.0), tip,
                egui::pos2(tip.x + 2.0, tip.y - 3.0),
            ], st));
        }
        Icon::Search => {
            let c = s(&rect, 10.5, 10.5);
            let r = rect.width() * 6.0 / 24.0;
            p.circle_stroke(c, r, st);
            p.line_segment([s(&rect, 15.0, 15.0), s(&rect, 20.0, 20.0)], st2);
        }
        Icon::Shield => {
            let pts = vec![
                s(&rect, 12.0, 3.0), s(&rect, 20.0, 6.5), s(&rect, 19.0, 14.0),
                s(&rect, 12.0, 21.0), s(&rect, 5.0, 14.0), s(&rect, 4.0, 6.5),
            ];
            let mut all = pts.clone();
            all.push(pts[0]);
            p.add(egui::Shape::line(all, st));
        }
        Icon::Chart => {
            p.add(egui::Shape::line(vec![s(&rect, 4.0, 4.0), s(&rect, 4.0, 20.0), s(&rect, 20.0, 20.0)], st));
            p.rect_stroke(egui::Rect::from_two_pos(s(&rect, 6.5, 12.0), s(&rect, 9.0, 20.0)), 0.0, st);
            p.rect_stroke(egui::Rect::from_two_pos(s(&rect, 11.0, 8.0), s(&rect, 13.5, 20.0)), 0.0, st);
            p.rect_stroke(egui::Rect::from_two_pos(s(&rect, 15.5, 14.0), s(&rect, 18.0, 20.0)), 0.0, st);
        }
        Icon::Filter => {
            let pts = vec![
                s(&rect, 4.0, 5.0), s(&rect, 20.0, 5.0), s(&rect, 14.0, 12.0),
                s(&rect, 14.0, 19.0), s(&rect, 10.0, 21.0), s(&rect, 10.0, 12.0),
            ];
            let mut all = pts.clone();
            all.push(pts[0]);
            p.add(egui::Shape::line(all, st));
        }
        Icon::Info => {
            let c = s(&rect, 12.0, 12.0);
            let r = rect.width() * 8.5 / 24.0;
            p.circle_stroke(c, r, st);
            p.line_segment([s(&rect, 12.0, 11.0), s(&rect, 12.0, 16.0)], st);
            p.circle_filled(s(&rect, 12.0, 7.8), w * 0.6, color);
        }
        Icon::Check => {
            p.add(egui::Shape::line(vec![s(&rect, 4.5, 12.5), s(&rect, 9.5, 17.5), s(&rect, 19.0, 7.0)], st2));
        }
        Icon::X => {
            p.line_segment([s(&rect, 6.0, 6.0), s(&rect, 18.0, 18.0)], st2);
            p.line_segment([s(&rect, 18.0, 6.0), s(&rect, 6.0, 18.0)], st2);
        }
        Icon::Alert => {
            let pts = vec![s(&rect, 12.0, 4.0), s(&rect, 21.0, 19.0), s(&rect, 3.0, 19.0)];
            let mut all = pts.clone();
            all.push(pts[0]);
            p.add(egui::Shape::line(all, st));
            p.line_segment([s(&rect, 12.0, 9.5), s(&rect, 12.0, 14.5)], st);
            p.circle_filled(s(&rect, 12.0, 17.0), w * 0.55, color);
        }
        Icon::Scan => {
            let k = 5.0;
            p.add(egui::Shape::line(vec![s(&rect, 3.0, k), s(&rect, 3.0, 3.0), s(&rect, k, 3.0)], st));
            p.add(egui::Shape::line(vec![s(&rect, 24.0 - k, 3.0), s(&rect, 21.0, 3.0), s(&rect, 21.0, k)], st));
            p.add(egui::Shape::line(vec![s(&rect, 21.0, 24.0 - k), s(&rect, 21.0, 21.0), s(&rect, 24.0 - k, 21.0)], st));
            p.add(egui::Shape::line(vec![s(&rect, k, 21.0), s(&rect, 3.0, 21.0), s(&rect, 3.0, 24.0 - k)], st));
            p.line_segment([s(&rect, 7.0, 12.0), s(&rect, 17.0, 12.0)], st2);
        }
        Icon::Terminal => {
            p.rect_stroke(egui::Rect::from_two_pos(s(&rect, 3.0, 5.0), s(&rect, 21.0, 19.0)), 1.0, st);
            p.add(egui::Shape::line(vec![s(&rect, 6.5, 9.0), s(&rect, 9.5, 12.0), s(&rect, 6.5, 15.0)], st));
            p.line_segment([s(&rect, 12.5, 15.0), s(&rect, 16.0, 15.0)], st);
        }
        Icon::Table => {
            p.rect_stroke(egui::Rect::from_two_pos(s(&rect, 3.0, 5.0), s(&rect, 21.0, 19.0)), 1.0, st);
            p.line_segment([s(&rect, 3.0, 10.5), s(&rect, 21.0, 10.5)], st);
            p.line_segment([s(&rect, 10.0, 5.0), s(&rect, 10.0, 19.0)], st);
        }
        Icon::Activity => {
            p.add(egui::Shape::line(vec![s(&rect,3.0,12.0),s(&rect,7.0,12.0),s(&rect,10.0,5.0),s(&rect,14.0,19.0),s(&rect,17.0,12.0),s(&rect,21.0,12.0)], st));
        }
        Icon::Save => {
            p.rect_stroke(egui::Rect::from_two_pos(s(&rect,4.0,4.0),s(&rect,20.0,20.0)),1.0,st);
            p.rect_stroke(egui::Rect::from_two_pos(s(&rect,8.0,4.0),s(&rect,16.0,9.0)),0.0,st);
            p.rect_stroke(egui::Rect::from_two_pos(s(&rect,7.0,14.0),s(&rect,17.0,20.0)),0.0,st);
        }
        Icon::List => {
            for y in [6.0,12.0,18.0] {
                p.circle_filled(s(&rect,5.0,y), w*0.7, color);
                p.line_segment([s(&rect,9.0,y),s(&rect,20.0,y)], st);
            }
        }
        Icon::Globe => {
            let c=s(&rect,12.0,12.0); let r=rect.width()*8.5/24.0;
            p.circle_stroke(c,r,st);
            p.line_segment([s(&rect,3.5,12.0),s(&rect,20.5,12.0)],st);
            p.add(egui::Shape::line(vec![s(&rect,12.0,3.5),s(&rect,8.5,8.0),s(&rect,8.5,16.0),s(&rect,12.0,20.5),s(&rect,15.5,16.0),s(&rect,15.5,8.0),s(&rect,12.0,3.5)],st));
        }
        Icon::Calc => {
            p.rect_stroke(egui::Rect::from_two_pos(s(&rect,5.0,3.0),s(&rect,19.0,21.0)),1.0,st);
            p.line_segment([s(&rect,8.0,7.5),s(&rect,16.0,7.5)],st2);
            for (x,y) in [(8.5,12.0),(12.0,12.0),(15.5,12.0),(8.5,16.0),(12.0,16.0),(15.5,16.0)] {
                p.circle_filled(s(&rect,x,y), w*0.65, color);
            }
        }
        Icon::FileText => {
            p.add(egui::Shape::line(vec![s(&rect,6.0,3.0),s(&rect,15.0,3.0),s(&rect,19.0,7.0),s(&rect,19.0,21.0),s(&rect,6.0,21.0),s(&rect,6.0,3.0)],st));
            p.line_segment([s(&rect,9.0,12.0),s(&rect,16.0,12.0)],st);
            p.line_segment([s(&rect,9.0,16.0),s(&rect,16.0,16.0)],st);
        }
        Icon::Compare => {
            p.rect_stroke(egui::Rect::from_two_pos(s(&rect,3.0,5.0),s(&rect,10.0,19.0)),0.0,st);
            p.rect_stroke(egui::Rect::from_two_pos(s(&rect,14.0,5.0),s(&rect,21.0,19.0)),0.0,st);
            p.line_segment([s(&rect,5.0,9.0),s(&rect,8.0,9.0)],st);
            p.line_segment([s(&rect,16.0,13.0),s(&rect,19.0,13.0)],st);
        }
        Icon::Refresh2 => {
            p.add(egui::Shape::line(vec![s(&rect,5.0,8.0),s(&rect,17.0,8.0)],st));
            p.add(egui::Shape::line(vec![s(&rect,14.0,5.0),s(&rect,17.5,8.0),s(&rect,14.0,11.0)],st));
            p.add(egui::Shape::line(vec![s(&rect,19.0,16.0),s(&rect,7.0,16.0)],st));
            p.add(egui::Shape::line(vec![s(&rect,10.0,13.0),s(&rect,6.5,16.0),s(&rect,10.0,19.0)],st));
        }
    }
}

/// 一个带图标的文字按钮，图标是现画的，不用图片资源。
pub fn icon_button(ui: &mut egui::Ui, icon: Icon, text: &str) -> bool {
    icon_button_ex(ui, icon, text, false)
}

/// primary 传 true 我就给强调色边框加中性底，留给「运行」这种主操作按钮用，不铺实底。
pub fn icon_button_ex(ui: &mut egui::Ui, icon: Icon, text: &str, primary: bool) -> bool {
    let font = egui::TextStyle::Button.resolve(ui.style());
    let galley = ui.painter().layout_no_wrap(text.to_owned(), font, egui::Color32::PLACEHOLDER);
    let icon_size = 15.0;
    let pad = ui.spacing().button_padding;
    let h = ui.spacing().interact_size.y.max(galley.size().y + pad.y * 2.0);
    let w = pad.x * 2.0 + icon_size + 5.0 + galley.size().x;
    let (rect, resp) = ui.allocate_exact_size(egui::vec2(w, h), egui::Sense::click());
    let v = ui.style().interact(&resp);
    let (bg, fg, stroke) = if primary {
        // 主按钮强调色实底白字（VS Code 式），只此一处铺色
        (crate::theme::accent(ui.visuals().dark_mode), egui::Color32::WHITE,
         egui::Stroke::new(1.0, crate::theme::accent(ui.visuals().dark_mode)))
    } else {
        (v.weak_bg_fill, v.fg_stroke.color, v.bg_stroke)
    };
    ui.painter().rect(rect.expand(v.expansion), v.rounding, bg, stroke);
    let ir = egui::Rect::from_min_size(
        egui::pos2(rect.left() + pad.x, rect.center().y - icon_size / 2.0),
        egui::vec2(icon_size, icon_size),
    );
    draw(ui.painter(), icon, ir, fg);
    let gal = galley;
    ui.painter().galley(
        egui::pos2(ir.right() + 5.0, rect.center().y - gal.size().y / 2.0),
        gal,
        fg,
    );
    resp.clicked()
}

/// 每个工具一个图标，侧栏和标题区共用。
pub fn tool_icon(id: &str) -> Icon {
    match id {
        "crc_compare" => Icon::Compare,
        "crc_trend" => Icon::Chart,
        "ping_check" => Icon::Activity,
        "host_scan" => Icon::Scan,
        "iface_collect" => Icon::List,
        "iface_desc" => Icon::FileText,
        "batch_backup" => Icon::Save,
        "ip_extract" => Icon::Filter,
        "ip_calc" => Icon::Calc,
        "session_extract" => Icon::Terminal,
        "session_rename" => Icon::FileText,
        "session_sync" => Icon::Refresh2,
        "zte_check" => Icon::Shield,
        "demo_scan" => Icon::Search,
        _ => Icon::Layers,
    }
}
