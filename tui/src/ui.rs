//! The window: the conversation, the message box under it, and what it works with on the right when there is room.

use crate::app::{App, Picker, COMMANDS};
use crate::brand;
use crate::loomi::{self, Size};
use crate::markdown;
use crate::task::{plan, running, text, Live, Step};
use crate::theme::ACTIVE as T;
use ratatui::layout::{Constraint, Layout, Margin, Rect};
use ratatui::style::{Color, Modifier, Style};
use ratatui::text::{Line, Span};
use ratatui::widgets::{Block, BorderType, Clear, Paragraph};
use ratatui::Frame;
use serde_json::Value;
use std::collections::HashMap;
use unicode_width::{UnicodeWidthChar, UnicodeWidthStr};

const WIDE: u16 = 110;
const SPINNER: [&str; 8] = ["⣾", "⣽", "⣻", "⢿", "⡿", "⣟", "⣯", "⣷"];

/// A time that runs, as 3.6s or 2m 5s.
fn elapsed(seconds: f64) -> String {
    let s = seconds.max(0.0);
    if s < 60.0 {
        format!("{s:.1}s")
    } else {
        format!("{}m {}s", (s / 60.0) as u64, s as u64 % 60)
    }
}

/// Lines of finished turns, which do not change until the conversation is read again.
#[derive(Default)]
pub struct Drawn {
    of: (u64, usize),
    turns: HashMap<String, Vec<Line<'static>>>,
}

fn fg(c: Color) -> Style {
    Style::new().fg(c)
}

fn bold(c: Color) -> Style {
    fg(c).add_modifier(Modifier::BOLD)
}

fn span(s: impl Into<String>, style: Style) -> Span<'static> {
    Span::styled(s.into(), style)
}

/// Break text at spaces, and inside a word that is longer than a line.
fn wrap(s: &str, width: usize) -> Vec<String> {
    let width = width.max(1);
    let mut out = Vec::new();
    for line in s.lines() {
        let (mut now, mut used) = (String::new(), 0);
        for word in line.split_inclusive(' ') {
            if used > 0 && used + word.trim_end().width() > width {
                out.push(std::mem::take(&mut now));
                used = 0;
            }
            for c in word.chars() {
                let w = c.width().unwrap_or(0);
                if c == ' ' && used + w > width {
                    continue; // a space at the end of a full line is not carried to the next
                }
                if used + w > width {
                    out.push(std::mem::take(&mut now));
                    used = 0;
                }
                now.push(c);
                used += w;
            }
        }
        out.push(now);
    }
    out
}

/// One line, cut with an ellipsis.
fn cut(s: &str, width: usize) -> String {
    let s = s.replace('\n', " ");
    if s.width() <= width {
        return s;
    }
    let mut used = 1;
    let kept = s.chars().take_while(|c| {
        used += c.width().unwrap_or(0);
        used <= width
    });
    kept.collect::<String>() + "…"
}

fn short(n: f64) -> String {
    match n {
        n if n >= 1e6 => format!("{:.1}M", n / 1e6),
        n if n >= 1e4 => format!("{:.0}k", n / 1e3),
        n if n >= 1e3 => format!("{:.1}k", n / 1e3),
        n => format!("{n:.0}"),
    }
}

fn model_title(name: &str) -> &str {
    if name == "auto" {
        return "Automatic";
    }
    name.split_once('/').map_or(name, |(_, m)| m)
}

#[cfg(test)]
pub fn draw(f: &mut Frame, app: &mut App, drawn: &mut Drawn, tick: usize) {
    draw_in(f, f.area(), app, drawn, tick);
}

/// One conversation in a part of the window: a pane of its own when the window is split.
pub fn draw_in(f: &mut Frame, area: Rect, app: &mut App, drawn: &mut Drawn, tick: usize) {
    f.render_widget(Block::new().style(Style::new().bg(T.bg).fg(T.text)), area);
    if area.width < 24 || area.height < 8 {
        // Nothing but this line is drawn, not the picker either: no approval is taken here (App::approvable_here).
        (app.screen_width, app.screen_height) = (0, 0);
        f.render_widget(Paragraph::new("Make this window larger."), area);
        return;
    }
    (app.screen_width, app.screen_height) = (area.width, area.height); // what an approval's title must fit in
    let side = match area.width {
        w if w >= 150 => 42,
        w if w >= WIDE => 36,
        _ => 0,
    };
    let [main, context] = Layout::horizontal([Constraint::Min(0), Constraint::Length(side)]).areas(area);
    let width = main.width as usize;
    let dock = dock(app, width, area.height / 2);
    let [head, body, dock_area, foot] = Layout::vertical([Constraint::Length(1), Constraint::Min(1), Constraint::Length(dock.height), Constraint::Length(1)]).areas(main);
    header(f, app, head, tick);
    if app.session.is_some() {
        conversation(f, app, drawn, body.inner(Margin::new(1, 0)), tick);
    } else {
        home(f, app, body);
    }
    f.render_widget(dock.widget, dock_area);
    if let (Some((x, y)), None, false, true) = (dock.cursor, &app.picker, app.help, app.focused) {
        f.set_cursor_position((dock_area.x + x, dock_area.y + y));
    }
    footer(f, app, foot);
    if side > 0 {
        panel(f, app, context);
    }
    if let Some(picker) = &app.picker {
        pick(f, picker, area);
    }
    if app.help {
        help(f, area, &app.prefix);
    }
}

fn header(f: &mut Frame, app: &App, r: Rect, tick: usize) {
    let light = if !app.problem.is_empty() {
        span("● Offline ", fg(T.error))
    } else if app.info.is_null() {
        span("○ Connecting ", fg(T.muted))
    } else {
        span("● ", fg(T.success))
    };
    let title = app.session.as_ref().map_or("New session", |s| text(s, "title"));
    let name = if app.focused { bold(T.accent) } else { fg(T.muted) };
    let mut line = vec![span(format!(" {} ", brand::text("name")), name), light, span(app.profile.clone(), fg(T.muted)), span("  ", Style::new())];
    let room = (r.width as usize).saturating_sub(line.iter().map(Span::width).sum::<usize>() + 3);
    line.push(span(cut(title, room), if app.focused { bold(T.text) } else { fg(T.muted) }));
    if app.working() || app.busy {
        line.push(span(format!(" {}", SPINNER[tick % SPINNER.len()]), fg(T.info)));
    } else if let Some(moment) = woven(app) {
        line.push(span(" ", Style::new()));
        line.extend(moment);
    }
    f.render_widget(Paragraph::new(Line::from(line)).style(Style::new().bg(if app.focused { T.panel } else { T.bg })), r);
}

/// Loomi says for a moment that the answer is complete: the glyph and the message, or nothing.
fn woven(app: &App) -> Option<Vec<Span<'static>>> {
    let set = &*loomi::SETTINGS;
    let moment = std::time::Duration::from_millis(loomi::completed_ms());
    app.woven.filter(|at| at.elapsed() < moment && (set.figure || set.loom))?;
    let mut out = vec![];
    if set.figure {
        out.push(loomi::glyph("completed", loomi::clock(), set.motion, set.ascii));
        out.push(span(" ", Style::new()));
    }
    if set.loom {
        out.push(span(loomi::message("completed"), fg(T.info)));
    }
    Some(out)
}

fn home(f: &mut Frame, app: &App, r: Rect) {
    let set = &*loomi::SETTINGS;
    let mut lines = vec![];
    // Loomi above the name, as large as the window allows: the welcome size, or the compact one, or none.
    if set.welcome && r.height >= 12 {
        let size = if set.size == "small" || r.height < 20 || r.width < 40 { Size::Compact } else { Size::Welcome };
        lines.extend(loomi::figure(size, "idle", loomi::clock(), set.motion, set.ascii, *loomi::DEPTH));
        lines.push(Line::default());
    }
    lines.extend([Line::from(span(brand::text("name"), bold(T.text))), Line::from(span(brand::text("tagline"), fg(T.info)))]);
    if set.loom {
        lines.push(Line::from(span(loomi::message("idle"), fg(T.accent))));
    }
    lines.push(Line::default());
    if !app.problem.is_empty() {
        lines.push(Line::from(span(app.problem.clone(), fg(T.error))));
    } else if !app.info.is_null() {
        let n = app.models.len();
        lines.push(Line::from(span(
            if n == 0 {
                "No model is ready. Add one with: xnloom provider add".into()
            } else {
                format!("{n} model{} · {} tools · {} skills", if n == 1 { "" } else { "s" }, app.tools.len(), app.skills.len())
            },
            fg(if n == 0 { T.warning } else { T.muted }),
        )));
        lines.push(Line::from(span("Write a message, or / for commands", fg(T.muted))));
    }
    let top = r.height.saturating_sub(lines.len() as u16) / 2;
    let area = Rect { y: r.y + top, height: r.height - top, ..r };
    f.render_widget(Paragraph::new(lines).centered(), area);
}

