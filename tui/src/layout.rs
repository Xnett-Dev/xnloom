//! Panes in a tab, as a tree of splits like tmux's. Nothing is drawn here: this says where each pane goes.

use ratatui::layout::Rect;
use serde_json::{json, Value};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Dir {
    Left,
    Right,
    Up,
    Down,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Node {
    Pane(usize),
    /// Two parts next to each other (`side`) or one above the other; `share` is the first part's percent.
    Split {
        side: bool,
        share: u16,
        first: Box<Node>,
        second: Box<Node>,
    },
}

impl Node {
    pub fn panes(&self) -> Vec<usize> {
        match self {
            Node::Pane(id) => vec![*id],
            Node::Split { first, second, .. } => [first.panes(), second.panes()].concat(),
        }
    }

    pub fn has(&self, id: usize) -> bool {
        match self {
            Node::Pane(p) => *p == id,
            Node::Split { first, second, .. } => first.has(id) || second.has(id),
        }
    }

    /// Splits the pane `at` in two halves; the new pane goes right of it (`side`) or under it. False if `at` is not here.
    pub fn split(&mut self, at: usize, new: usize, side: bool) -> bool {
        match self {
            Node::Pane(p) if *p == at => {
                *self = Node::Split { side, share: 50, first: Box::new(Node::Pane(at)), second: Box::new(Node::Pane(new)) };
                true
            }
            Node::Pane(_) => false,
            Node::Split { first, second, .. } => first.split(at, new, side) || second.split(at, new, side),
        }
    }

    /// The tree without the pane; the part beside it takes its room. None when it was the last pane.
    pub fn without(self, id: usize) -> Option<Node> {
        match self {
            Node::Pane(p) if p == id => None,
            Node::Pane(_) => Some(self),
            Node::Split { side, share, first, second } => match (first.without(id), second.without(id)) {
                (Some(a), Some(b)) => Some(Node::Split { side, share, first: Box::new(a), second: Box::new(b) }),
                (Some(only), None) | (None, Some(only)) => Some(only),
                (None, None) => None,
            },
        }
    }

    /// Makes the pane `id` larger (`by` > 0) or smaller in the direction of `side`, by percent of the split it is in.
    pub fn grow(&mut self, id: usize, side: bool, by: i16) -> bool {
        let Node::Split { side: s, share, first, second } = self else { return false };
        if first.grow(id, side, by) || second.grow(id, side, by) {
            return true;
        }
        if *s != side || !(first.has(id) || second.has(id)) {
            return false;
        }
        let by = if first.has(id) { by } else { -by };
        *share = (*share as i16 + by).clamp(10, 90) as u16;
        true
    }

    /// Where each pane goes in `r`, and the lines between panes that are next to each other.
    pub fn place(&self, r: Rect, panes: &mut Vec<(usize, Rect)>, lines: &mut Vec<Rect>) {
        match self {
            Node::Pane(id) => panes.push((*id, r)),
            Node::Split { side: true, share, first, second } if r.width >= 3 => {
                let left = ((r.width - 1) as u32 * *share as u32 / 100).max(1) as u16;
                first.place(Rect { width: left, ..r }, panes, lines);
                lines.push(Rect { x: r.x + left, width: 1, ..r });
                second.place(Rect { x: r.x + left + 1, width: r.width - left - 1, ..r }, panes, lines);
            }
            Node::Split { side: false, share, first, second } if r.height >= 2 => {
                // A pane starts with its own title line, which is the line between the two.
                let top = (r.height as u32 * *share as u32 / 100).max(1) as u16;
                first.place(Rect { height: top, ..r }, panes, lines);
                second.place(Rect { y: r.y + top, height: r.height - top, ..r }, panes, lines);
            }
            // Too small to share: the first part gets it.
            Node::Split { first, second, .. } => {
                first.place(r, panes, lines);
                for id in second.panes() {
                    panes.push((id, Rect { width: 0, height: 0, ..r }));
                }
            }
        }
    }

    /// The tree as a layout keeps it: `pane` gives what a pane holds.
    pub fn save(&self, pane: &impl Fn(usize) -> Value) -> Value {
        match self {
            Node::Pane(id) => json!({ "pane": pane(*id) }),
            Node::Split { side, share, first, second } => {
                json!({ "split": if *side { "side" } else { "stack" }, "share": share, "first": first.save(pane), "second": second.save(pane) })
            }
        }
    }

    /// A saved tree again; `pane` makes a pane of what it held and gives its number.
    pub fn load(data: &Value, pane: &mut impl FnMut(&Value) -> usize) -> Option<Node> {
        if data["pane"].is_object() {
            return Some(Node::Pane(pane(&data["pane"])));
        }
        let side = match data["split"].as_str()? {
            "side" => true,
            "stack" => false,
            _ => return None,
        };
        let share = data["share"].as_u64().unwrap_or(50).clamp(10, 90) as u16;
        let first = Node::load(&data["first"], pane);
        let second = Node::load(&data["second"], pane);
        match (first, second) {
            (Some(a), Some(b)) => Some(Node::Split { side, share, first: Box::new(a), second: Box::new(b) }),
            (one, other) => one.or(other),
        }
    }
}

/// The pane next to `from` in a direction: the nearest one that lies along it, the one that shares most of its edge first.
pub fn neighbour(areas: &[(usize, Rect)], from: usize, dir: Dir) -> Option<usize> {
    let (_, f) = *areas.iter().find(|(id, _)| *id == from)?;
    let overlap = |a0: u16, a1: u16, b0: u16, b1: u16| a1.min(b1).saturating_sub(a0.max(b0));
    areas
        .iter()
        .filter(|(id, r)| *id != from && r.width > 0 && r.height > 0)
        .filter_map(|(id, r)| {
            let (gap, shared) = match dir {
                Dir::Right if r.x >= f.right() => (r.x - f.right(), overlap(f.y, f.bottom(), r.y, r.bottom())),
                Dir::Left if r.right() <= f.x => (f.x - r.right(), overlap(f.y, f.bottom(), r.y, r.bottom())),
                Dir::Down if r.y >= f.bottom() => (r.y - f.bottom(), overlap(f.x, f.right(), r.x, r.right())),
                Dir::Up if r.bottom() <= f.y => (f.y - r.bottom(), overlap(f.x, f.right(), r.x, r.right())),
                _ => return None,
            };
            (shared > 0).then_some((gap, std::cmp::Reverse(shared), *id))
        })
        .min()
        .map(|(_, _, id)| id)
}

/// A tab: its panes, the one with the keys, and whether that one fills the tab.
#[derive(Clone, Debug)]
pub struct Tab {
    pub root: Node,
    pub focus: usize,
    pub zoom: bool,
}

impl Tab {
    pub fn new(pane: usize) -> Self {
        Self { root: Node::Pane(pane), focus: pane, zoom: false }
    }

    /// Where each pane goes; a zoomed tab shows its focused pane only.
    pub fn areas(&self, r: Rect) -> (Vec<(usize, Rect)>, Vec<Rect>) {
        let (mut panes, mut lines) = (vec![], vec![]);
        if self.zoom {
            panes.push((self.focus, r));
        } else {
            self.root.place(r, &mut panes, &mut lines);
        }
        (panes, lines)
    }

    /// Closes a pane; the focus goes to the pane that took its room. False when it was the last one.
    pub fn close(&mut self, id: usize) -> bool {
        let order = self.root.panes();
        let Some(root) = self.root.clone().without(id) else { return false };
        self.root = root;
        if self.focus == id {
            let at = order.iter().position(|p| *p == id).unwrap_or(0);
            let left = self.root.panes();
            self.focus = left[at.saturating_sub(1).min(left.len() - 1)];
        }
        self.zoom = false;
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn r(width: u16, height: u16) -> Rect {
        Rect { x: 0, y: 0, width, height }
    }

    #[test]
    fn a_pane_is_split_beside_and_under_and_closed_again() {
        let mut tab = Tab::new(1);
        assert!(tab.root.split(1, 2, true));
        assert!(tab.root.split(2, 3, false));
        assert!(!tab.root.split(9, 4, true));
        assert_eq!(tab.root.panes(), [1, 2, 3]);
        let (panes, lines) = tab.areas(r(81, 20));
        assert_eq!(panes, [(1, Rect::new(0, 0, 40, 20)), (2, Rect::new(41, 0, 40, 10)), (3, Rect::new(41, 10, 40, 10))]);
        assert_eq!(lines, [Rect::new(40, 0, 1, 20)]);

        tab.focus = 2;
        assert!(tab.close(2));
        assert_eq!(tab.root, Node::Split { side: true, share: 50, first: Box::new(Node::Pane(1)), second: Box::new(Node::Pane(3)) });
        assert_eq!(tab.focus, 1);
        assert!(tab.close(3));
        assert_eq!(tab.root, Node::Pane(1));
        assert!(!tab.close(1), "the last pane stays");
    }

    #[test]
    fn a_zoomed_tab_shows_one_pane() {
        let mut tab = Tab::new(1);
        tab.root.split(1, 2, true);
        tab.focus = 2;
        tab.zoom = true;
        assert_eq!(tab.areas(r(80, 24)).0, [(2, r(80, 24))]);
    }

    #[test]
    fn the_pane_next_to_one_is_found_by_direction() {
        // 1 | 2
        // 1 | 3
        let mut root = Node::Pane(1);
        root.split(1, 2, true);
        root.split(2, 3, false);
        let (mut panes, mut lines) = (vec![], vec![]);
        root.place(r(81, 20), &mut panes, &mut lines);
        assert_eq!(neighbour(&panes, 1, Dir::Right), Some(2), "the upper one shares the edge first");
        assert_eq!(neighbour(&panes, 3, Dir::Left), Some(1));
        assert_eq!(neighbour(&panes, 2, Dir::Down), Some(3));
        assert_eq!(neighbour(&panes, 3, Dir::Up), Some(2));
        assert_eq!(neighbour(&panes, 1, Dir::Left), None);
        assert_eq!(neighbour(&panes, 2, Dir::Right), None);
    }

    #[test]
    fn a_pane_grows_in_the_split_of_its_direction() {
        let mut root = Node::Pane(1);
        root.split(1, 2, true);
        root.split(2, 3, false);
        assert!(root.grow(3, true, 10), "3 is in the right half");
        assert!(!root.grow(1, false, 10), "1 is in no split above or below");
        let Node::Split { share, second, .. } = &root else { panic!() };
        assert_eq!(*share, 40);
        assert!(matches!(**second, Node::Split { share: 50, .. }));
        root.grow(1, true, 100);
        assert!(matches!(root, Node::Split { share: 90, .. }), "a pane keeps some room");
    }

    #[test]
    fn a_layout_is_saved_and_read_again() {
        let mut root = Node::Pane(1);
        root.split(1, 2, false);
        let saved = root.save(&|id| json!({ "kind": "chat", "n": id }));
        assert_eq!(saved["split"], "stack");
        assert_eq!(saved["second"]["pane"]["n"], 2);
        let mut seen = vec![];
        let again = Node::load(&saved, &mut |p| {
            seen.push(p["n"].as_u64().unwrap());
            seen.len() + 10
        });
        assert_eq!(seen, [1, 2]);
        assert_eq!(again.unwrap().panes(), [11, 12]);
        assert_eq!(Node::load(&json!({ "split": "sideways" }), &mut |_| 1), None);
    }

    #[test]
    fn a_window_too_small_to_share_gives_it_to_the_first() {
        let mut root = Node::Pane(1);
        root.split(1, 2, true);
        let (mut panes, mut lines) = (vec![], vec![]);
        root.place(r(2, 5), &mut panes, &mut lines);
        assert_eq!(panes, [(1, r(2, 5)), (2, Rect::new(0, 0, 0, 0))]);
    }
}
