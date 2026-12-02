# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Unified diffs for the tool `apply_patch`: read the diff of one or more files and apply its sections to the texts of the files in memory.

Nothing here touches the disk or the write gate. A section is only applied where its context and its removed lines stand in the file exactly as the diff says (a line number
alone is never enough: it is a hint where to look first, the nearest place with the right content wins; two equally near places are an error). The line counts in the
section headers are not trusted (a model often miscounts), the lines decide.
Standard library only.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

#: the longest diff the tool takes (characters)
MAX_PATCH_CHARS = 200_000
HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: ?(.*))?$")
GIT_HEADER = re.compile(r"^diff --git (?:a/)?(.+?) (?:b/)?(.+)$")
NULL_PATH = "/dev/null"


class PatchError(ValueError):
    """The diff cannot be read or one of its sections does not fit; the text names the section and says what to do."""


@dataclass
class Hunk:
    """One section (`@@ … @@`) of a diff: its lines as (`' '`, `'-'` or `'+'`, text) and which lines are marked "no newline at end of file"."""

    header: str
    old_start: int
    lines: list[tuple[str, str]] = field(default_factory=list)
    no_eol: set[int] = field(default_factory=set)
    #: line counts of the header (None when it names none)
    counts: tuple[int, int] | None = None

    def old_block(self) -> list[str]:
        """Return the lines the file must have here (context and removed lines)."""
        return [text for op, text in self.lines if op in " -"]

    def label(self, number: int, total: int) -> str:
        """Return how the section is named in a message."""
        return f"Section {number} of {total} ({self.header.strip()[:60]})"


@dataclass
class FilePatch:
    """The changes of one file: its path, whether the diff creates, deletes, renames or only mentions it (binary), and its sections."""

    old_path: str = ""
    new_path: str = ""
    created: bool = False
    deleted: bool = False
    renamed: bool = False
    binary: bool = False
    hunks: list[Hunk] = field(default_factory=list)

    @property
    def path(self) -> str:
        """Return the path the diff changes (the new one; the old one for a deleted file)."""
        return self.old_path if self.deleted or not self.new_path else self.new_path


def clean_path(raw: str) -> str:
    """Return the path of a header line without the time stamp, quotes and the `a/` `b/` prefix of git."""
    path = raw.split("\t", 1)[0].strip()
    if len(path) > 1 and path[0] == path[-1] == '"':
        path = path[1:-1]
    return path


def strip_prefix(path: str, prefix: str) -> str:
    """Return the path without a git prefix (`a/`, `b/`)."""
    return path.removeprefix(prefix)


def patch_paths(text: str) -> list[str]:
    """Return the paths a diff names without checking anything else (for the permission question before the call)."""
    found: list[str] = []
    for line in text.splitlines():
        if line.startswith("+++ "):
            path = clean_path(line[4:])
            if path != NULL_PATH:
                found.append(strip_prefix(path, "b/"))
        elif line.startswith("--- ") and not line.startswith("--- a/"):
            continue
        elif line.startswith("--- "):
            path = clean_path(line[4:])
            if path != NULL_PATH:
                found.append(strip_prefix(path, "a/"))
    return list(dict.fromkeys(found))


def check_size(text: str) -> None:
    """Raise `PatchError` for an empty diff or one that is too long."""
    if not text.strip():
        msg = "The diff is empty."
        raise PatchError(msg)
    if len(text) > MAX_PATCH_CHARS:
        msg = f"The diff is too large ({len(text)} characters, at most {MAX_PATCH_CHARS}). Split it into several calls."
        raise PatchError(msg)


def parse_patch(text: str) -> list[FilePatch]:
    """Read a unified diff (`git diff` or `diff -u`) into the patches of its files; `PatchError` when it has no file or an unreadable part."""
    check_size(text)
    lines = text.replace("\r\n", "\n").split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    patches: list[FilePatch] = []
    current: FilePatch | None = None
    index = 0
    while index < len(lines):
        line = lines[index]
        header = GIT_HEADER.match(line)
        if header:
            current = FilePatch(old_path=header.group(1), new_path=header.group(2))
            patches.append(current)
        elif is_file_header(lines, index):
            if current is None or current.hunks:
                current = FilePatch()
                patches.append(current)
            apply_names(current, clean_path(line[4:]), clean_path(lines[index + 1][4:]))
            index += 1
        elif line.startswith("@@"):
            if current is None:
                msg = "The file header (--- a/path and +++ b/path) is missing before the first section (@@)."
                raise PatchError(msg)
            hunk, index = read_hunk(lines, index)
            current.hunks.append(hunk)
            continue
        elif current is not None and not current.hunks:
            note_extended_header(current, line)
        index += 1
    if not patches:
        msg = "The diff names no file (expected: diff --git, or --- a/path and +++ b/path, then sections with @@)."
        raise PatchError(msg)
    return patches