fn conversation(f: &mut Frame, app: &mut App, drawn: &mut Drawn, r: Rect, tick: usize) {
    let width = r.width as usize;
    if drawn.of != (app.version, width) {
        drawn.of = (app.version, width);
        drawn.turns.clear();
    }
    let mut lines: Vec<Line> = Vec::new();
    let count = app.turns().len();
    for (i, turn) in app.turns().iter().enumerate() {
        let id = text(turn, "id");
        let live = app.live.as_ref().filter(|l| l.id == id);
        if live.is_some() || running(text(turn, "status")) || i + 1 == count {
            lines.extend(turn_lines(turn, live, width, app.details, tick, i + 1 == count));
        } else {
            lines.extend(drawn.turns.entry(id.into()).or_insert_with(|| turn_lines(turn, None, width, app.details, tick, false)).iter().cloned());
        }
    }
    let hidden = lines.len().saturating_sub(r.height as usize);
    app.scroll = app.scroll.min(hidden);
    let first = hidden - app.scroll;
    let shown: Vec<Line> = lines.into_iter().skip(first).take(r.height as usize).collect();
    f.render_widget(Paragraph::new(shown), r);
    if app.scroll > 0 {
        let note = format!(" {} more lines below ", app.scroll);
        let w = note.width() as u16;
        let at = Rect { x: r.right().saturating_sub(w), y: r.bottom() - 1, width: w.min(r.width), height: 1 };
        f.render_widget(Paragraph::new(note).style(Style::new().bg(T.selection).fg(T.info)), at);
    }
}

/// The status of a running answer with Loomi: its figure beside the loom's line, and the technical step under it. Gives the
/// width the lines after it are indented by.
fn status_lines(live: &Live, what: &str, time: &str, width: usize, tick: usize, out: &mut Vec<Line<'static>>) -> usize {
    let set = &*loomi::SETTINGS;
    let view = live.loom.view(live.clock());
    let (visual, message) = if live.approvals.is_empty() { (view.visual, view.message) } else { ("waiting".into(), loomi::message("waiting").to_string()) };
    let figure = if set.thinking { loomi::figure(Size::Micro, &visual, loomi::clock(), set.motion, set.ascii, *loomi::DEPTH) } else { vec![] };
    let lead = if set.thinking { loomi::width(Size::Micro, set.ascii) + 1 } else { 2 };
    let start = |i: usize| -> Vec<Span<'static>> {
        match figure.get(i) {
            Some(row) => row.spans.iter().cloned().chain([span(" ", Style::new())]).collect(),
            None if i == 0 && !set.thinking => vec![span(format!("{} ", SPINNER[tick % SPINNER.len()]), fg(T.info))],
            None => vec![span(" ".repeat(lead), Style::new())],
        }
    };
    let room = width.saturating_sub(lead + time.chars().count());
    let mut first = start(0);
    if set.loom {
        first.push(span(cut(&message, room), bold(T.info)));
    } else {
        first.push(span(cut(what, room), fg(T.text)));
    }
    first.push(span(time.to_string(), fg(T.muted)));
    out.push(Line::from(first));
    if set.loom && set.technical {
        let mut second = start(1);
        second.push(span(cut(what, width.saturating_sub(lead)), fg(T.muted)));
        out.push(Line::from(second));
    } else if figure.len() > 1 {
        out.push(Line::from(start(1)));
    }
    lead
}

fn turn_lines(turn: &Value, live: Option<&Live>, width: usize, details: bool, tick: usize, last: bool) -> Vec<Line<'static>> {
    let mut out = vec![];
    for (i, line) in wrap(text(turn, "request"), width.saturating_sub(2)).into_iter().enumerate() {
        out.push(Line::from(vec![span(if i == 0 { "› " } else { "  " }, bold(T.accent)), span(line, bold(T.text))]));
    }
    let pictures = turn["images"].as_array().map_or(0, Vec::len);
    if pictures > 0 {
        out.push(Line::from(span(format!("  {pictures} picture{}", if pictures == 1 { "" } else { "s" }), fg(T.muted))));
    }
    out.push(Line::default());
    let steps = live.map_or_else(|| plan(&turn["details"]["plan"]), |l| l.plan.clone());
    plan_lines(&steps, width, &mut out);
    match live {
        Some(live) => live.steps.iter().for_each(|s| step_lines(s, width, details, &mut out)),
        None => {
            for t in turn["details"]["tools"].as_array().into_iter().flatten() {
                let step = Step { tool: text(t, "tool").into(), status: Some(text(t, "status").into()), ..Step::default() };
                step_lines(&step, width, false, &mut out);
            }
        }
    }
    if matches!(out.last(), Some(l) if l.width() > 0) {
        out.push(Line::default());
    }
    for note in live.iter().flat_map(|l| &l.notes) {
        out.push(Line::from(span(cut(note, width), fg(T.warning))));
    }
    let answer = live.map_or(text(turn, "answer"), |l| &l.text);
    if !answer.is_empty() {
        out.extend(markdown::render(answer, width, T.text, 0));
    }
    let made = live.map_or_else(|| turn["details"]["images"].as_array().cloned().unwrap_or_default(), |l| l.images.clone());
    for line in crate::task::pictures(&made) {
        let colour = if line.starts_with("Open it") { T.muted } else { T.success };
        out.extend(wrap(&line, width).into_iter().map(|l| Line::from(span(l, fg(colour)))));
    }
    if let Some(live) = live.filter(|l| !l.changed.is_empty()) {
        let line = format!("Changed: {}", live.changed.join(", "));
        out.extend(wrap(&line, width).into_iter().map(|l| Line::from(span(l, fg(T.info)))));
    }
    for a in turn["actions"].as_array().into_iter().flatten() {
        let step = Step {
            tool: text(a, "tool").into(),
            about: text(a, "status").into(),
            status: Some(action(text(a, "status")).into()),
            output: text(a, "result").into(),
            ..Step::default()
        };
        step_lines(&step, width, true, &mut out);
    }
    let status = text(turn, "status");
    if live.is_some_and(|l| !l.done) {
        let live = live.unwrap();
        let fallback = if live.steps.iter().any(|s| s.status.is_none()) {
            "Working"
        } else if !live.text.is_empty() {
            "Writing"
        } else {
            "Thinking"
        };
        let (what, since) = live.now_doing().unwrap_or((if live.now.is_empty() { fallback } else { live.now.as_str() }, live.began));
        let time = if since > 0.0 { format!("  {}", elapsed(live.clock() - since)) } else { String::new() };
        let set = &*loomi::SETTINGS;
        let lead = if set.thinking || set.loom {
            status_lines(live, what, &time, width, tick, &mut out)
        } else {
            let room = width.saturating_sub(2 + time.chars().count());
            out.push(Line::from(vec![span(format!("{} ", SPINNER[tick % SPINNER.len()]), fg(T.info)), span(cut(what, room), fg(T.text)), span(time, fg(T.muted))]));
            2
        };
        let who = [live.agent.clone(), if live.model.is_empty() { String::new() } else { model_title(&live.model).to_string() }]
            .into_iter()
            .filter(|w| !w.is_empty())
            .collect::<Vec<_>>()
            .join(" · ");
        if !who.is_empty() {
            out.push(Line::from(span(cut(&format!("{}{who}", " ".repeat(lead)), width), fg(T.muted))));
        }
    } else if !running(status) {
        let ended = match status {
            "partial" => "Not complete".to_string(),
            "failed" => "Failed".to_string(),
            "cancelled" => "Stopped".to_string(),
            "interrupted" => format!("Interrupted: {} was closed while this ran", brand::text("name")),
            _ => String::new(),
        };
        if !ended.is_empty() && last && status != "cancelled" && loomi::SETTINGS.loom {
            let set = &*loomi::SETTINGS;
            let mut line = if set.figure { vec![loomi::glyph("error", 0, false, set.ascii), span(" ", Style::new())] } else { vec![] };
            line.push(span(loomi::message("error"), bold(T.error)));
            out.push(Line::from(line));
        }
        if !ended.is_empty() {
            let reason = text(turn, "reason");
            let line = if reason.is_empty() || status == "cancelled" { ended.clone() } else { format!("{ended}: {reason}") };
            out.extend(wrap(&line, width).into_iter().map(|l| Line::from(span(l, fg(if status == "failed" { T.error } else { T.warning })))));
            out.push(Line::from(span("/continue goes on from here", fg(T.muted))));
        }
        let mut facts = vec![model_title(text(turn, "model")).to_string()];
        if let Some(speed) = turn["usage"]["tokens_per_second"].as_f64() {
            facts.push(format!("{speed:.0} tokens/s"));
        }
        facts.retain(|x| !x.is_empty());
        out.push(Line::from(span(facts.join(" · "), fg(T.muted))));
    }
    out.push(Line::default());
    out
}

