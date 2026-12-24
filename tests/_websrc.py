"""Shared source readers for the UI-normalisation tests (S1).

Tests must read the web sources, not a copy of them: the module manifest, the
ratchet counters and the cross-module counters all derive their baselines from
these files, and S4 repoints symbol-location assertions here when a widget moves
from app.js to shared.js.
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# AITRACKER_WEB_DIR lets the source tests run against a baseline/copy of the
# web tree (A/B proof that a new assertion is red on the pre-fix files). The
# default is unchanged: the worktree's own aitracker/web.
WEB = os.environ.get("AITRACKER_WEB_DIR") or os.path.join(ROOT, "aitracker", "web")


def read(name):
    """Return aitracker/web/<name> as text."""
    with open(os.path.join(WEB, name), encoding="utf-8") as fh:
        return fh.read()


def page_html():
    """The assembled page, exactly as the server serves it."""
    from aitracker import page
    return page.build_page()


def page_css():
    """The single inlined <style> block of the assembled page."""
    blocks = re.findall(r"<style[^>]*>(.*?)</style>", page_html(), re.S)
    if not blocks:
        raise AssertionError("no <style> block in the assembled page")
    return blocks[-1]


def page_js():
    """The single inlined application <script> (the last one: the head script is first-paint)."""
    blocks = re.findall(r"<script[^>]*>(.*?)</script>", page_html(), re.S)
    if not blocks:
        raise AssertionError("no <script> block in the assembled page")
    return blocks[-1]


def _skip_string(src, i):
    quote = src[i]
    i += 1
    while i < len(src):
        if src[i] == "\\":
            i += 2
            continue
        if src[i] == quote:
            return i + 1
        i += 1
    return i


_REGEX_KEYWORDS = {"return", "case", "throw", "else", "do", "typeof", "instanceof",
                  "in", "of", "delete", "void", "new", "yield", "await"}


def _regex_allowed(src, i):
    """Heuristic: is the `/` at i the start of a regex literal (not division)?"""
    j = i - 1
    while j >= 0 and src[j] in " \t\r\n":
        j -= 1
    if j < 0:
        return True
    if src[j] in "=(:,![&|?{};":
        return True
    word = re.search(r"([A-Za-z_$][\w$]*)$", src[:j + 1])
    return bool(word and word.group(1) in _REGEX_KEYWORDS)


def _skip_regex(src, i):
    i += 1
    in_class = False
    while i < len(src):
        c = src[i]
        if c == "\\":
            i += 2
            continue
        if c == "[":
            in_class = True
        elif c == "]":
            in_class = False
        elif c == "/" and not in_class:
            i += 1
            while i < len(src) and src[i].isalpha():
                i += 1
            return i
        elif c == "\n":
            return i
        i += 1
    return i


def _skip_comment(src, i):
    if src.startswith("//", i):
        j = src.find("\n", i)
        return len(src) if j < 0 else j
    if src.startswith("/*", i):
        j = src.find("*/", i + 2)
        return len(src) if j < 0 else j + 2
    return i


def _balanced(src, i, opening="{", closing="}"):
    """Index just past the balanced group that starts at src[i] == opening."""
    depth = 0
    while i < len(src):
        c = src[i]
        if c in "'\"`":
            i = _skip_string(src, i)
            continue
        if c == "/" and i + 1 < len(src) and src[i + 1] in "/*":
            i = _skip_comment(src, i)
            continue
        if c == "/" and _regex_allowed(src, i):
            i = _skip_regex(src, i)
            continue
        if c == opening:
            depth += 1
        elif c == closing:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return i


def _statement_end(src, i):
    """End of a const/let/var statement starting at i (semicolon at depth 0)."""
    depth = 0
    while i < len(src):
        c = src[i]
        if c in "'\"`":
            i = _skip_string(src, i)
            continue
        if c == "/" and i + 1 < len(src) and src[i + 1] in "/*":
            i = _skip_comment(src, i)
            continue
        if c == "/" and _regex_allowed(src, i):
            i = _skip_regex(src, i)
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == ";" and depth == 0:
            return i + 1
        elif c == "\n" and depth == 0:
            # ASI: a declaration that ends at the line break.
            j = i + 1
            while j < len(src) and src[j] in " \t":
                j += 1
            if j >= len(src) or src[j] not in ".),])":
                return i
        i += 1
    return i


def _definition_at(src, start, match_end, kind):
    """Extract the definition that starts at `start` (the name/function keyword)."""
    if kind == "const":
        return src[start:_statement_end(src, match_end)]
    brace = src.find("{", match_end)
    if brace >= 0:
        return src[start:_balanced(src, brace)]
    return src[start:_statement_end(src, match_end)]


def find_def(symbol):
    """Locate a top-level JS definition by name.

    Scans every web/*.js for `function <symbol>(`, `<symbol> = function`, or
    `(const|let|var) <symbol> =` and returns (filename, definition_source).
    Raises AssertionError when the symbol is not defined anywhere, so a moved
    symbol fails its test with a clear message rather than a silent empty slice.
    """
    name = re.escape(symbol)
    patterns = [
        # `async function` keeps its prefix, so a caller that evals the
        # extracted source still has valid syntax (await inside a non-async
        # function is a SyntaxError).
        re.compile(r"\b(?:async\s+)?function\s+" + name + r"\s*\("),
        re.compile(r"\b" + name + r"\s*=\s*function\b"),
        re.compile(r"\b(?:const|let|var)\s+" + name + r"\s*="),
    ]
    for filename in sorted(n for n in os.listdir(WEB) if n.endswith(".js")):
        src = read(filename)
        best = None
        for kind, pattern in zip(("function", "assign", "const"), patterns):
            m = pattern.search(src)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), m.end(), kind)
        if best:
            return filename, _definition_at(src, best[0], best[1], best[2])
    raise AssertionError("no definition of %r in aitracker/web/*.js" % symbol)