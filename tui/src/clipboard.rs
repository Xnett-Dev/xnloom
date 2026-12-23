//! Copying text out of xnloom, also over SSH.
//!
//! 1. OSC 52: the terminal puts the text on the clipboard of the machine the
//!    terminal runs on, so it works through SSH (kitty, foot, WezTerm,
//!    Alacritty, Windows Terminal, iTerm2 …; in tmux with `set -g
//!    set-clipboard on`). Some terminals (GNOME Terminal/VTE) ignore it.
//! 2. In a local graphical session (no SSH): `wl-copy`, `xclip` or `xsel`.
//! 3. Always: `~/.local/state/xnloom/clipboard.txt` (0600), so the text is
//!    never lost when the terminal refuses both.
//!
//! The terminal's own selection still works: hold Shift while dragging (mouse
//! capture is bypassed).

use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::PathBuf;
use std::process::{Command, Stdio};

/// Terminals commonly cap one OSC 52 sequence near 100 KB of base64.
const OSC52_MAX: usize = 74_000;

pub fn base64(data: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(data.len().div_ceil(3) * 4);
    for chunk in data.chunks(3) {
        let b = [chunk[0], *chunk.get(1).unwrap_or(&0), *chunk.get(2).unwrap_or(&0)];
        let n = (u32::from(b[0]) << 16) | (u32::from(b[1]) << 8) | u32::from(b[2]);
        for i in 0..4 {
            if i <= chunk.len() {
                out.push(T[(n >> (18 - 6 * i) & 63) as usize] as char);
            } else {
                out.push('=');
            }
        }
    }
    out
}

/// The escape sequence, wrapped for tmux (and screen) when needed.
pub fn osc52(text: &str, tmux: bool) -> String {
    let seq = format!("\x1b]52;c;{}\x07", base64(text.as_bytes()));
    if tmux {
        format!("\x1bPtmux;{}\x1b\\", seq.replace('\x1b', "\x1b\x1b"))
    } else {
        seq
    }
}

fn fallback_path() -> Option<PathBuf> {
    let state = std::env::var_os("XDG_STATE_HOME").map(PathBuf::from);
    let home = || Some(PathBuf::from(std::env::var_os("HOME")?).join(".local/state"));
    Some(state.or_else(home)?.join("xnloom/clipboard.txt"))
}

fn local_tool(text: &str) -> Option<&'static str> {
    if std::env::var_os("SSH_CONNECTION").is_some() || std::env::var_os("SSH_TTY").is_some() {
        return None;
    }
    let candidates: &[(&str, &[&str], &str)] =
        &[("wl-copy", &[], "WAYLAND_DISPLAY"), ("xclip", &["-selection", "clipboard"], "DISPLAY"), ("xsel", &["--clipboard", "--input"], "DISPLAY")];
    for (bin, args, env) in candidates {
        if std::env::var_os(env).is_none() {
            continue;
        }
        let Ok(mut child) = Command::new(bin).args(*args).stdin(Stdio::piped()).stdout(Stdio::null()).stderr(Stdio::null()).spawn() else {
            continue;
        };
        if let Some(mut stdin) = child.stdin.take() {
            let _ = stdin.write_all(text.as_bytes());
        }
        // These tools fork to keep serving the selection; the parent returns at once.
        if child.wait().is_ok_and(|s| s.success()) {
            return Some(bin);
        }
    }
    None
}

/// Copies `text`; returns a short message saying where it went.
pub fn copy(text: &str) -> String {
    let mut ways = Vec::new();
    if text.len() <= OSC52_MAX {
        let mut out = std::io::stdout();
        let tmux = std::env::var_os("TMUX").is_some();
        if out.write_all(osc52(text, tmux).as_bytes()).is_ok() && out.flush().is_ok() {
            ways.push("terminal (OSC 52)");
        }
    }
    if let Some(tool) = local_tool(text) {
        ways.push(tool);
    }
    let file = fallback_path().and_then(|p| {
        let _ = std::fs::create_dir_all(p.parent()?);
        let mut f = std::fs::OpenOptions::new().write(true).create(true).truncate(true).mode(0o600).open(&p).ok()?;
        f.write_all(text.as_bytes()).ok()?;
        Some(p)
    });
    let n = text.chars().count();
    let file = file.map(|p| format!(" Also saved in {}.", p.display())).unwrap_or_default();
    if ways.is_empty() {
        format!("{n} characters are too long for the terminal clipboard.{file}")
    } else {
        format!("Copied {n} characters via {}.{file}", ways.join(" and "))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_matches_the_standard() {
        assert_eq!(base64(b""), "");
        assert_eq!(base64(b"f"), "Zg==");
        assert_eq!(base64(b"fo"), "Zm8=");
        assert_eq!(base64(b"foo"), "Zm9v");
        assert_eq!(base64("blåbær æøå".as_bytes()), "YmzDpWLDpnIgw6bDuMOl");
    }

    #[test]
    fn osc52_plain_and_through_tmux() {
        assert_eq!(osc52("hi", false), "\x1b]52;c;aGk=\x07");
        assert_eq!(osc52("hi", true), "\x1bPtmux;\x1b\x1b]52;c;aGk=\x07\x1b\\");
    }
}