fn action(status: &str) -> &str {
    match status {
        "approved" | "executing" => "",
        other => other,
    }
}

/// The steps the assistant planned, with how far it got.
fn plan_lines(steps: &[(String, String)], width: usize, out: &mut Vec<Line<'static>>) {
    if steps.is_empty() {
        return;
    }
    let done = steps.iter().filter(|(_, s)| s == "done").count();
    out.push(Line::from(vec![span("Plan ", bold(T.text)), span(format!("{done} of {} done", steps.len()), fg(T.muted))]));
    for (what, status) in steps {
        let (mark, colour) = match status.as_str() {
            "done" => ("✓", T.success),
            "active" => ("▸", T.info),
            _ => ("·", T.muted),
        };
        out.push(Line::from(vec![span(format!("{mark} "), fg(colour)), span(cut(what, width.saturating_sub(2)), fg(if status == "done" { T.muted } else { T.text }))]));
    }
    out.push(Line::default());
}

fn step_lines(step: &Step, width: usize, details: bool, out: &mut Vec<Line<'static>>) {
    let (mark, colour) = match step.status.as_deref() {
        Some("executed") => ("✓", T.success),
        None | Some("") => ("…", T.info),
        Some(_) => ("✗", T.error),
    };
    let tool = step.tool.replace('_', " ");
    let room = width.saturating_sub(tool.width() + 4);
    out.push(Line::from(vec![span(format!("{mark} "), fg(colour)), span(tool, fg(T.text)), span(format!("  {}", cut(&step.about, room)), fg(T.muted))]));
    // The output of a running command is shown as it comes; that of a finished step when details are on.
    let most = if details { 40 } else { 6 };
    if (details || step.status.is_none()) && !step.output.trim().is_empty() {
        let all = wrap(&step.output, width.saturating_sub(4));
        let from = all.len().saturating_sub(most);
        if from > 0 {
            out.push(Line::from(span(format!("  │ … {from} lines before"), fg(T.muted))));
        }
        out.extend(all.into_iter().skip(from).map(|l| Line::from(vec![span("  │ ", fg(T.border)), span(l, fg(T.muted))])));
    }
}

struct Dock<'a> {
    widget: Paragraph<'a>,
    height: u16,
    cursor: Option<(u16, u16)>,
}

/// The message box, or the question that waits for an answer.
fn dock(app: &App, width: usize, most: u16) -> Dock<'static> {
    let block =
        |title: String, colour: Color| Block::bordered().border_type(BorderType::Rounded).border_style(fg(colour)).title(span(title, bold(colour))).style(Style::new().bg(T.panel));
    let inner = width.saturating_sub(4).max(1);
    let most = most.max(4) as usize;
    let open = app.approvals();
    if let Some(ask) = open.first() {
        let mut lines: Vec<Line> = wrap(text(ask, "reason"), inner).into_iter().map(|l| Line::from(span(format!(" {l}"), fg(T.text)))).collect();
        let diff = text(&ask["preview"], "diff");
        let body = match ask["arguments"]["command"].as_str() {
            _ if !diff.is_empty() => diff.to_string(),
            Some(command) => command.to_string(),
            None => serde_json::to_string_pretty(&ask["arguments"]).unwrap_or_default(),
        };
        let body = wrap(&body, inner);
        let room = most.saturating_sub(lines.len() + 3).max(1);
        // Nothing is left out in silence: what does not fit is counted.
        let shown = if body.len() > room { room.saturating_sub(1) } else { body.len() };
        for l in &body[..shown] {
            let style = match l.chars().next() {
                Some('+') if !diff.is_empty() => fg(T.success).bg(T.diff_add),
                Some('-') if !diff.is_empty() => fg(T.error).bg(T.diff_del),
                _ => fg(T.info),
            };
            lines.push(Line::from(span(format!(" {l}"), style)));
        }
        if shown < body.len() {
            lines.push(Line::from(span(format!(" … {} more lines are not shown: make the window taller to see them", body.len() - shown), fg(T.warning))));
        }
        let mut keys = vec![span(" Alt+Y", bold(T.success)), span(" yes, once   ", fg(T.text))];
        if let Some(rule) = ask["rule"].as_str() {
            keys.extend([span("Alt+A", bold(T.success)), span(format!(" always: {}   ", cut(rule, 30)), fg(T.text))]);
        }
        keys.extend([span("Alt+N", bold(T.error)), span(" no", fg(T.text))]);
        lines.push(Line::from(keys));
        let more = if open.len() > 1 { format!(", 1 of {}", open.len()) } else { String::new() };
        let title = format!(" May it use {} on {}{more}? ", text(ask, "tool").replace('_', " "), text(ask, "where"));
        let height = lines.len() as u16 + 2;
        return Dock { widget: Paragraph::new(lines).block(block(cut(&title, inner), T.warning)), height, cursor: None };
    }
    // The box grows with the text, and follows the cursor when it cannot grow more.
    let (mut rows, mut row, mut column) = (vec![String::new()], 0, 0);
    let mut used = 0;
    for (i, c) in app.input.iter().chain(&[' ']).enumerate() {
        let w = c.width().unwrap_or(0);
        if used + w > inner.saturating_sub(1) {
            rows.push(String::new());
            used = 0;
        }
        if i == app.cursor {
            (row, column) = (rows.len() - 1, used);
        }
        if *c == '\n' {
            rows.push(String::new());
            used = 0;
        } else {
            rows.last_mut().unwrap().push(*c);
            used += w;
        }
    }
    let visible = rows.len().min(most.saturating_sub(2)).max(1);
    let from = (row + 1).saturating_sub(visible);
    let lines: Vec<Line> = if app.input.is_empty() {
        vec![Line::from(span(format!(" Ask {} anything…", brand::text("name")), fg(T.muted)))]
    } else {
        rows.into_iter().skip(from).take(visible).map(|l| Line::from(span(format!(" {l}"), fg(T.text)))).collect()
    };
    let files = app.attached.iter().map(|(n, _)| n.as_str()).collect::<Vec<_>>().join(", ");
    let title = if app.replace.is_some() {
        " Change the message: what followed it is replaced. Esc leaves it ".to_string()
    } else if !files.is_empty() {
        format!(" With {files} · /attach alone removes them ")
    } else {
        String::new()
    };
    let height = lines.len() as u16 + 2;
    Dock {
        widget: Paragraph::new(lines).block(block(cut(&title, inner), if app.replace.is_some() { T.warning } else { T.accent })),
        height,
        cursor: Some((column as u16 + 2, (row - from) as u16 + 1)),
    }
}