def is_file_header(lines: list[str], index: int) -> bool:
    """Tell whether the line at `index` is the `---` line of a file header (followed by a `+++` line)."""
    return (
        lines[index].startswith("--- ")
        and index + 1 < len(lines)
        and lines[index + 1].startswith("+++ ")
    )


def note_extended_header(patch: FilePatch, line: str) -> None:
    """Take what a line of the extended git header says about the file (new, deleted, renamed, binary)."""
    if line.startswith("new file mode"):
        patch.created = True
    elif line.startswith("deleted file mode"):
        patch.deleted = True
    elif line.startswith(("rename from ", "rename to ")):
        patch.renamed = True
    elif line.startswith(("Binary files ", "GIT binary patch")):
        patch.binary = True


def apply_names(patch: FilePatch, old: str, new: str) -> None:
    """Take the paths of the `---` and `+++` lines (git prefixes stripped; `/dev/null` means created or deleted)."""
    if old == NULL_PATH:
        patch.created = True
        patch.old_path = ""
    else:
        patch.old_path = (
            strip_prefix(old, "a/")
            if (not patch.old_path or old.startswith("a/"))
            else patch.old_path
        )
    if new == NULL_PATH:
        patch.deleted = True
        patch.new_path = ""
    else:
        patch.new_path = (
            strip_prefix(new, "b/")
            if (not patch.new_path or new.startswith("b/"))
            else patch.new_path
        )


def read_hunk(lines: list[str], start: int) -> tuple[Hunk, int]:
    """Read the section whose header is at `lines[start]`; return it and the index of the first line after it."""
    match = HUNK_HEADER.match(lines[start])
    if not match:
        msg = f"Cannot read the section header: {lines[start][:80]!r} (expected: @@ -start,count +start,count @@)."
        raise PatchError(msg)
    hunk = Hunk(lines[start], int(match.group(1)))
    if match.group(2) is not None or match.group(4) is not None:
        hunk.counts = (int(match.group(2) or 1), int(match.group(4) or 1))
    index = start + 1
    while index < len(lines):
        line = lines[index]
        if line.startswith(("@@ ", "diff --git ")) or (
            line.startswith("--- ")
            and index + 1 < len(lines)
            and lines[index + 1].startswith("+++ ")
        ):
            break
        if line.startswith("\\"):
            if hunk.lines:
                hunk.no_eol.add(len(hunk.lines) - 1)
        elif line[:1] in {" ", "-", "+"}:
            hunk.lines.append((line[0], line[1:]))
        elif line == "":
            hunk.lines.append((" ", ""))  # an empty context line whose blank was lost
        else:
            msg = f"Cannot read a line of the section (it must begin with a space, - or +): {line[:80]!r}."
            raise PatchError(msg)
        index += 1
    trim_blank_tail(hunk)
    if not any(op != " " for op, _ in hunk.lines):
        msg = f"The section {hunk.header.strip()[:60]} changes nothing (no line with - or +)."
        raise PatchError(msg)
    return hunk, index


def trim_blank_tail(hunk: Hunk) -> None:
    """Drop blank context lines at the end that the header counts do not ask for (the blank line before the next part of the diff)."""
    if hunk.counts is None:
        return
    old_wanted, new_wanted = hunk.counts
    old_seen = new_seen = 0
    for position, (op, _text) in enumerate(hunk.lines):
        if old_seen >= old_wanted and new_seen >= new_wanted:
            rest = hunk.lines[position:]
            if all(o == " " and t == "" for o, t in rest):
                del hunk.lines[position:]
            return
        old_seen += op in " -"
        new_seen += op in " +"


def same(a: str, b: str, *, loose: bool) -> bool:
    """Compare two lines (the loose way ignores blanks at the end)."""
    return a.rstrip() == b.rstrip() if loose else a == b


