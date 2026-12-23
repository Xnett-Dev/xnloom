//! Loomi in the terminal: its state from the events of a task, by the same rules as ui/src/loomi/machine.ts (both read
//! src/xnloom/loomi.json and pass tests/loomi_cases.json), and its figure from the frames in brand/loomi/terminal, drawn
//! with half blocks and colour, the shape alone where there is no colour, or plain ASCII where the terminal cannot show
//! the blocks. Frames change on the window's beat (8 a second at most) and keep their size, so only the cells that change
//! are written: nothing flickers or moves.

use crate::theme::{self, Depth};
use ratatui::style::{Color, Modifier, Style};
use ratatui::text::{Line, Span};
use serde_json::Value;
use std::collections::HashMap;
use std::sync::LazyLock;
use std::time::Instant;

static SPEC: LazyLock<Value> = LazyLock::new(|| serde_json::from_str(include_str!("../../src/xnloom/loomi.json")).expect("src/xnloom/loomi.json is JSON"));
/// One clock for every figure: they all show the same frame at the same time.
static EPOCH: LazyLock<Instant> = LazyLock::new(Instant::now);

/// How long "completed" is shown before Loomi is idle again.
pub fn completed_ms() -> u64 {
    SPEC["completed_ms"].as_u64().unwrap_or(1800)
}

/// The message of a state as the spec has it.
pub fn message(state: &str) -> &'static str {
    SPEC["states"][state]["message"].as_str().unwrap_or_default()
}

fn pair(v: &Value) -> Option<(String, Option<String>)> {
    let a = v.as_array()?;
    Some((a.first()?.as_str()?.to_string(), a.get(1).and_then(Value::as_str).map(String::from)))
}

/// Loomi's state for one task. since: when it began, in seconds on the harness's clock.
#[derive(Debug, Clone, PartialEq)]
pub struct Loom {
    pub state: String,
    pub message: Option<String>,
    pub since: f64,
    tools: Vec<String>,
    helpers: u32,
    asking: u32,
    failed: bool,
    pub reason: String,
}

