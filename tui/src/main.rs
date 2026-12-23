//! xnloom's terminal interface. Started by `xnloom tui`, which says where the harness is.

mod api;
mod app;
mod brand;
mod clipboard;
mod keys;
mod layout;
mod loomi;
mod markdown;
mod mux;
mod task;
mod theme;
mod ui;
mod vt;

use crossterm::event::{DisableBracketedPaste, DisableMouseCapture, EnableBracketedPaste, EnableMouseCapture, EventStream};
use crossterm::execute;
use crossterm::terminal::{disable_raw_mode, enable_raw_mode, EnterAlternateScreen, LeaveAlternateScreen};
use futures_util::StreamExt;
use mux::{Mux, Note};
use ratatui::{backend::CrosstermBackend, Terminal};
use std::io::{stdout, IsTerminal};
use std::time::Duration;

/// A value inside an address.
pub fn encode(s: &str) -> String {
    let keep = |b: u8| b.is_ascii_alphanumeric() || b"-._~".contains(&b);
    s.bytes().map(|b| if keep(b) { (b as char).to_string() } else { format!("%{b:02X}") }).collect()
}

/// Gives the terminal back as it was, also after a panic.
struct Screen;

impl Screen {
    fn take() -> std::io::Result<Self> {
        enable_raw_mode()?;
        let screen = Self;
        execute!(stdout(), EnterAlternateScreen, EnableMouseCapture, EnableBracketedPaste)?;
        Ok(screen)
    }
}

impl Drop for Screen {
    fn drop(&mut self) {
        let _ = execute!(stdout(), DisableBracketedPaste, DisableMouseCapture, LeaveAlternateScreen, crossterm::cursor::Show);
        let _ = disable_raw_mode();
    }
}

#[tokio::main(worker_threads = 2)]
async fn main() {
    if std::env::args().any(|a| a == "--version") {
        println!("xnloom-tui {}", env!("CARGO_PKG_VERSION"));
        return;
    }
    if let Err(problem) = run().await {
        eprintln!("xnloom-tui: {problem}");
        std::process::exit(1);
    }
}

async fn run() -> Result<(), String> {
    let of = |name: &str| std::env::var(name).unwrap_or_default();
    let (url, token, prefix) = (of("XNLOOM_URL"), of("XNLOOM_TOKEN"), of("XNLOOM_PREFIX"));
    if url.is_empty() || token.is_empty() {
        return Err("start it with: xnloom tui".into());
    }
    if !stdout().is_terminal() {
        return Err("it needs a terminal; use: xnloom chat".into());
    }
    let api = api::Api::new(&url, &prefix, &token)?;
    let (tell, mut inbox) = tokio::sync::mpsc::unbounded_channel::<Note>();
    let keys = keys::Keys::new(&of("XNLOOM_TUI_PREFIX"));
    let mut mux = Mux::new(api, tell, of("XNLOOM_PROFILE"), prefix.starts_with("/connect/"), keys);
    mux.start(of("XNLOOM_FOLDER"), &of("XNLOOM_SESSION"), &of("XNLOOM_LAYOUT"));
    let depth = theme::depth();

    let screen = Screen::take().map_err(|e| e.to_string())?;
    let mut terminal = Terminal::new(CrosstermBackend::new(stdout())).map_err(|e| e.to_string())?;
    let mut keys = EventStream::new();
    let mut beat = tokio::time::interval(Duration::from_millis(120));
    beat.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    // Keep presence and connection checks independent of animation and user input.
    let mut look = tokio::time::interval(Duration::from_millis(4800));
    let mut presence = tokio::time::interval(Duration::from_secs(30));
    look.reset();
    presence.reset();
    let mut checks = 0;
    let mut ticks = 0;
    while !mux.quit {
        let shown = mux.loomi_frame();
        let frame = |f: &mut ratatui::Frame| {
            mux.draw(f, ticks);
            theme::adapt(f.buffer_mut(), depth);
        };
        terminal.draw(frame).map_err(|e| e.to_string())?;
        // Nothing is drawn again until something happened; everything that is already here is taken first.
        loop {
            tokio::select! {
                Some(note) = inbox.recv() => {
                    mux.message(note);
                    while let Ok(more) = inbox.try_recv() {
                        mux.message(more);
                    }
                    break;
                }
                key = keys.next() => {
                    match key {
                        Some(Ok(event)) => mux.event(event),
                        _ => mux.quit = true,       // the terminal is gone
                    }
                    break;
                }
                _ = look.tick() => {
                    checks = (checks + 1) % 3;
                    mux.look(checks == 0);
                }
                _ = presence.tick() => mux.attach(true),
                _ = beat.tick(), if shown != 0 || mux.working() => {
                    ticks += 1;
                    if mux.working() || mux.loomi_frame() != shown {
                        break;
                    }
                }
            }
        }
    }
    drop(screen);
    let left = mux.leave().await;
    if mux.detached {
        left.map_err(|problem| format!("the layout was not saved: {problem}"))?;
        let name = mux.layout_name();
        println!("Detached. The sessions and shells go on; come back with: {} workspace restore {name}", brand::text("command"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    #[test]
    fn a_name_in_an_address() {
        assert_eq!(super::encode("a b/æ"), "a%20b%2F%C3%A6");
    }
}
