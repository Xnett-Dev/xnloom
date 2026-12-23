"""An answer may not say that files were changed or committed when no tool did it.

Small models sometimes report a change after a run that only read the files. This check is deterministic: the claim is
found in the text, the evidence is the run's own executed write tools. The run goes back once with the facts; if the
claim is still there, the answer is delivered with a plain correction. English and Norwegian claims are recognised.
"""
import re

from xnloom import brand
from xnloom.harness.roles import DEFAULT, ToolRoles

FILE = re.compile(r"(?<![\w:/])(?:[\w.-]+/)*[\w-]+\.(?:py|ya?ml|tsx?|jsx?|sh|rs|md|json|css|html|sql|toml|conf|cfg|ini|service|j2|go|png|jpe?g|webp|gif|svg)\b")
_CHANGED = re.compile(
    r"\b(?:jeg|vi) har (?:n[åa] )?(?:oppdatert|endret|lagt (?:til|inn)|implementert|rettet|fikset|skrevet om|opprettet|fjernet)\b|"
    r"\b(?:jeg|vi) har (?:n[åa] |no )?(?:laget|lagd|laga|lagret|lagra|generert|redigert|endra)\b|"
    r"\b(?:er|ble|vart) (?:n[åa] |no )?(?:implementert|oppdatert|lagt inn|endret|endra|lagret|lagra|laget|lagd|laga|generert|redigert)\b|"
    r"\b(?:lagret|lagra|saved) (?:det |it )?(?:som|as)\b|\bimplementert\s*✅|"
    r"\b(?:i|we)(?: have|'ve)? (?:now )?(?:updated|changed|added|implemented|fixed|modified|rewrote|created|removed)\b|"
    r"\b(?:i|we)(?: have|'ve)? (?:now )?(?:saved|generated|edited)\b|"
    r"\b(?:has|have|is|was) been (?:updated|changed|implemented|modified|added|saved|generated|edited|created)\b|\bis (?:now )?saved\b", re.I)
_COMMITTED = re.compile(
    r"\b(?:jeg|vi) har (?:n[åa] )?(?:committe[dt]|pushe[dt])\b|\b(?:er|ble) (?:n[åa] )?(?:committe[dt]|pushe[dt])\b|"
    r"\b(?:i|we)(?: have|'ve)? (?:now )?(?:committed|pushed)\b|\b(?:has|have) been (?:committed|pushed)\b", re.I)

# Product names that look like files: "Node.js has been updated to 24.2".
_PRODUCT = re.compile(r"\b(?:node|next|nuxt|vue|react|express|three|d3|chart|alpine|ember|socket|discord|nest)\.js\b", re.I)
# In front of the claim, in the same sentence: nothing happened, or it has not happened yet. Only in front of it: "I have
# updated patch.yml so it reboots when needed" is a claim.
_NOT = re.compile(r"\b(?:ingen|ingenting|ikke|aldri|uten|nothing|no|not|never|none|without|n[åa]r|hvis|dersom|etter at|f[øo]r|skal|vil|"
                  r"when|once|if|after|before|until|will|shall|should|would|could|kan|can)\b|n't\b", re.I)
# A sentence about something else than a file: a development task, a note, a routine.
_OTHER = re.compile(r"utviklingsoppgave|utviklingssak|\boppgaven?\b|development task|\btask #|\b(?:sak|case|issue) #?\d|\bnotat|\bminnet\b|"
                    r"\bmemory\b|\bnote\b|\brutine|\broutine|\bfunn(?:et)?\b|\bfinding\b|\buendret\b|\bunchanged\b", re.I)
# History, not this run: "Siste commit 3471fd1 ble pushet i går av deg."
_HISTORY = re.compile(r"\b(?:siste|forrige|tidligere|i g[åa]r|last|latest|previous|earlier|yesterday|ago|siden|av|by)\b|\b20\d\d-\d\d", re.I)
_FIRST_PERSON = re.compile(r"^(?:jeg|vi|i|we)\b", re.I)

NOTE = ("Check before you answer: your answer says that files were changed, committed or pushed, but no tool did that in this run. "
        "Reading a file does not change it. If you were asked to make the change "
        "and have the tools for it, use them and confirm it with git_status or git_diff. Otherwise say plainly what has "
        "not been done yet and what is needed. If you mean an earlier change, check that it really is there.")
CORRECTION = ("\n\n---\n**{product}:** No file was changed or committed in this run. The text above may describe a change that has "
              "not been made.")
NOT_COMMITTED = "\n\n---\n**{product}:** Files were changed in this run, but nothing was committed or pushed."


def correction(tools_used: list, roles: ToolRoles = DEFAULT, product: str = brand.NAME) -> str:
    return (NOT_COMMITTED if executed(tools_used, roles.edit | roles.commit) else CORRECTION).format(product=product)


def executed(tools_used: list, tools: frozenset) -> bool:
    """One of these tools ran. A call that was refused or only waits for approval is no evidence."""
    return any(t.get("tool") in tools and t.get("status") == "executed" for t in tools_used if isinstance(t, dict))


def _claim(sentence: str, pattern) -> re.Match | None:
    """The sentence states as done what the pattern names: not a question, a plan, a condition or a denial."""
    if sentence.rstrip().endswith("?") or _OTHER.search(sentence):
        return None
    return next((m for m in pattern.finditer(sentence) if not _NOT.search(sentence[:m.start()])), None)


def unsupported(answer: str, tools_used: list, roles: ToolRoles = DEFAULT) -> bool:
    """The answer claims a file change or a commit, and no tool that can do that was executed in this run (specialists
    included). Editing a file is no evidence for "committed"."""
    text = _PRODUCT.sub("", answer or "")
    committed = executed(tools_used, roles.commit)
    changed = committed or executed(tools_used, roles.edit)
    named = bool(FILE.search(text))
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        if not committed and (m := _claim(sentence, _COMMITTED)) and (_FIRST_PERSON.match(m.group(0)) or not _HISTORY.search(sentence)):
            return True
        if not changed and named and (m := _claim(sentence, _CHANGED)):
            # "I have updated the playbooks:" with the files listed below; "nginx has been updated" needs its file.
            # A passive sentence about history ("config.yml ble endret i går") is no claim about this run.
            if _FIRST_PERSON.match(m.group(0)) or "✅" in m.group(0) or FILE.search(sentence) and not _HISTORY.search(sentence):
                return True
    return False