impl Default for Loom {
    fn default() -> Self {
        Loom { state: "idle".into(), message: None, since: 0.0, tools: vec![], helpers: 0, asking: 0, failed: false, reason: String::new() }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct View {
    pub state: String,
    pub visual: String,
    pub message: String,
    pub since: f64,
}

fn shown(state: &str, message: Option<String>, since: f64) -> View {
    let s = &SPEC["states"][state];
    View { state: state.into(), visual: s["visual"].as_str().unwrap_or("idle").into(), message: message.unwrap_or_else(|| s["message"].as_str().unwrap_or_default().into()), since }
}

impl Loom {
    fn set(&mut self, to: &Value, at: f64) {
        let Some((state, message)) = pair(to) else { return };
        if self.state != state || self.message != message {
            (self.state, self.message, self.since) = (state, message, at);
        }
    }

    pub fn step(&mut self, event: &Value) {
        let d = &event["data"];
        let at = event["at"].as_f64().unwrap_or(self.since);
        let helper = !(d["helper"].is_null() || d["helper"] == "");
        let (events, rules) = (&SPEC["events"], &SPEC["rules"]);
        let id = || match &d["id"] {
            Value::String(s) => s.clone(),
            Value::Null => String::new(),
            other => other.to_string(),
        };
        let kind = event["type"].as_str().unwrap_or_default();
        match kind {
            "model_call" if !helper => {
                if self.failed {
                    self.failed = false;
                    self.set(&rules["after_failure"], at);
                } else {
                    self.set(&events["model_call"], at);
                }
            }
            "delta" if !helper => {
                if d["kind"] == "text" {
                    self.set(&events["delta.text"], at);
                } else if self.state != "recovery" {
                    self.set(&events["delta.thinking"], at);
                }
            }
            "model_call" | "delta" | "tool_finished" if helper => {} // a helper's own steps
            "tool_started" if helper => self.set(&rules["helper_tool"], at),
            "tool_started" => {
                self.tools.push(id());
                let tool = d["tool"].as_str().unwrap_or_default();
                let to = if d["check"] == "tests" {
                    &rules["tests"]
                } else if SPEC["tools"][tool].is_array() {
                    &SPEC["tools"][tool]
                } else {
                    &rules["tool"]
                };
                self.set(to, at);
            }
            "tool_finished" => {
                let id = id();
                self.tools.retain(|t| *t != id);
                self.failed |= d["status"] == "failed";
            }
            "helper_started" => {
                self.helpers += 1;
                self.set(if self.helpers > 1 { &rules["helpers_many"] } else { &events["helper_started"] }, at);
            }
            "helper_finished" => {
                self.helpers = self.helpers.saturating_sub(1);
                if self.helpers == 0 {
                    self.set(&rules["helpers_done"], at);
                }
            }
            "approval" => {
                self.asking += 1;
                self.set(&events["approval"], at);
            }
            "approval_done" => {
                self.asking = self.asking.saturating_sub(1);
                if self.asking == 0 {
                    self.set(&events["approval_done"], at);
                }
            }
            "status" => {
                if d["text"].as_str().is_some_and(|t| !t.is_empty()) {
                    self.set(&events["status"], at);
                }
            }
            "finished" => {
                let key = match d["status"].as_str() {
                    Some("completed") => "finished.completed",
                    Some("cancelled") => "finished.cancelled",
                    _ => "finished",
                };
                let (state, message) = pair(&events[key]).unwrap_or(("idle".into(), None));
                let reason = if key == "finished" { d["reason"].as_str().unwrap_or_default().to_string() } else { String::new() };
                *self = Loom { state, message, since: at, reason, ..Loom::default() };
            }
            other if !other.contains('.') && events[other].is_array() => self.set(&events[other], at),
            _ => {}
        }
    }

    /// What to show now (seconds on the harness's clock): "completed" turns into idle after a moment.
    pub fn view(&self, now: f64) -> View {
        let settled = self.state == "completed" && now - self.since >= SPEC["completed_ms"].as_f64().unwrap_or(1800.0) / 1000.0;
        if settled {
            shown("idle", None, self.since)
        } else {
            shown(&self.state, self.message.clone(), self.since)
        }
    }
}

/// A session's state from what the harness says it does now, or None when it does nothing. The terminal follows the task of
/// every session it shows, so it reads the events; the app reads this for sessions it only lists. Kept here for the shared cases.
#[cfg(test)]
pub fn from_session(status: &str) -> Option<View> {
    let (state, message) = pair(&SPEC["sessions"][status])?;
    Some(shown(&state, message, 0.0))
}

// -- the settings: config.yaml's loomi section, which `xnloom tui` passes in XNLOOM_LOOMI

#[derive(Debug, Clone)]
pub struct Settings {
    pub figure: bool,
    pub motion: bool,
    pub loom: bool,
    pub technical: bool,
    pub welcome: bool,
    pub thinking: bool,
    pub tabs: bool,
    pub size: String,
    pub ascii: bool,
}

/// What the settings mean together: the same rules as `effective` in ui/src/loomi/machine.ts.
pub fn read_settings(given: &Value, reduced: bool, utf8: bool) -> Settings {
    let standard = &SPEC["settings"];
    let flag = |k: &str| given[k].as_bool().unwrap_or_else(|| standard[k].as_bool().unwrap_or(true));
    let choice = |k: &str| {
        let v = given[k].as_str().filter(|v| SPEC["choices"][k].as_array().is_some_and(|c| c.iter().any(|x| x == v)));
        v.or(standard[k].as_str()).unwrap_or_default().to_string()
    };
    let mode = choice("mode");
    let figure = mode != "minimal" && flag("show");
    let loom = mode != "minimal" && flag("loom_messages");
    let reduce = choice("reduce_motion");
    let reduced = reduce == "on" || (reduce == "system" && reduced);
    let ascii = match given["charset"].as_str() {
        Some("ascii") => true,
        Some("unicode") => false,
        _ => !utf8,
    };
    Settings {
        figure,
        loom,
        technical: !loom || flag("technical_messages"),
        motion: figure && mode == "animated" && flag("animations") && !reduced,
        welcome: figure && flag("welcome"),
        thinking: figure && flag("thinking"),
        tabs: figure && flag("tabs"),
        size: choice("size"),
        ascii,
    }
}

pub static SETTINGS: LazyLock<Settings> = LazyLock::new(|| {
    let env = |k: &str| std::env::var(k).ok().filter(|v| !v.is_empty());
    let given = env("XNLOOM_LOOMI").and_then(|v| serde_json::from_str(&v).ok()).unwrap_or(Value::Null);
    // A terminal has no setting for less motion; XNLOOM_REDUCE_MOTION=1 says it for "system".
    let reduced = env("XNLOOM_REDUCE_MOTION").is_some_and(|v| v != "0");
    let utf8 = ["LC_ALL", "LC_CTYPE", "LANG"].iter().find_map(|k| env(k)).is_none_or(|v| v.to_ascii_lowercase().replace('-', "").contains("utf8"));
    read_settings(&given, reduced, utf8)
});

// -- the figure

#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub enum Size {
    /// 2 lines of 4 cells (1 line in ASCII), beside the status of an answer.
    Micro,
    /// 4 lines of 8 cells (3 in ASCII).
    Compact,
    /// 8 lines of 16 cells (7 in ASCII), on the welcome screen.
    Welcome,
}

/// A character with its colour and the colour behind it.
type Cell = (char, Option<Color>, Option<Color>);

#[derive(Debug)]
struct Frame {
    ms: u64,
    unicode: Vec<Vec<Cell>>,
    mono: Vec<String>,
    ascii: Vec<Vec<(char, Option<Color>)>>,
}

#[derive(Debug)]
struct Frames {
    repeat: bool,
    frames: Vec<Frame>,
}

fn hex(s: &str) -> Option<Color> {
    let v = u32::from_str_radix(s.trim_start_matches('#'), 16).ok()?;
    Some(Color::Rgb((v >> 16) as u8, (v >> 8) as u8, v as u8))
}

fn parse(text: &str) -> Frames {
    let v: Value = serde_json::from_str(text).expect("a frame file of brand/loomi/terminal is JSON");
    let palette: HashMap<char, Color> = v["palette"].as_object().into_iter().flatten().filter_map(|(k, c)| Some((k.chars().next()?, hex(c.as_str()?)?))).collect();
    let colour = |c: char| palette.get(&c).copied();
    let rows = |f: &Value, k: &str| f[k].as_array().into_iter().flatten().map(|r| r.as_str().unwrap_or_default().to_string()).collect::<Vec<_>>();
    let frames = v["frames"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|f| {
            let (text, fg, bg) = (rows(f, "unicode"), rows(f, "fg"), rows(f, "bg"));
            let unicode = text.iter().zip(&fg).zip(&bg).map(|((t, f), b)| t.chars().zip(f.chars()).zip(b.chars()).map(|((c, f), b)| (c, colour(f), colour(b))).collect()).collect();
            let ascii = rows(f, "ascii").iter().zip(rows(f, "ascii_fg")).map(|(t, f)| t.chars().zip(f.chars()).map(|(c, f)| (c, colour(f))).collect()).collect();
            Frame { ms: f["ms"].as_u64().unwrap_or(500).max(1), unicode, mono: rows(f, "mono"), ascii }
        })
        .collect();
    Frames { repeat: v["loop"].as_bool().unwrap_or(true), frames }
}

macro_rules! frames {
    ($($size:ident $s:literal: $($visual:literal)*;)*) => {
        static FRAMES: LazyLock<HashMap<(Size, &'static str), Frames>> = LazyLock::new(|| {
            let mut all = HashMap::new();
            $($(all.insert((Size::$size, $visual), parse(include_str!(concat!("../../brand/loomi/terminal/", $s, "/", $visual, ".json"))));)*)*
            all
        });
    };
}
frames! {
    Micro "micro": "idle" "thinking" "working" "learning" "completed" "waiting" "error";
    Compact "compact": "idle" "thinking" "working" "learning" "completed" "waiting" "error";
    Welcome "welcome": "idle" "thinking" "working" "learning" "completed" "waiting" "error";
}

