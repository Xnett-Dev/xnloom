//! The brand (name, tagline, parts), from src/xnloom/brand.json: the same file the Python package and the interface read,
//! so the name is never written here by hand.
use serde_json::Value;
use std::sync::LazyLock;

static BRAND: LazyLock<Value> = LazyLock::new(|| serde_json::from_str(include_str!("../../src/xnloom/brand.json")).expect("src/xnloom/brand.json is JSON"));

/// A top-level text of the brand: "name", "company", "byline", "tagline", "description", "command".
pub fn text(key: &str) -> &'static str {
    BRAND[key].as_str().unwrap_or_default()
}

/// The name of a part, such as "desktop": "xnloom desktop".
#[allow(dead_code)]
pub fn part(key: &str) -> &'static str {
    BRAND["parts"][key].as_str().unwrap_or_default()
}
