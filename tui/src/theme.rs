//! The desktop app's colours, and what becomes of them on a terminal that shows fewer.

use ratatui::buffer::Buffer;
use ratatui::style::Color;

const fn hex(v: u32) -> Color {
    Color::Rgb((v >> 16) as u8, (v >> 8) as u8, v as u8)
}

pub struct Theme {
    pub bg: Color,
    pub panel: Color,
    pub border: Color,
    pub accent: Color,
    /// Background of the selected row.
    pub selection: Color,
    pub key_bg: Color,
    pub text: Color,
    pub muted: Color,
    pub success: Color,
    pub warning: Color,
    pub error: Color,
    pub info: Color,
    pub diff_add: Color,
    pub diff_del: Color,
}

pub const ACTIVE: Theme = Theme {
    bg: hex(0x0A0A0A),
    panel: hex(0x121212),
    border: hex(0x383838),
    accent: hex(0x0DA2E7),
    selection: hex(0x242424),
    key_bg: hex(0x242424),
    text: hex(0xE9E9E7),
    muted: hex(0xA19F9B),
    success: hex(0x29BC5F),
    warning: hex(0xF59F0A),
    error: hex(0xEC5151),
    info: hex(0x2BB3F3),
    diff_add: hex(0x0D2415),
    diff_del: hex(0x2E1414),
};

/// How many colours the terminal shows.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Depth {
    /// 24-bit RGB, the theme as designed.
    TrueColor,
    /// xterm-256: every RGB colour becomes its nearest 256-colour match.
    Ansi256,
    /// The 16 basic colours (Linux console, old terminals).
    Ansi16,
    /// No colour at all (`NO_COLOR`, `TERM=dumb`): bold and reverse only. Status stays readable because every status
    /// is drawn with its word or symbol as well (badges, `●`/`○`/`✖` markers).
    None,
}

/// The terminal's colour depth. Almost every current terminal shows 24-bit colour, but SSH usually drops
/// `COLORTERM`, so it is the default; terminals known to lack it get a fallback. `XNLOOM_COLOR=truecolor|256|16|none`
/// decides; `NO_COLOR` (https://no-color.org) turns colour off.
pub fn depth() -> Depth {
    detect_depth(
        std::env::var("XNLOOM_COLOR").ok().as_deref(),
        std::env::var("NO_COLOR").ok().as_deref(),
        std::env::var("TERM").ok().as_deref(),
        std::env::var("TERM_PROGRAM").ok().as_deref(),
    )
}

fn detect_depth(force: Option<&str>, no_color: Option<&str>, term: Option<&str>, program: Option<&str>) -> Depth {
    match force.map(str::to_ascii_lowercase).as_deref() {
        Some("truecolor" | "24bit") => return Depth::TrueColor,
        Some("256") => return Depth::Ansi256,
        Some("16") => return Depth::Ansi16,
        Some("none" | "off" | "0") => return Depth::None,
        _ => {}
    }
    if no_color.is_some_and(|v| !v.is_empty()) || term == Some("dumb") {
        return Depth::None;
    }
    // The Linux console and VT terminals: 16 colours. macOS Terminal.app: 256, no 24-bit.
    if term.is_some_and(|t| t == "linux" || t.starts_with("vt")) {
        return Depth::Ansi16;
    }
    if program == Some("Apple_Terminal") {
        return Depth::Ansi256;
    }
    Depth::TrueColor
}

/// Apply the terminal's colour depth to a drawn frame.
pub fn adapt(buf: &mut Buffer, depth: Depth) {
    match depth {
        Depth::TrueColor => {}
        Depth::Ansi256 => downsample(buf),
        Depth::Ansi16 => downsample16(buf),
        Depth::None => strip(buf),
    }
}

/// Every RGB colour to the nearest of the 16 basic colours. Dark surfaces become the terminal's own black
/// (`Reset`) so the terminal's background shows; text stays legible on it.
pub fn downsample16(buf: &mut Buffer) {
    for cell in buf.content.iter_mut() {
        if let Color::Rgb(r, g, b) = cell.fg {
            cell.fg = to_16(r, g, b, false);
        }
        if let Color::Rgb(r, g, b) = cell.bg {
            cell.bg = to_16(r, g, b, true);
        }
    }
}