/// Milliseconds on the one clock of every figure.
pub fn clock() -> u64 {
    EPOCH.elapsed().as_millis() as u64
}

fn pick(frames: &Frames, ms: u64, motion: bool) -> (usize, &Frame) {
    let total: u64 = frames.frames.iter().map(|f| f.ms).sum();
    if !motion || frames.frames.len() == 1 {
        return (0, &frames.frames[0]);
    }
    let mut t = if frames.repeat { ms % total } else { ms.min(total - 1) };
    for (i, f) in frames.frames.iter().enumerate() {
        if t < f.ms {
            return (i, f);
        }
        t -= f.ms;
    }
    (frames.frames.len() - 1, frames.frames.last().unwrap())
}

/// Which frame shows now: the window draws again only when this changes (or something else did).
pub fn frame_of(size: Size, visual: &str, ms: u64, motion: bool) -> usize {
    FRAMES.get(&(size, visual)).map_or(0, |f| pick(f, ms, motion).0)
}

/// The figure as lines, each of the same width. ms: the clock (or the time in a state that plays once). depth: what the
/// terminal shows; without colour the shape alone is drawn.
pub fn figure(size: Size, visual: &str, ms: u64, motion: bool, ascii: bool, depth: Depth) -> Vec<Line<'static>> {
    let Some(frames) = FRAMES.get(&(size, visual)).or_else(|| FRAMES.get(&(size, "idle"))) else { return vec![] };
    let (_, f) = pick(frames, ms, motion);
    if ascii {
        return f
            .ascii
            .iter()
            .map(|row| {
                Line::from(
                    row.iter().map(|&(c, fg)| Span::styled(c.to_string(), fg.filter(|_| depth != Depth::None).map_or(Style::new(), |c| Style::new().fg(c)))).collect::<Vec<_>>(),
                )
            })
            .collect();
    }
    if depth == Depth::None {
        return f.mono.iter().map(|r| Line::from(Span::styled(r.clone(), Style::new().add_modifier(Modifier::BOLD)))).collect();
    }
    f.unicode
        .iter()
        .map(|row| {
            Line::from(
                row.iter()
                    .map(|&(c, fg, bg)| {
                        let mut style = Style::new();
                        if let Some(fg) = fg {
                            style = style.fg(fg);
                        }
                        if let Some(bg) = bg {
                            style = style.bg(bg);
                        }
                        Span::styled(c.to_string(), style)
                    })
                    .collect::<Vec<_>>(),
            )
        })
        .collect()
}

