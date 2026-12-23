"""One adapter per harness."""
from bench.adapters.aider import Aider
from bench.adapters.codex import Codex
from bench.adapters.opencode import Opencode
from bench.adapters.pibolt import PiBolt
from bench.adapters.xnloom import XnHarness, XnHarnessB, XnSession, XnSessionB

ADAPTERS = {a.name: a for a in (XnHarness, Aider, Opencode, Codex)}
# Optional clients are always selected explicitly.
EXTRA = {a.name: a for a in (XnHarnessB, XnSession, XnSessionB, PiBolt)}
