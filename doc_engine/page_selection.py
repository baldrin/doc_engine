"""Page selection: which pages of a file leave its source.

A selection is written as pages and ranges with commas between them, spaces allowed:

    1-3            pages 1 to 3
    1,5,7          three single pages
    1-5, 9, 56-60  ranges and single pages together
    10-            page 10 to the end of the file

Nothing written means every page; there is no word for "all". Page numbers start at 1 and are the file's own:
a selected page keeps its number everywhere. The pages are sent in the file's order, once each, whatever
order or repeats were written.

Two checks, at two moments:
  parse()   needs no file. What is malformed, page 0, a negative number or a range written backwards is refused.
            A flow's own pages are checked this way in the builder, a caller's when the run is submitted.
  select()  needs the file's length. A range that starts inside the file and runs past the end is trimmed and
            a note says so; a single page the file does not have is refused, and so is a range that lies wholly
            past the end ("45-50" on 40 pages); a selection that leaves no page is refused.

Only PDF files have their pages selected. For an image or a text file the setting is ignored, with a note.
"""
from __future__ import annotations

import re
from typing import Any

MAX_SPEC_CHARS = 2000            # a selection is typed by a person; nothing real comes near this
_PART = re.compile(r"([0-9]+)\s*(-)?\s*([0-9]+)?")       # the digits 0 to 9 only, as the screens check it


class PagesError(ValueError):
    """A page selection that cannot be used, said in words for the person who wrote it."""


def page_ranges(pages: list[int]) -> str:
    """[1,2,3,7] -> '1-3, 7'"""
    if not pages:
        return ""
    ps = sorted(set(pages))
    out = []
    start = prev = ps[0]
    for p in ps[1:]:
        if p == prev + 1:
            prev = p
            continue
        out.append(f"{start}-{prev}" if prev > start else f"{start}")
        start = prev = p
    out.append(f"{start}-{prev}" if prev > start else f"{start}")
    return ", ".join(out)


def clean(spec: Any) -> str:
    """A selection as text, trimmed. None and nothing but spaces are both "nothing written"."""
    if spec is None:
        return ""
    if isinstance(spec, bool) or not isinstance(spec, (str, int)):
        raise PagesError('Pages must be written as text, such as "1-5, 9".')
    return str(spec).strip()


def parse(spec: Any) -> list[tuple[int, int | None]]:
    """The parts of a selection, in the order written: (first, last), with last None for an open end ("10-").
    A single page is (n, n). Nothing written gives no parts, which means every page.
    PagesError says what is wrong with anything else."""
    text = clean(spec)
    if not text:
        return []
    if len(text) > MAX_SPEC_CHARS:
        raise PagesError(f"The pages are {len(text):,} characters long. The most that can be written is {MAX_SPEC_CHARS:,}.")
    how = 'Write pages and ranges with commas between them, such as "1-5, 9, 56-60" or "10-".'
    out: list[tuple[int, int | None]] = []
    for raw in text.split(","):
        part = raw.strip()
        if not part:
            raise PagesError(f"There is a comma with no page beside it. {how}")
        if part.startswith("-"):
            # "-3" is a negative number, or a range with no first page. Neither is a page.
            raise PagesError(f'"{part}" is not a page: page numbers start at 1, and a range needs its first page. {how}')
        m = _PART.fullmatch(part)
        if m is None:
            raise PagesError(f'"{part}" is not a page or a range of pages. {how}')
        first = int(m.group(1))
        dash, second = m.group(2), m.group(3)
        if dash is None and second is not None:      # "3 5": two numbers and nothing between them
            raise PagesError(f'"{part}" is not a page or a range of pages. {how}')
        if first < 1 or (second is not None and int(second) < 1):
            raise PagesError(f'"{part}" names page 0. Page numbers start at 1.')
        if dash is None:
            out.append((first, first))
        elif second is None:
            out.append((first, None))
        else:
            last = int(second)
            if last < first:
                raise PagesError(f'"{part}" runs backwards. Write it as {last}-{first}.')
            out.append((first, last))
    return out


def problem(spec: Any) -> str | None:
    """What is wrong with a selection as written, or None."""
    try:
        parse(spec)
    except PagesError as e:
        return str(e)
    return None


def select(spec: Any, total: int, name: str = "the file") -> dict:
    """The pages of a file of `total` pages that a selection names:
    {"pages": [the page numbers, in the file's order, once each], "notes": [what was trimmed, in words]}.

    PagesError for a single page the file does not have, for a range written with both ends that lies wholly
    past the end of the file, and for a selection that leaves no page. A range that starts inside the file is
    trimmed, and an open range ("45-") that starts past the end selects nothing, each with a note."""
    parts = parse(spec)
    total = int(total)
    if not parts:
        return {"pages": list(range(1, total + 1)), "notes": []}
    has = f"{name} has {total} page{'' if total == 1 else 's'}"
    keep: set[int] = set()
    notes: list[str] = []
    for first, last in parts:
        if last is None:
            if first > total:
                notes.append(f"Pages {first}- selected nothing: {has}.")
            keep.update(range(first, total + 1))
        elif first == last:
            if first > total:
                raise PagesError(f"Page {first} was asked for, and {has}.")
            keep.add(first)
        elif first > total:
            raise PagesError(f"Pages {first}-{last} were asked for, and {has}.")
        else:
            if last > total:
                now = f"{first}-{total}" if total > first else f"page {first}"
                notes.append(f"Pages {first}-{last} were trimmed to {now}: {has}.")
            keep.update(range(first, min(last, total) + 1))
    if not keep:
        raise PagesError(f"The pages asked for ({clean(spec)}) select no page: {has}.")
    return {"pages": sorted(keep), "notes": notes}


def count(spec: Any, total: int) -> int:
    """How many pages a selection takes from a file of `total` pages, for an estimate. It never refuses: a
    selection that cannot be read, or that names no page of the file, counts as every page."""
    try:
        parts = parse(spec)
    except PagesError:
        return int(total)
    if not parts:
        return int(total)
    keep: set[int] = set()
    for first, last in parts:
        keep.update(range(first, min(int(total) if last is None else last, int(total)) + 1))
    return len(keep) or int(total)


def file_problem(spec: Any, total: int, name: str = "the file") -> str | None:
    """Why a run with this selection would be refused for a file of `total` pages, or None when it would go
    ahead. For an estimate, which counts pages without refusing: it can still say that the run will."""
    try:
        select(spec, total, name)
    except PagesError as e:
        return str(e)
    return None


def consecutive(pages: list[int]) -> bool:
    """True when the pages, in the order given, are neighbours: no page of the file lies between two of them."""
    return all(b - a == 1 for a, b in zip(pages, pages[1:]))
