"""Which of the host's tools do what.

The checks of a run go by tool names: what changed a file, what was only a search, whose results are sources. The
defaults are xnloom's own tools; a platform with other tools passes its own ToolRoles in RunSpec.roles.
"""
from collections.abc import Callable
from dataclasses import dataclass


def _delegated_research(tool: str, arguments: dict) -> bool:
    return tool == "delegate" and bool(arguments.get("research", True))


@dataclass(frozen=True)
class ToolRoles:
    edit: frozenset = frozenset({"write_file", "edit_file", "generate_image", "edit_image"})   # change files (pictures too)
    commit: frozenset = frozenset({"git_commit", "run_command"})    # commit or push, or can (a shell command)
    explore: frozenset = frozenset({"list_files", "read_file", "count_lines", "search_files", "repo_map", "search_code", "search_memory"})
    # Results whose addresses count as seen. Other tools (memory, files) can carry private addresses; those never become
    # "sources" that are shown.
    sources: frozenset = frozenset({"web_search", "web_fetch", "delegate"})
    # Work on the user's own files and systems: the web is no source for an answer about it.
    own_work: frozenset = frozenset({"read_file", "count_lines", "search_files", "repo_map", "search_code", "diagnostics", "write_file", "edit_file",
                                     "git_commit", "run_command", "generate_image", "edit_image"})
    research: Callable[[str, dict], bool] = _delegated_research     # the call gives research to a helper
    helper: str = "a sub-agent (delegate, with a self-contained task without personal details)"   # in notes to the model


DEFAULT = ToolRoles()