def find_block(
    content: list[str], block: list[str], expected: int, floor: int, *, loose: bool
) -> list[int]:
    """Return the nearest positions (at `floor` or later) where `block` stands in the lines, nearest to `expected` first; those at the same distance come together."""
    size = len(block)
    hits = [
        at
        for at in range(floor, len(content) - size + 1)
        if all(same(content[at + k], block[k], loose=loose) for k in range(size))
    ]
    if not hits:
        return []
    best = min(abs(at - expected) for at in hits)
    return [at for at in hits if abs(at - expected) == best]


def mismatch_hint(content: list[str], block: list[str], expected: int) -> str:
    """Say where the section differs from the file: the first line of the block that is not there, with the most similar line of the file."""
    if not block:
        return ""
    first = next((line for line in block if line.strip()), block[0])
    stripped = [line.strip() for line in content]
    if first.strip() in stripped:
        at = min(
            (i for i, s in enumerate(stripped) if s == first.strip()),
            key=lambda i: abs(i - expected),
        )
        for k, wanted in enumerate(block):
            if at + k >= len(content) or content[at + k].rstrip() != wanted.rstrip():
                have = content[at + k] if at + k < len(content) else "(end of file)"
                return f" From line {at + 1} the file matches up to line {at + k}; line {at + k + 1} reads {have.strip()[:90]!r}, the diff expects {wanted.strip()[:90]!r}."
    close = difflib.get_close_matches(first.strip(), stripped, n=2, cutoff=0.6)
    if close:
        where = stripped.index(close[0]) + 1
        return f" Line {where} is similar: {close[0][:90]!r}; the diff expects {first.strip()[:90]!r}. Build the diff again from the current text of the file (read_file)."
    return f" The line {first.strip()[:90]!r} does not occur in the file. Build the diff again from the current text of the file (read_file)."


def apply_hunks(text: str, hunks: list[Hunk]) -> str:
    """Return the text with the sections applied one after the other (the later ones count with the shift the earlier ones made); `PatchError` for the first section that does not fit."""
    final_newline = text.endswith("\n") or not text
    crlf = "\r\n" in text
    content = text.split("\n")
    if content and content[-1] == "":
        content.pop()
    content = [line.removesuffix("\r") for line in content]
    delta = 0
    floor = 0
    total = len(hunks)
    for number, hunk in enumerate(hunks, 1):
        old = hunk.old_block()
        new = [t for op, t in hunk.lines if op in " +"]
        expected = max(hunk.old_start - (1 if old else 0), 0) + delta
        if old:
            at = pick_place(content, old, expected, floor, hunk.label(number, total))
        else:
            at = expected if expected >= len(content) else 0
            if hunk.old_start != 0 and expected < len(content):
                msg = f"{hunk.label(number, total)} has no context lines: the place cannot be verified. Give at least one context line (a space at the start of the line)."
                raise PatchError(msg)
            at = max(min(at, len(content)), floor)
        end_of_file = at + len(old) >= len(content)
        content[at : at + len(old)] = new
        delta += len(new) - len(old)
        floor = at + len(new)
        if end_of_file and hunk.lines:
            last_new = max(
                (i for i, (op, _t) in enumerate(hunk.lines) if op in " +"), default=None
            )
            final_newline = not (last_new is not None and last_new in hunk.no_eol)
    ending = "\r\n" if crlf else "\n"
    body = ending.join(content)
    return body + (ending if final_newline and content else "")


def pick_place(
    content: list[str], old: list[str], expected: int, floor: int, label: str
) -> int:
    """Return the line where the lines `old` stand in `content`: exactly first, then ignoring blanks at the line ends; `PatchError` when there is none or two equally good ones."""
    for loose in (False, True):
        hits = find_block(content, old, expected, floor, loose=loose)
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            lines = ", ".join(str(h + 1) for h in hits[:4])
            msg = f"{label} fits at several equally near places (lines {lines}). Give more context lines."
            raise PatchError(msg)
    earlier = find_block(content, old, expected, 0, loose=True)
    if earlier:
        msg = f"{label} lies before the end of the previous section (line {earlier[0] + 1}). The sections must follow the order of the file."
        raise PatchError(msg)
    msg = (
        f"{label} does not fit the file: the context and removed lines do not stand there like this."
        + mismatch_hint(content, old, expected)
    )
    raise PatchError(msg)


def created_text(patch: FilePatch) -> str:
    """Return the text of a new file from the sections of its diff (only added lines count)."""
    if any(op != "+" for hunk in patch.hunks for op, _t in hunk.lines):
        msg = "A new file may only have lines with + in the diff."
        raise PatchError(msg)
    return apply_hunks("", patch.hunks)