/// The width of a figure in cells.
pub fn width(size: Size, ascii: bool) -> usize {
    FRAMES.get(&(size, "idle")).map_or(0, |f| if ascii { f.frames[0].ascii.first().map_or(0, Vec::len) } else { f.frames[0].unicode.first().map_or(0, Vec::len) })
}

/// Loomi in one cell, for the tab bar and the header: the cross that turns into a plus while it weaves.
pub fn glyph(visual: &str, ms: u64, motion: bool, ascii: bool) -> Span<'static> {
    let p = &SPEC["palette"];
    let c = |k: &str| hex(p[k].as_str().unwrap_or_default()).unwrap_or(Color::Reset);
    let beat = if motion { ms / 400 % 2 == 1 } else { false };
    let (x, plus) = if ascii { ("x", "+") } else { ("╳", "┼") };
    let (shape, colour) = match visual {
        "working" => (if beat { plus } else { x }, c("light")),
        "thinking" => (x, if beat { c("mid") } else { c("pupil") }),
        "learning" => (x, if beat { c("accent") } else { c("deep") }),
        "waiting" => (x, c("waiting")),
        "error" => (x, c("error")),
        "completed" => (x, c("pupil")),
        _ => (x, c("mid")),
    };
    Span::styled(shape.to_string(), Style::new().fg(colour).add_modifier(Modifier::BOLD))
}

/// The depth of the terminal, read once.
pub static DEPTH: LazyLock<Depth> = LazyLock::new(theme::depth);

#[cfg(test)]
mod tests {
    use super::*;
    use ratatui::buffer::Buffer;
    use ratatui::layout::Rect;
    use ratatui::widgets::{Paragraph, Widget};
    use serde_json::json;

    /// The cases both renderers must pass: the same events give the same state and message here as in the app.
    #[test]
    fn the_shared_cases_give_the_same_states_as_in_the_app() {
        let cases: Value = serde_json::from_str(include_str!("../../tests/loomi_cases.json")).unwrap();
        for case in cases["tasks"].as_array().unwrap() {
            let mut loom = Loom::default();
            for (i, event) in case["events"].as_array().unwrap().iter().enumerate() {
                let mut event = event.clone();
                event["at"] = json!(i as f64);
                loom.step(&event);
            }
            let now = case["now"].as_f64().unwrap_or(case["events"].as_array().unwrap().len() as f64 - 1.0);
            let view = loom.view(now);
            let name = case["name"].as_str().unwrap();
            assert_eq!(view.state, case["state"].as_str().unwrap(), "{name}");
            assert_eq!(view.message, case["message"].as_str().unwrap(), "{name}");
            if let Some(reason) = case["reason"].as_str() {
                assert_eq!(loom.reason, reason, "{name}");
            }
        }
        for case in cases["sessions"].as_array().unwrap() {
            let view = from_session(case["status"].as_str().unwrap());
            assert_eq!(view.as_ref().map(|v| v.state.as_str()), case["state"].as_str(), "{}", case["status"]);
            assert_eq!(view.as_ref().map(|v| v.message.as_str()), case["message"].as_str(), "{}", case["status"]);
        }
    }