fn footer(f: &mut Frame, app: &App, r: Rect) {
    let width = r.width as usize;
    let line = if !app.toast.is_empty() {
        Line::from(span(cut(&format!(" {}", app.toast), width), fg(T.warning)))
    } else {
        let esc = if app.working() { "Esc stop" } else { "/ commands" };
        let folder =
            app.folder().map_or(if app.can("workspaces") { "no folder open · ".into() } else { String::new() }, |w| format!("{} ({}) · ", text(w, "name"), text(w, "mode")));
        Line::from(span(cut(&format!(" {} · {folder}{esc} · Ctrl+T details · F1 help", model_title(app.chosen_model())), width), fg(T.muted)))
    };
    f.render_widget(Paragraph::new(line).style(Style::new().bg(T.panel)), r);
}

/// A line with words at the left and others at the right edge; the left is cut when both do not fit.
fn spread(left: Span<'static>, right: Vec<Span<'static>>, width: usize) -> Line<'static> {
    let right_width: usize = right.iter().map(|s| s.content.width()).sum();
    let room = width.saturating_sub(right_width + usize::from(right_width > 0));
    let left = Span::styled(cut(&left.content, room), left.style);
    let gap = width.saturating_sub(left.content.width() + right_width);
    let mut spans = vec![left, Span::raw(" ".repeat(gap))];
    spans.extend(right);
    Line::from(spans)
}

/// A name and its value, under the title of a part.
fn fact(key: &str, value: impl Into<String>, width: usize) -> Line<'static> {
    let value = value.into();
    Line::from(vec![span(format!("  {key:<12}"), fg(T.muted)), span(cut(&value, width.saturating_sub(14)), fg(T.text))])
}

/// Text in a part, broken into lines.
/// The project's tests as they were run before the answer (details.checks.tests): a short status, what it means, its colour.
fn tested(tests: &Value) -> Option<(String, String, Color)> {
    let command = text(tests, "command");
    let said = match text(tests, "status") {
        "passed" if tests["by"] == "assistant" => {
            (format!("Tests pass{}: {command}, run by the assistant.", if tests["fixed"] == true { " after one fix" } else { "" }), T.success)
        }
        "passed" if tests["fixed"] == true => (format!("Tests pass after one fix: {command}."), T.success),
        "passed" => (format!("Tests pass: {command}."), T.success),
        "failed" => (format!("Tests fail: {command} ended with {}.", tests["exit_code"]), T.error),
        "not_run" => (format!("Tests not run: {}", text(tests, "reason")), T.warning),
        "unfinished" => (format!("Tests did not finish: {}", text(tests, "reason")), T.warning),
        "none" => ("No tests were found in this project.".to_string(), T.muted),
        _ => return None,
    };
    Some((text(tests, "status").replace('_', " "), said.0, said.1))
}

fn note(text: &str, style: Style, width: usize, most: usize, out: &mut Vec<Line<'static>>) {
    out.extend(wrap(text, width.saturating_sub(2)).into_iter().take(most).map(|l| Line::from(span(format!("  {l}"), style))));
}

/// Short labels side by side, as many to a line as fit.
fn chips(words: &[(String, Style)], width: usize, out: &mut Vec<Line<'static>>) {
    let mut line: Vec<Span<'static>> = vec![Span::raw("  ")];
    let mut used = 2;
    for (word, style) in words {
        let w = word.width() + 2;
        if used > 2 && used + w > width {
            out.push(Line::from(std::mem::replace(&mut line, vec![Span::raw("  ")])));
            used = 2;
        }
        line.push(span(format!(" {} ", cut(word, width.saturating_sub(4))), *style));
        line.push(Span::raw(" "));
        used += w + 1;
    }
    if used > 2 {
        out.push(Line::from(line));
    }
}

fn ms(n: f64) -> String {
    match n {
        n if n < 1000.0 => format!("{n:.0} ms"),
        n if n < 60_000.0 => format!("{:.1} s", n / 1000.0),
        n => format!("{} min {} s", (n / 60_000.0).floor(), (n / 1000.0).round() as u64 % 60),
    }
}

fn pace(n: f64) -> String {
    if n >= 100.0 {
        format!("{n:.0}")
    } else {
        format!("{n:.1}")
    }
}

fn bytes(n: f64) -> String {
    if n < 1_048_576.0 {
        format!("{} kB", (n / 1024.0).ceil())
    } else {
        format!("{:.0} MB", n / 1_048_576.0)
    }
}

fn gb(n: f64) -> String {
    format!("{:.1} GB", n / 1_073_741_824.0)
}

fn dollars(n: f64) -> String {
    match n {
        0.0 => "$0".into(),
        n if n < 0.01 => format!("${n:.4}"),
        n => format!("${n:.2}"),
    }
}

/// The size and the precision a model's name tells, as "35B" and "IQ4_XS". The same rules as ui/src/Context.tsx.
fn size_and_precision(name: &str) -> (Option<String>, Option<String>) {
    let words: Vec<&str> = name.split(['/', '-', ':', ' ']).collect();
    let size = words.iter().find_map(|w| {
        let number = w.strip_suffix(['b', 'B'])?;
        (!number.is_empty() && number.chars().all(|c| c.is_ascii_digit() || c == '.') && number.starts_with(|c: char| c.is_ascii_digit())).then(|| format!("{number}B"))
    });
    let precision = words.iter().find_map(|w| {
        let low = w.to_ascii_lowercase();
        let quantized = |prefix: &str| low.strip_prefix(prefix).is_some_and(|rest| rest.starts_with(|c: char| c.is_ascii_digit()));
        (matches!(low.as_str(), "bf16" | "fp16" | "int8" | "int4") || quantized("q") || quantized("iq")).then(|| w.to_ascii_uppercase())
    });
    (size, precision)
}

type Fits = fn(&Value) -> bool;

