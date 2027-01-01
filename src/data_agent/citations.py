"""Citations in answers: `[n]` markers, a Sources list, and `#Qn` links to the
tool step that produced a number.

The web app renders the markers as superscripts (web/src/citations.ts).
"""

import re

# Tools whose results can be cited; each result gets a ref (Q1, Q2, ...).
CITABLE = {"run_sql", "run_python", "search_clinical_trials", "search_pubmed", "read_document"}

SOURCES_HEADING = re.compile(
    r"^[ \t]*(?:\*\*Sources:?\*\*|#{1,6}[ \t]+Sources):?[ \t]*$", re.I | re.M
)
ENTRY = re.compile(r"^[ \t]*(\d+)\.[ \t]+\S", re.M)
MARKER = re.compile(r"\[(\d+)\](?!\()")
REF_LINK = re.compile(r"\[([^\]]*)\]\(#(Q\d+)\)")
REF_PREFIX = re.compile(r"^Ref (Q\d+)\.")
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)

FIX_NOTE = (
    "[Your answer above is missing citations: {problems}. Write ONLY the missing part, to be "
    "added right under your answer: a **Sources** heading (if missing) and a numbered entry "
    "for each [n] marker you used, in the required format. No other text.]"
)
REWRITE_NOTE = (
    "[Your answer above has no [n] citation markers. Write it again in full, with the same "
    "wording, adding [n] after key numbers and facts (grouped as # Citations says) and "
    "ending with the **Sources** list in the required format. Output only the answer.]"
)


def split(text: str) -> tuple[str, str | None]:
    """(body, sources): the text before the last Sources heading, and the list after it."""
    headings = list(SOURCES_HEADING.finditer(text))
    if not headings:
        return text, None
    last = headings[-1]
    return text[: last.start()], text[last.end() :]


def markers(text: str) -> set[int]:
    """The [n] markers in the body (not in code, not link text)."""
    body, _ = split(text)
    return {int(n) for n in MARKER.findall(CODE.sub("", body))}


def entries(text: str) -> set[int]:
    _, sources = split(text)
    return {int(n) for n in ENTRY.findall(sources)} if sources else set()


def problems(text: str) -> list[str]:
    """What a model call must add: a missing Sources list, markers without entries."""
    found = []
    if split(text)[1] is None:
        found.append("there is no Sources list")
    dangling = sorted(markers(text) - entries(text))
    if dangling and split(text)[1] is not None:
        found.append("no entry for " + ", ".join(f"[{n}]" for n in dangling))
    return found


def needs_markers(text: str) -> bool:
    """States numbers (outside code) but has no [n] markers."""
    body, _ = split(text)
    return not markers(text) and bool(re.search(r"\d", CODE.sub("", body)))


def drop_unknown_refs(text: str, refs: set[str]) -> str:
    """Remove links to tool steps that don't exist (an invented #Qn)."""
    return REF_LINK.sub(lambda m: m.group(0) if m.group(2) in refs else "", text)


def result_count(history: list[dict]) -> int:
    """Tool results so far in the chat: refs are numbered from this."""
    return sum(
        1
        for message in history
        if message["role"] == "user" and isinstance(message["content"], list)
        for block in message["content"]
        if block.get("type") == "tool_result"
    )


def refs_in(history: list[dict]) -> set[str]:
    """The refs given to tool results in the chat."""
    refs = set()
    for message in history:
        if message["role"] != "user" or not isinstance(message["content"], list):
            continue
        for block in message["content"]:
            if block.get("type") != "tool_result":
                continue
            content = block["content"]
            if isinstance(content, list):
                content = content[0].get("text", "") if content else ""
            match = REF_PREFIX.match(content)
            if match:
                refs.add(match.group(1))
    return refs


def with_ref(content, ref: str):
    """A tool result's content, starting with its ref for Claude to cite."""
    if isinstance(content, list):
        return [{"type": "text", "text": f"Ref {ref}."}, *content]
    return f"Ref {ref}.\n{content}"