/// No colour: foreground and background back to the terminal's own; a selected row (a non-black background)
/// becomes reversed so the selection stays visible.
pub fn strip(buf: &mut Buffer) {
    for cell in buf.content.iter_mut() {
        let marked = matches!(cell.bg, Color::Rgb(r, g, b) if (r as u16 + g as u16 + b as u16) / 3 > 24);
        cell.fg = Color::Reset;
        cell.bg = Color::Reset;
        if marked {
            cell.modifier.insert(ratatui::style::Modifier::REVERSED);
        }
    }
}

/// Nearest basic colour by hue and lightness (the 16-colour palettes differ between terminals, so the colour's
/// meaning is kept rather than its exact shade).
pub fn to_16(r: u8, g: u8, b: u8, background: bool) -> Color {
    let (rf, gf, bf) = (r as f32 / 255.0, g as f32 / 255.0, b as f32 / 255.0);
    let max = rf.max(gf).max(bf);
    let min = rf.min(gf).min(bf);
    let light = (max + min) / 2.0;
    let chroma = max - min;
    if chroma < 0.12 {
        // Greys: surfaces stay the terminal's black, text light grey or white.
        return if background {
            if light < 0.16 {
                Color::Reset
            } else {
                Color::DarkGray
            }
        } else if light > 0.8 {
            Color::White
        } else if light > 0.45 {
            Color::Gray
        } else {
            Color::DarkGray
        };
    }
    if background && light < 0.25 {
        // A faint tint (badge or diff background): the terminal's black, the text keeps the colour.
        return Color::Reset;
    }
    let hue = if max == rf {
        60.0 * (((gf - bf) / chroma) % 6.0)
    } else if max == gf {
        60.0 * ((bf - rf) / chroma + 2.0)
    } else {
        60.0 * ((rf - gf) / chroma + 4.0)
    };
    let hue = if hue < 0.0 { hue + 360.0 } else { hue };
    let bright = light > 0.5;
    match hue as u32 {
        0..=20 | 331..=360 => {
            if bright {
                Color::LightRed
            } else {
                Color::Red
            }
        }
        21..=70 => {
            if bright {
                Color::LightYellow
            } else {
                Color::Yellow
            }
        }
        71..=165 => {
            if bright {
                Color::LightGreen
            } else {
                Color::Green
            }
        }
        166..=210 => {
            if bright {
                Color::LightCyan
            } else {
                Color::Cyan
            }
        }
        211..=260 => {
            if bright {
                Color::LightBlue
            } else {
                Color::Blue
            }
        }
        _ => {
            if bright {
                Color::LightMagenta
            } else {
                Color::Magenta
            }
        }
    }
}

/// Replace every RGB colour in a drawn frame by its nearest xterm-256 colour.
pub fn downsample(buf: &mut Buffer) {
    for cell in buf.content.iter_mut() {
        if let Color::Rgb(r, g, b) = cell.fg {
            cell.fg = Color::Indexed(to_256(r, g, b));
        }
        if let Color::Rgb(r, g, b) = cell.bg {
            cell.bg = Color::Indexed(to_256(r, g, b));
        }
    }
}

/// Nearest xterm-256 colour: the closer of the 6×6×6 cube and the grey ramp.
pub fn to_256(r: u8, g: u8, b: u8) -> u8 {
    const LEVELS: [i32; 6] = [0, 95, 135, 175, 215, 255];
    let level = |v: u8| (0..6).min_by_key(|&i| (LEVELS[i] - v as i32).abs()).unwrap_or(0);
    let (ri, gi, bi) = (level(r), level(g), level(b));
    let cube = (LEVELS[ri], LEVELS[gi], LEVELS[bi]);
    let avg = (r as i32 + g as i32 + b as i32) / 3;
    let gi_ramp = ((avg - 8 + 5) / 10).clamp(0, 23);
    let grey = 8 + 10 * gi_ramp;
    let dist = |(cr, cg, cb): (i32, i32, i32)| (cr - r as i32).pow(2) + (cg - g as i32).pow(2) + (cb - b as i32).pow(2);
    if dist((grey, grey, grey)) < dist(cube) {
        (232 + gi_ramp) as u8
    } else {
        (16 + 36 * ri + 6 * gi + bi) as u8
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_terminal_decides_the_depth() {
        assert_eq!(detect_depth(None, None, Some("xterm-256color"), None), Depth::TrueColor);
        assert_eq!(detect_depth(None, Some("1"), Some("xterm"), None), Depth::None);
        assert_eq!(detect_depth(None, None, Some("linux"), None), Depth::Ansi16);
        assert_eq!(detect_depth(Some("256"), Some("1"), None, None), Depth::Ansi256);
        assert_eq!(to_256(255, 0, 0), 196);
    }
}