/// Groups of tools as the desktop shows them; what fits none is a system tool. The same as TOOL_GROUPS in ui/src/state.ts.
fn tool_groups(tools: &[Value]) -> Vec<(&'static str, Vec<&Value>)> {
    let fits: [(&str, Fits); 5] = [
        ("Shell / Terminal", |t| t["kind"] == "run"),
        ("File System", |t| ["list_files", "read_file", "search_files", "repo_map", "search_code", "write_file", "edit_file"].contains(&text(t, "name"))),
        ("Git", |t| text(t, "name").starts_with("git_") || text(t, "name").starts_with("repo_")),
        ("Web", |t| text(t, "name").starts_with("web_")),
        ("MCP", |t| text(t, "source").starts_with("mcp")),
    ];
    let mut rest: Vec<&Value> = tools.iter().collect();
    let mut groups: Vec<(&'static str, Vec<&Value>)> = fits
        .iter()
        .map(|(name, fit)| {
            let (found, others): (Vec<&Value>, Vec<&Value>) = rest.iter().partition(|t| fit(t));
            rest = others;
            (*name, found)
        })
        .collect();
    groups.push(("System Tools", rest));
    groups.into_iter().filter(|(_, t)| !t.is_empty()).collect()
}

/// One part of the context: its title, a word at the right edge, its lines, and how soon it folds when there is no room.
struct Part {
    title: &'static str,
    aside: Vec<Span<'static>>,
    lines: Vec<Line<'static>>,
    folds: u8,
}

fn yes(v: &Value) -> bool {
    !(v.is_null() || *v == false || *v == "")
}

/// How fast the model answers, as it was measured: by the model server where it reports its own times, else by xnloom's clock.
/// While a call runs, its pace is counted from the pieces that stream in and marked with ≈. Nothing is estimated: what nobody
/// measured is left out. The same as Performance in ui/src/Context.tsx.
fn performance(app: &App, width: usize) -> Part {
    let live = app.live.as_ref().filter(|l| !l.done);
    let turns = app.turns();
    let last = turns.last();
    let counted = turns.iter().rfind(|t| t["usage"].is_object()); // a running turn has no count yet
    let calls: Vec<&Value> = match live {
        Some(l) => l.calls.iter().collect(),
        None => last.and_then(|t| t["details"]["calls"].as_array()).into_iter().flatten().collect(),
    };
    let details = live.map_or_else(|| last.map_or(&Value::Null, |t| &t["details"]), |l| &l.details);
    let usage = live.map_or_else(|| counted.map(|t| &t["usage"]), |l| Some(&l.usage).filter(|u| u.is_object()));
    let call = calls.iter().rfind(|c| !yes(&c["helper"])).copied();
    let going = live.and_then(|l| l.call.as_ref());
    let streamed = going.and_then(|c| c.pace());
    let speed = if going.is_some() {
        streamed
    } else {
        call.and_then(|c| c["gen_tps"].as_f64()).or_else(|| usage.filter(|_| calls.is_empty()).and_then(|u| u["tokens_per_second"].as_f64()))
    };
    let failed = call.is_some_and(|c| c["status"] == "error") && going.is_none();
    let aside = if failed {
        vec![span("failed", fg(T.error))]
    } else if let Some(speed) = speed {
        vec![span(format!("{}{} tok/s", if going.is_some() { "≈ " } else { "" }, pace(speed)), fg(T.info))]
    } else if going.is_some() {
        vec![span("waiting", fg(T.muted))]
    } else {
        vec![]
    };
    let mut lines = vec![];
    let name = going
        .map(|c| format!("{}/{}", c.provider, c.model))
        .or_else(|| call.map(|c| format!("{}/{}", text(c, "provider"), text(c, "model"))))
        .or_else(|| last.map(|t| text(t, "model").to_string()));
    let place = details["where"]["model"].as_str().or_else(|| call.and_then(|c| c["where"].as_str())).unwrap_or("");
    if let Some(name) = name.filter(|n| !n.is_empty() && n != "/") {
        let title = model_title(&name).to_string();
        let room = width.saturating_sub(2);
        let place = if place.is_empty() || title.width() + 3 + place.width() > room { String::new() } else { format!(" · {place}") };
        lines.push(Line::from(vec![span(format!("  {}", cut(&title, room)), fg(T.text)), span(place, fg(T.muted))]));
    }
    if usage.is_some() || !calls.is_empty() || going.is_some() {
        let n = |v: &Value| v.as_f64();
        let mut stat = |key: &str, value: Option<String>| {
            if let Some(value) = value {
                lines.push(fact(key, value, width));
            }
        };
        match going {
            Some(_) => stat(if streamed.is_some() { "Speed, live" } else { "Speed" }, Some(streamed.map_or("…".into(), |s| format!("≈ {} tok/s", pace(s))))),
            None => stat("Speed", Some(speed.map_or("—".into(), |s| format!("{} tok/s", pace(s))))),
        }
        stat("Usual", call.and_then(|c| n(&c["average_tps"])).map(|s| format!("{} tok/s", pace(s))));
        let first = match going {
            Some(c) => Some(c.first.map_or_else(|| format!("{} so far", ms((live.map_or(c.at, |l| l.clock()) - c.at) * 1000.0)), |f| ms((f - c.at) * 1000.0))),
            None => call.and_then(|c| n(&c["ttft_ms"])).map(ms),
        };
        stat("First token", first);
        stat("Prompt", call.filter(|_| going.is_none()).and_then(|c| n(&c["prompt_tps"])).map(|s| format!("{} tok/s", pace(s))));
        stat("In / out", usage.and_then(|u| Some(format!("{} / {}", short(n(&u["input_tokens"])?), short(n(&u["output_tokens"])?)))));
        let time = match live {
            Some(l) => Some(format!("{} so far", ms((l.clock() - l.began) * 1000.0))),
            None => n(&details["total_ms"]).map(ms),
        };
        stat("Time", time);
        stat("Model load", call.filter(|_| going.is_none()).and_then(|c| n(&c["load_ms"])).filter(|&l| l > 0.0).map(ms));
        let own = n(&details["prepare_ms"]).map(|p| p + calls.iter().filter(|c| !yes(&c["helper"])).filter_map(|c| n(&c["harness_ms"])).sum::<f64>());
        stat(brand::text("name"), own.map(ms));
        let gpu = call.map_or(&Value::Null, |c| &c["gpu"]);
        stat("GPU", n(&gpu["percent"]).map(|p| format!("{p:.0}%")));
        stat("VRAM", n(&gpu["memory_used"]).zip(n(&gpu["memory_total"])).filter(|(u, t)| *u > 0.0 && *t > 0.0).map(|(u, t)| format!("{:.1} / {}", u / 1_073_741_824.0, gb(t))));
        if gpu.is_null() {
            let vram = call.and_then(|c| n(&c["vram"]));
            let share = call.and_then(|c| n(&c["size"])).zip(vram).filter(|(size, _)| *size > 0.0).map_or(String::new(), |(size, v)| format!(" ({:.0}%)", 100.0 * v / size));
            stat("In VRAM", vram.map(|v| format!("{}{share}", gb(v))));
        }
        if !calls.is_empty() {
            let local = calls.iter().all(|c| c["local"] == true);
            let priced: Vec<f64> = calls.iter().filter_map(|c| n(&c["cost"])).collect();
            let unpriced = calls.iter().filter(|c| c["local"] != true && c["cost"].is_null() && c["status"] == "ok").count();
            let cost = match (local, unpriced, priced.len()) {
                (true, _, _) => "free (local)".to_string(),
                (_, u, 0) if u > 0 => "not known".into(),
                (_, u, _) => format!("{}{}", dollars(priced.iter().sum()), if u > 0 { " + unknown" } else { "" }),
            };
            stat("Cost", Some(cost));
        }
    } else if live.is_some() {
        note("Waiting for the model.", fg(T.muted), width, 1, &mut lines);
    } else {
        note("Shown after the first answer.", fg(T.muted), width, 1, &mut lines);
    }
    // The context the model sees: of this answer, or of the one before while this one has no count yet.
    let shown = usage.or_else(|| counted.map(|t| &t["usage"]));
    let limit = details["context"]["limit"]
        .as_f64()
        .or_else(|| counted.and_then(|t| t["details"]["context"]["limit"].as_f64()))
        .or_else(|| shown.and_then(|u| u["context_limit"].as_f64()));
    if let Some((used, limit)) = shown.and_then(|u| u["context_tokens"].as_f64()).zip(limit).filter(|(_, l)| *l > 0.0) {
        let part = (100.0 * used / limit).min(100.0);
        lines.push(fact("Context", format!("{} / {}", short(used), short(limit)), width));
        let bar = width.saturating_sub(2);
        let full = ((part / 100.0) * bar as f64).round() as usize;
        let tone = if part > 95.0 {
            T.error
        } else if part > 85.0 {
            T.warning
        } else {
            T.accent
        };
        lines.push(Line::from(vec![Span::raw("  "), span("━".repeat(full), fg(tone)), span("━".repeat(bar - full), fg(T.border))]));
    }
    Part { title: "Performance", aside, lines, folds: 9 }
}

/// The agents of the harness and what each does now (capability agents_live), as the desktop's Agents part shows them: the
/// busy ones first, each with its step on a second line.
fn crew_part(crew: &[Value], chosen: &str, width: usize) -> Part {
    let busy = |a: &Value| matches!(text(a, "state"), "working" | "waiting" | "queued");
    let working = crew.iter().filter(|a| busy(a)).count();
    let mut lines = vec![];
    for (i, a) in crew.iter().enumerate() {
        if i >= 6 && !busy(a) {
            lines.push(Line::from(span(format!("  +{} more", crew.len() - i), fg(T.muted))));
            break;
        }
        let state = text(a, "state");
        let (mark, colour, word) = match state {
            "working" => ("◐ ", T.accent, "working"),
            "waiting" => ("● ", T.warning, "waits for you"),
            "queued" => ("○ ", T.accent, "queued"),
            "failed" => ("● ", T.error, "failed"),
            "off" => ("○ ", T.muted, "off"),
            _ => ("● ", T.success, "ready"),
        };
        let title = if text(a, "title").is_empty() { text(a, "name") } else { text(a, "title") };
        let on = a["name"] == chosen;
        let room = width.saturating_sub(4 + word.width());
        let name = cut(title, room);
        let gap = width.saturating_sub(4 + name.width() + word.width());
        lines.push(Line::from(vec![
            span(format!("  {mark}"), fg(colour)),
            span(name, if on { bold(T.text) } else { fg(T.text) }),
            span(" ".repeat(gap), Style::new()),
            span(word, fg(if busy(a) || state == "failed" { colour } else { T.muted })),
        ]));
        let doing = match state {
            "failed" => text(a, "problem").to_string(),
            _ if busy(a) => {
                let step = text(&a["step"], "text");
                if step.is_empty() {
                    text(&a["task"], "title").to_string()
                } else {
                    step.to_string()
                }
            }
            _ => String::new(),
        };
        if !doing.is_empty() {
            lines.push(Line::from(span(format!("    {}", cut(&doing, width.saturating_sub(4))), fg(T.muted))));
        }
    }
    if crew.is_empty() {
        lines.push(Line::from(span("  This harness has no agents.", fg(T.muted))));
    }
    let aside = if working > 0 { span(format!("{working} working"), fg(T.success)) } else { span(crew.len().to_string(), fg(T.muted)) };
    Part { title: "Agents", aside: vec![aside], lines, folds: 2 }
}

/// What the assistant works with, as the desktop shows it: parts that fold, with the most useful kept open when the window is low.
fn panel(f: &mut Frame, app: &App, r: Rect) {
    let block = Block::bordered().border_type(BorderType::Rounded).border_style(fg(T.border)).title(span(" Context ", bold(T.info))).style(Style::new().bg(T.panel));
    let inner = block.inner(r).inner(Margin::new(1, 0));
    f.render_widget(block, r);
    let width = inner.width as usize;
    let online = !app.info.is_null() && app.problem.is_empty();
    let light = if !app.problem.is_empty() {
        T.error
    } else if online {
        T.success
    } else {
        T.muted
    };
    let mut lines: Vec<Line> = vec![
        Line::from(vec![span("● ", fg(light)), span(if app.remote { "Connected Mode" } else { "Standalone Mode" }, bold(T.text))]),
        Line::from(span(
            format!("  {}", cut(&if app.remote { format!("Using the harness of {}", app.profile) } else { "Everything runs on this computer".into() }, width.saturating_sub(2))),
            fg(T.muted),
        )),
    ];
    let mut parts: Vec<Part> = vec![];

    let mut harness = vec![];
    note(if app.profile.is_empty() { "This computer" } else { &app.profile }, fg(T.text), width, 1, &mut harness);
    if !text(&app.info, "user").is_empty() {
        harness.push(fact("User", text(&app.info, "user"), width));
    }
    if !text(&app.info, "version").is_empty() {
        harness.push(fact("Version", text(&app.info, "version"), width));
    }
    note(&app.problem, fg(T.error), width, 3, &mut harness);
    let state = if !app.problem.is_empty() {
        span("Offline", fg(T.error))
    } else if online {
        span("Online", fg(T.success))
    } else {
        span("Connecting", fg(T.muted))
    };
    parts.push(Part { title: "Harness", aside: vec![span("● ", state.style), state], lines: harness, folds: 3 });

    let name = app.chosen_model();
    let model = app.models.iter().find(|m| m["name"] == name);
    let mut lines_model = vec![];
    note(model_title(name), bold(T.text), width, 1, &mut lines_model);
    if name == "auto" {
        note("The best available for each request", fg(T.muted), width, 2, &mut lines_model);
    }
    if let Some(model) = model {
        let (size, precision) = size_and_precision(name);
        let chip = Style::new().bg(T.key_bg).fg(T.text);
        let words: Vec<(String, Style)> =
            [size, precision, model["context"].as_f64().map(|c| format!("{} context", short(c))), (model["vision"] == true).then(|| "sees pictures".into())]
                .into_iter()
                .flatten()
                .map(|w| (w, chip))
                .collect();
        chips(&words, width, &mut lines_model);
    }
    let routing = app.live.as_ref().filter(|l| !l.done).map_or_else(|| app.turns().last().map_or(&Value::Null, |t| &t["details"]["routing"]), |l| &l.details["routing"]);
    note(text(routing, "reason"), fg(T.muted), width, 2, &mut lines_model);
    let place = model.map_or(String::new(), |m| if m["local"] == true { "local".into() } else { "remote".into() });
    parts.push(Part { title: "Model", aside: vec![span(place, fg(T.muted))], lines: lines_model, folds: 8 });

    parts.push(performance(app, width));

    if let Some(crew) = &app.crew {
        parts.push(crew_part(crew, app.chosen_agent(), width));
    } else if !app.agents.is_empty() {
        let chosen = app.chosen_agent();
        let mut agents: Vec<Line> = app
            .agents
            .iter()
            .take(6)
            .map(|a| {
                let on = a["name"] == chosen;
                let title = if text(a, "title").is_empty() { text(a, "name") } else { text(a, "title") };
                Line::from(vec![
                    span(if on { "  ● " } else { "  ○ " }, fg(if on { T.accent } else { T.muted })),
                    span(cut(title, width.saturating_sub(4)), fg(if on { T.text } else { T.muted })),
                ])
            })
            .collect();
        if app.agents.len() > 6 {
            agents.push(Line::from(span(format!("  +{} more: /assistant", app.agents.len() - 6), fg(T.muted))));
        }
        parts.push(Part { title: "Assistants", aside: vec![span(app.agents.len().to_string(), fg(T.muted))], lines: agents, folds: 2 });
    }

    let folder = app.folder();
    if app.can("workspaces") {
        let mut lines_folder = vec![];
        match folder {
            Some(w) => {
                let mode = text(w, "mode");
                lines_folder.push(Line::from(vec![
                    span(format!("  {}", cut(text(w, "name"), width.saturating_sub(4 + mode.width()))), bold(T.text)),
                    span(format!("  {mode}"), fg(T.muted)),
                ]));
                note(&cut(text(w, "path"), width.saturating_sub(2)), fg(T.muted), width, 1, &mut lines_folder);
            }
            None => {
                note("No folder is open. The assistant then works without files.", fg(T.muted), width, 3, &mut lines_folder);
                lines_folder.push(Line::from(vec![span("  /folder", fg(T.accent)), span(" chooses one", fg(T.muted))]));
            }
        }
        parts.push(Part { title: "Workspace", aside: if folder.is_some() { vec![] } else { vec![span("none", fg(T.muted))] }, lines: lines_folder, folds: 5 });
    }

    let groups = tool_groups(&app.tools);
    let mut lines_tools: Vec<Line> = groups
        .iter()
        .map(|(group, tools)| {
            let count = if *group == "MCP" { tools.iter().map(|t| text(t, "source")).collect::<std::collections::HashSet<_>>().len() } else { tools.len() };
            spread(span(format!("  • {group}"), fg(T.text)), vec![span(count.to_string(), fg(T.muted))], width)
        })
        .collect();
    if groups.is_empty() {
        note("No tools.", fg(T.muted), width, 1, &mut lines_tools);
    } else if folder.is_none() && app.can("workspaces") && groups.iter().any(|(g, _)| matches!(*g, "Shell / Terminal" | "File System" | "Git")) {
        note("Shell, files and Git are used when a folder is open.", fg(T.muted), width, 2, &mut lines_tools);
    }
    parts.push(Part { title: "Tools", aside: vec![span(app.tools.len().to_string(), fg(T.muted))], lines: lines_tools, folds: 1 });

    if app.can("skills") {
        let details = app.live.as_ref().filter(|l| !l.done).map_or_else(|| app.turns().last().map_or(&Value::Null, |t| &t["details"]), |l| &l.details);
        let used: Vec<(String, Style)> =
            details["skills"].as_array().into_iter().flatten().filter_map(Value::as_str).map(|s| (s.to_string(), Style::new().bg(T.key_bg).fg(T.info))).collect();
        let mut lines_skills = vec![];
        if used.is_empty() {
            note("None used in this answer.", fg(T.muted), width, 1, &mut lines_skills);
        } else {
            chips(&used, width, &mut lines_skills);
        }
        let active = app.skills.iter().filter(|k| k["enabled"] != false).count();
        parts.push(Part { title: "Skills", aside: vec![span(format!("{active} active"), fg(T.muted))], lines: lines_skills, folds: 6 });
    }

    let details = app.live.as_ref().filter(|l| !l.done).map_or_else(|| app.turns().last().map_or(&Value::Null, |t| &t["details"]), |l| &l.details);
    if let Some((status, said, colour)) = tested(&details["checks"]["tests"]) {
        let mut lines_checks = vec![];
        note(&said, fg(colour), width, 3, &mut lines_checks);
        parts.push(Part { title: "Checks", aside: vec![span(status, fg(colour))], lines: lines_checks, folds: 3 });
    }

    if app.can("memory") {
        let facts = app.memory.len();
        let mut lines_memory = vec![
            fact("Workspace", folder.map_or("none open", |w| text(w, "name")), width),
            fact("Sessions", format!("{}{}", app.sessions.len(), if app.sessions.len() == 100 { "+" } else { "" }), width),
            fact("Long-term", format!("{facts} fact{}", if facts == 1 { "" } else { "s" }), width),
        ];
        if let Some(size) = app.memory_size {
            lines_memory.push(fact("Size", bytes(size), width));
        }
        parts.push(Part { title: "Memory", aside: vec![span("on", fg(T.success))], lines: lines_memory, folds: 4 });
    }

    // While it works, its steps get the room that is left, and at least a few lines of it.
    let steps = app.live.as_ref().filter(|l| !l.steps.is_empty());
    let room = (inner.height as usize).saturating_sub(lines.len() + steps.map_or(0, |l| 2 + l.steps.len().min(6)));
    let height = |parts: &[Part], open: &[bool]| -> usize {
        (0..parts.len()).map(|i| usize::from(open[i] || i == 0 || open[i - 1]) + 1 + if open[i] { parts[i].lines.len() } else { 0 }).sum()
    };
    let mut open = vec![true; parts.len()];
    let mut order: Vec<usize> = (0..parts.len()).collect();
    order.sort_by_key(|&i| parts[i].folds);
    for i in order {
        if height(&parts, &open) <= room {
            break;
        }
        open[i] = false;
    }
    for (i, part) in parts.into_iter().enumerate() {
        if open[i] || i == 0 || open[i - 1] {
            lines.push(Line::default());
        }
        let mut aside = part.aside;
        aside.push(span(if open[i] { " ▾" } else { " ▸" }, fg(T.muted)));
        lines.push(spread(span(part.title, bold(T.text)), aside, width));
        if open[i] {
            lines.extend(part.lines);
        }
    }
    if let Some(live) = steps {
        lines.push(Line::default());
        lines.push(Line::from(span("Steps", bold(T.text))));
        let room = (inner.height as usize).saturating_sub(lines.len());
        let from = live.steps.len().saturating_sub(room);
        for step in &live.steps[from..] {
            step_lines(
                &Step { tool: step.tool.clone(), about: step.about.clone(), status: step.status.clone().or(Some(String::new())), ..Step::default() },
                width,
                false,
                &mut lines,
            );
        }
    }
    f.render_widget(Paragraph::new(lines), inner);
}

fn middle(area: Rect, width: u16, height: u16) -> Rect {
    let (width, height) = (width.min(area.width), height.min(area.height));
    Rect { x: area.x + (area.width - width) / 2, y: area.y + (area.height - height) / 2, width, height }
}

fn pick(f: &mut Frame, picker: &Picker, area: Rect) {
    let rows = picker.shown();
    let r = middle(area, 84, (rows.len() as u16 + 4).clamp(6, area.height.saturating_sub(4).max(6)));
    let block =
        Block::bordered().border_type(BorderType::Rounded).border_style(fg(T.accent)).title(span(format!(" {} ", picker.title), bold(T.info))).style(Style::new().bg(T.panel));
    let inner = block.inner(r);
    f.render_widget(Clear, r);
    f.render_widget(block, r);
    let width = inner.width as usize;
    let mut lines = vec![Line::from(vec![span(" Search: ", fg(T.muted)), span(picker.filter.clone(), fg(T.text)), span("▏", fg(T.accent))]), Line::default()];
    let room = (inner.height as usize).saturating_sub(2).max(1);
    let from = (picker.at + 1).saturating_sub(room);
    if rows.is_empty() {
        lines.push(Line::from(span(if picker.rows.is_empty() { " Nothing here yet." } else { " Nothing matches." }, fg(T.muted))));
    }
    for (i, (title, more, _)) in rows.iter().enumerate().skip(from).take(room) {
        let title = cut(title, width.saturating_sub(4) * 2 / 3);
        let left = width.saturating_sub(title.width() + 5);
        let chosen = i == picker.at;
        let line = Line::from(vec![
            span(if chosen { " › " } else { "   " }, bold(T.accent)),
            span(title, if chosen { bold(T.text) } else { fg(T.text) }),
            span(format!("  {}", cut(more, left)), fg(T.muted)),
        ]);
        lines.push(if chosen { line.style(Style::new().bg(T.selection)) } else { line });
    }
    f.render_widget(Paragraph::new(lines), inner);
}

fn help(f: &mut Frame, area: Rect, prefix: &str) {
    const KEYS: [(&str, &str); 11] = [
        ("Enter", "Send. Alt+Enter or Ctrl+J: a new line"),
        ("Esc", "Stop the answer"),
        ("Alt+Y  Alt+A  Alt+N", "Answer a question: yes once, always, no"),
        ("/", "Commands"),
        ("Ctrl+N", "New session"),
        ("Ctrl+O", "Sessions"),
        ("Ctrl+P", "Models"),
        ("Ctrl+T", "Show or hide what the steps gave"),
        ("↑ ↓  PgUp PgDn", "Scroll"),
        ("Shift+drag", "Select text with the mouse"),
        ("Ctrl+C", "Close; work that runs goes on"),
    ];
    let mut lines: Vec<Line> = KEYS.iter().map(|(k, t)| Line::from(vec![span(format!(" {k:<20}"), bold(T.info)), span(*t, fg(T.text))])).collect();
    lines.push(Line::from(vec![span(format!(" {:<20}", format!("{prefix} ?")), bold(T.info)), span("Panes, tabs and terminals", fg(T.text))]));
    lines.push(Line::default());
    lines.extend(COMMANDS.iter().map(|(n, t)| Line::from(vec![span(format!(" /{n:<19}"), bold(T.info)), span(*t, fg(T.text))])));
    let r = middle(area, 76, lines.len() as u16 + 2);
    f.render_widget(Clear, r);
    let block = Block::bordered().border_type(BorderType::Rounded).border_style(fg(T.accent)).title(span(" Help, any key closes ", bold(T.info))).style(Style::new().bg(T.panel));
    f.render_widget(Paragraph::new(lines).block(block), r);
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::api::Api;
    use ratatui::{backend::TestBackend, Terminal};
    use serde_json::json;

    #[test]
    fn the_tests_before_the_answer_are_said_plainly() {
        let fixed = tested(&json!({"status": "passed", "command": "pytest -q", "by": "xnloom", "fixed": true})).unwrap();
        assert_eq!((fixed.0.as_str(), fixed.1.as_str()), ("passed", "Tests pass after one fix: pytest -q."));
        assert_eq!(tested(&json!({"status": "failed", "command": "npm test", "exit_code": 1})).unwrap().1, "Tests fail: npm test ended with 1.");
        assert_eq!(tested(&json!({"status": "not_run", "reason": "The user did not allow this."})).unwrap().0, "not run");
        let own = tested(&json!({"status": "passed", "command": "go test ./...", "by": "assistant", "fixed": true})).unwrap();
        assert_eq!(own.1, "Tests pass after one fix: go test ./..., run by the assistant.");
        assert!(tested(&Value::Null).is_none());
    }

    fn screen(app: &mut App, width: u16, height: u16) -> String {
        let mut terminal = Terminal::new(TestBackend::new(width, height)).unwrap();
        terminal.draw(|f| draw(f, app, &mut Drawn::default(), 0)).unwrap();
        let buffer = terminal.backend().buffer().clone();
        let row = |y| (0..width).map(|x| buffer[(x, y)].symbol()).collect::<String>().trim_end().to_string();
        (0..height).map(row).collect::<Vec<_>>().join("\n")
    }

    fn app() -> App {
        let (tell, _) = tokio::sync::mpsc::unbounded_channel();
        let mut app = App::new(Api::new("http://127.0.0.1:9", "", "t").unwrap(), tell, "Local Harness".into(), false, String::new());
        app.info = json!({"version": "0.1", "capabilities": ["skills", "memory", "workspaces"]});
        app.models = vec![json!({"name": "ollama/qwen3:8b", "id": "qwen3:8b", "provider": "ollama", "local": true})];
        app
    }

    #[test]
    fn text_is_wrapped_by_what_it_takes_on_screen() {
        assert_eq!(wrap("one two three", 8), ["one two ", "three"]);
        assert_eq!(wrap("abcdefgh\n\nx", 3), ["abc", "def", "gh", "", "x"]);
        assert_eq!(wrap("日本語", 4), ["日本", "語"]);
        assert_eq!(cut("abcdef", 4), "abc…");
    }

    #[test]
    fn only_a_step_that_ran_gets_a_check_mark() {
        for (status, mark) in [(Some("executed"), "✓"), (Some("denied"), "✗"), (Some("failed"), "✗"), (None, "…")] {
            let mut out = vec![];
            step_lines(&Step { tool: "write_file".into(), status: status.map(Into::into), ..Step::default() }, 40, false, &mut out);
            assert!(out[0].to_string().starts_with(mark), "{status:?}");
        }
    }

    #[test]
    fn a_finished_turn_shows_its_plan_and_how_to_go_on() {
        let turn = json!({"request": "Fix it", "status": "cancelled", "answer": "Half", "model": "a/b",
            "details": {"plan": [{"text": "Read the code", "status": "done"}, {"text": "Fix the bug", "status": "active"}]}});
        let lines: Vec<String> = turn_lines(&turn, None, 60, false, 0, false).iter().map(ToString::to_string).collect();
        assert!(lines.iter().any(|l| l == "Plan 1 of 2 done"), "{lines:?}");
        assert!(lines.iter().any(|l| l == "▸ Fix the bug"));
        assert!(lines.iter().any(|l| l.starts_with("/continue")));
    }

    #[tokio::test]
    async fn every_size_can_be_drawn() {
        let mut app = app();
        app.session = Some(json!({"id": "s", "title": "Disks", "turns": [
            {"id": "a", "status": "completed", "request": "How full?", "answer": "| a | b |\n|---|---|\n| 1 | 2 |\n\n```sh\ndf -h\n```", "model": "ollama/qwen3:8b",
             "usage": {"tokens_per_second": 41.6, "context_tokens": 5200}, "details": {"tools": [{"tool": "run_command", "status": "executed"}], "context": {"limit": 32768}}},
            {"id": "b", "status": "running", "request": "And now?"}]}));
        app.live =
            Some(Live { id: "b".into(), steps: vec![Step { tool: "run_command".into(), about: "df -h".into(), output: "x\n".repeat(50), ..Step::default() }], ..Live::default() });
        for (w, h) in [(10, 3), (24, 8), (40, 12), (80, 24), (140, 40), (300, 90)] {
            screen(&mut app, w, h);
            app.help = !app.help;
        }
        app.help = false;
        let wide = screen(&mut app, 140, 44);
        for part in ["Disks", "How full?", "✓ run command", "42 tokens/s", "5.2k / 33k", "Waiting for the model.", "Working", "Standalone Mode"] {
            assert!(wide.contains(part), "{part} is missing:\n{wide}");
        }
    }

    #[tokio::test]
    async fn the_context_shows_what_the_desktop_shows() {
        let mut app = app();
        let name = "mac/qwen4-35b-a3b-iq4_xs";
        app.models = vec![json!({"name": name, "local": true, "context": 131072})];
        app.agents = vec![json!({"name": "assistant", "title": "Assistant"}), json!({"name": "coder", "title": "Coder"})];
        app.agent = "assistant".into();
        app.tools = ["run_command", "read_file", "write_file", "web_search", "remember"]
            .iter()
            .map(|t| json!({"name": t, "kind": if *t == "run_command" { "run" } else { "" }, "source": "builtin"}))
            .collect();
        app.skills = vec![json!({"name": "a", "enabled": true}), json!({"name": "b", "enabled": false})];
        app.memory = vec![json!({"key": "k", "content": "c"})];
        app.memory_size = Some(180_000.0);
        app.sessions = vec![json!({"id": "s"})];
        app.session = Some(json!({"id": "s", "agent": "assistant", "model": name, "turns": [{"id": "a", "status": "completed", "request": "Hi", "answer": "Hello", "model": name,
            "usage": {"input_tokens": 5200, "output_tokens": 312, "context_tokens": 5200},
            "details": {"calls": [{"provider": "mac", "model": "qwen4-35b-a3b-iq4_xs", "local": true, "status": "ok", "gen_tps": 38.24, "ttft_ms": 412, "prompt_tps": 812.0, "harness_ms": 20}],
                        "prepare_ms": 100, "total_ms": 8400, "skills": ["git-workflow"], "context": {"limit": 32768}, "where": {"model": "this computer"}}}]}));
        let tall = screen(&mut app, 150, 70);
        for part in [
            "Everything runs on this computer",
            "Online",
            "Local Harness",
            "0.1",
            "qwen4-35b-a3b-iq4_xs",
            "35B",
            "IQ4_XS",
            "131k context",
            "local",
            "38.2 tok/s",
            "412 ms",
            "812 tok/s",
            "5.2k / 312",
            "8.4 s",
            "120 ms",
            "free (local)",
            "5.2k / 33k",
            "● Assistant",
            "○ Coder",
            "No folder is open.",
            "Shell / Terminal",
            "File System",
            "Web",
            "System Tools",
            "1 active",
            "git-workflow",
            "1 fact",
            "176 kB",
        ] {
            assert!(tall.contains(part), "{part} is missing:\n{tall}");
        }
        // A low window folds the parts that matter least, and keeps their titles and what they say at the right.
        let low = screen(&mut app, 150, 30);
        for part in ["38.2 tok/s", "First token", "Tools", "5 ▸", "Memory", "on ▸"] {
            assert!(low.contains(part), "{part} is missing:\n{low}");
        }
        assert!(!low.contains("System Tools"));
        assert_eq!(size_and_precision("ollama/qwen3:30b-a3b-q4_K_M"), (Some("30B".into()), Some("Q4_K_M".into())));
        assert_eq!(size_and_precision("openai/gpt-5"), (None, None));
    }

    #[tokio::test]
    async fn the_agents_at_work_are_shown_with_what_they_do() {
        let mut app = app();
        app.agent = "assistant".into();
        app.crew = Some(vec![
            json!({"name": "linux", "title": "Linux Engineer", "state": "working", "step": {"text": "Checking disk usage"}, "task": {"title": "Why is the disk full?"}}),
            json!({"name": "reviewer", "title": "Reviewer", "state": "waiting", "step": {"text": "Asks you: run command"}}),
            json!({"name": "assistant", "title": "Assistant", "state": "idle", "step": null, "task": null}),
            json!({"name": "writer", "title": "Writer", "state": "failed", "problem": "The model did not answer"}),
        ]);
        let shown = screen(&mut app, 150, 70);
        for part in [
            "Agents",
            "2 working",
            "◐ Linux Engineer",
            "Checking disk usage",
            "waits for you",
            "Asks you: run command",
            "● Assistant",
            "ready",
            "failed",
            "The model did not answer",
        ] {
            assert!(shown.contains(part), "{part} is missing:\n{shown}");
        }
        assert!(!shown.contains("Assistants"));
    }

    #[tokio::test]
    async fn a_question_shows_what_it_is_about_and_what_is_left_out() {
        let mut app = app();
        app.session = Some(json!({"id": "s", "turns": [{"id": "a", "status": "completed", "request": "x", "approvals": [
            {"id": "q", "tool": "run_command", "where": "this computer", "reason": "It changes files.", "rule": null, "arguments": {"command": "rm -r build\n".repeat(40)}}]}]}));
        let shown = screen(&mut app, 90, 24);
        for part in ["May it use run command on this computer?", "It changes files.", "rm -r build", "more lines are not shown", "Alt+Y", "Alt+N"] {
            assert!(shown.contains(part), "{part} is missing:\n{shown}");
        }
        assert!(!shown.contains("Alt+A"));
    }
}