    #[test]
    fn the_settings_mean_the_same_as_in_the_app() {
        let cases: Value = serde_json::from_str(include_str!("../../tests/loomi_cases.json")).unwrap();
        for case in cases["settings"].as_array().unwrap() {
            let s = read_settings(&case["given"], case["system_reduced"].as_bool().unwrap(), true);
            let want = &case["effective"];
            let got = json!({"figure": s.figure, "motion": s.motion, "loom": s.loom, "technical": s.technical, "welcome": s.welcome, "thinking": s.thinking, "tabs": s.tabs});
            for (k, v) in got.as_object().unwrap() {
                assert_eq!(v, &want[k], "{} {k}", case["name"]);
            }
        }
        assert!(read_settings(&Value::Null, false, false).ascii, "a terminal without UTF-8 gets ASCII");
        assert!(!read_settings(&json!({"charset": "unicode"}), false, false).ascii);
    }

    fn draw(lines: Vec<Line<'static>>, w: u16, h: u16) -> Buffer {
        let mut buf = Buffer::empty(Rect::new(0, 0, w, h));
        Paragraph::new(lines).render(Rect::new(0, 0, w, h), &mut buf);
        buf
    }

    #[test]
    fn every_frame_of_a_figure_has_the_same_size_so_nothing_moves() {
        for size in [Size::Micro, Size::Compact, Size::Welcome] {
            for visual in SPEC["visuals"].as_array().unwrap().iter().map(|v| v.as_str().unwrap()) {
                let frames = &FRAMES[&(size, visual)];
                let (w, h) = (frames.frames[0].unicode[0].len(), frames.frames[0].unicode.len());
                let (aw, ah) = (frames.frames[0].ascii[0].len(), frames.frames[0].ascii.len());
                for f in &frames.frames {
                    assert!(f.unicode.iter().all(|r| r.len() == w) && f.unicode.len() == h, "{size:?} {visual}");
                    assert!(f.mono.iter().all(|r| r.chars().count() == w) && f.mono.len() == h, "{size:?} {visual}");
                    assert!(f.ascii.iter().all(|r| r.len() == aw) && f.ascii.len() == ah, "{size:?} {visual}");
                    assert!(f.ascii.iter().flatten().all(|(c, _)| c.is_ascii()), "{size:?} {visual}: ASCII only");
                }
                let lines = match size {
                    Size::Micro => (1, 2),
                    Size::Compact => (3, 5),
                    Size::Welcome => (6, 10),
                };
                assert!((lines.0..=lines.1).contains(&h) && (lines.0..=lines.1).contains(&ah), "{size:?} {visual}: {h} and {ah} lines");
            }
        }
    }

    #[test]
    fn frames_change_only_the_cells_that_differ_and_stop_without_motion() {
        // Two frames of the thinking figure, drawn into buffers of the same size: only the eye and the ring change.
        let a = draw(figure(Size::Welcome, "thinking", 0, true, false, Depth::TrueColor), 16, 8);
        let b = draw(figure(Size::Welcome, "thinking", 400, true, false, Depth::TrueColor), 16, 8);
        let changed = a.diff(&b).len();
        assert!(changed > 0 && changed < 24, "{changed} cells change");
        // Without motion every moment shows the first frame.
        for ms in [0, 400, 3700, 9999] {
            assert_eq!(draw(figure(Size::Welcome, "idle", ms, false, false, Depth::TrueColor), 16, 8), a_idle());
        }
        assert_eq!(frame_of(Size::Welcome, "idle", 3700, false), 0);
        assert_eq!(frame_of(Size::Welcome, "idle", 3700, true), 1, "the blink");
    }

    fn a_idle() -> Buffer {
        draw(figure(Size::Welcome, "idle", 0, true, false, Depth::TrueColor), 16, 8)
    }

    #[test]
    fn without_colour_the_shape_is_drawn_and_in_ascii_only_ascii() {
        let mono = draw(figure(Size::Compact, "idle", 0, true, false, Depth::None), 8, 4);
        assert!(mono.content.iter().all(|c| c.fg == Color::Reset && c.bg == Color::Reset));
        assert!(mono.content.iter().any(|c| c.symbol() == "█" || c.symbol() == "▀"));
        let ascii = draw(figure(Size::Welcome, "waiting", 0, true, true, Depth::Ansi16), 13, 7);
        assert!(ascii.content.iter().all(|c| c.symbol().is_ascii()));
        assert_eq!(glyph("working", 0, true, true).content, "x");
        assert_eq!(glyph("working", 400, true, true).content, "+");
        assert_eq!(glyph("working", 400, false, false).content, "╳", "no motion: it stands still");
    }
}
