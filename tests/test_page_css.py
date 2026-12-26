"""Regression test: the assembled page's CSS is syntactically valid and complete.

When aitracker/page.py's build_page() inlines app.css plus every ext_*.css into
ONE <style> block, a CSS syntax error (particularly an unclosed comment or a
stray comment terminator like -`*`/ inside a token list) silently kills every rule
AFTER it in that block, blanking entire views. This test catches four classes of errors:

1. PREMATURE-COMMENT-TERMINATORS: a sequence like `--surface-*/` (the telltale of
   a token list accidentally closing a CSS comment).
2. UNBALANCED-COMMENTS: a `/*` without a matching `*/` or vice versa, or nesting
   that goes negative (stray `*/` outside a comment).
3. UNBALANCED-BRACES: `{` and `}` counts do not match (per-file granularity).
4. MISSING-SELECTORS: a CSS rule from a source file did not survive to the
   assembled output (indicating an earlier parse error swallowed it).
"""
import os
import re
import unittest

_AITRACKER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "aitracker")
_WEB = os.path.join(_AITRACKER, "web")


def _read_page():
    """Import and run build_page() to get the assembled HTML."""
    import sys
    sys.path.insert(0, os.path.dirname(_AITRACKER))
    from aitracker import page
    return page.build_page()


def _extract_style_content(html):
    """Extract the text inside the <style>...</style> HTML tag."""
    # Match <style>...</style>, handling DOTALL to span newlines.
    style_pattern = re.compile(r'<style>(.*?)</style>', re.DOTALL)
    match = style_pattern.search(html)

    if not match:
        raise ValueError("No <style> tag found in assembled page")

    return match.group(1)


def _strip_css_comments_and_strings(css):
    """Remove CSS comments and quoted strings, returning only structural content.

    This is a simple stripper, not a full CSS parser. It processes input
    sequentially:
      - Strips /* ... */ comments.
      - Strips quoted strings (both single and double quotes).
      - Handles escaped quotes inside strings.

    Limitations:
      - Does NOT handle @supports() or other CSS structures with `{` in values.
      - If CSS uses /* */ inside a string literal (rare), it will not handle that.

    For the purpose of this test, counting braces in the result is reliable
    because we only care about structural braces, not braces in string content.
    """
    result = []
    i = 0
    while i < len(css):
        # Check for comment start.
        if i + 1 < len(css) and css[i:i+2] == '/*':
            # Find comment end.
            end = css.find('*/', i + 2)
            if end != -1:
                i = end + 2
            else:
                # Unclosed comment; skip to end of input.
                i = len(css)
            continue

        # Check for string start (double quote).
        if css[i] == '"':
            result.append(' ')  # Replace string with space to preserve offsets approximately.
            i += 1
            while i < len(css):
                if css[i] == '\\':
                    i += 2  # Skip escaped character.
                elif css[i] == '"':
                    i += 1
                    break
                else:
                    i += 1
            continue

        # Check for string start (single quote).
        if css[i] == "'":
            result.append(' ')
            i += 1
            while i < len(css):
                if css[i] == '\\':
                    i += 2  # Skip escaped character.
                elif css[i] == "'":
                    i += 1
                    break
                else:
                    i += 1
            continue

        # Regular character.
        result.append(css[i])
        i += 1

    return ''.join(result)


def _extract_selector_from_file(filepath):
    """Extract a distinctive class selector from a CSS file for validation.

    Scans the file for the first occurrence of a rule starting with a `.` (class
    selector) and returns just the selector text (up to the `{`).
    """
    with open(filepath, encoding='utf-8') as fh:
        content = fh.read()

    # Find the first class selector rule (lines starting with .).
    # Pattern: optional whitespace, then `.`, then non-whitespace chars, then whitespace, then `{`.
    pattern = re.compile(r'^\s*(\.[^{]+?)\s*\{', re.MULTILINE)
    match = pattern.search(content)

    if match:
        return match.group(1).strip()
    return None


def _extract_media_blocks(css, query_substr):
    """Return the body text of every top-level `@media (...)` block whose
    condition contains `query_substr` (e.g. "max-width: 480px").

    Not a full CSS parser: only matches simple single-condition media
    queries (`@media (COND) {`), which is what this codebase uses for every
    breakpoint. Brace-depth is tracked manually so a block's own nested
    rules don't truncate the match early.
    """
    blocks = []
    for m in re.finditer(r'@media\s*\(([^)]*)\)\s*\{', css):
        if query_substr not in m.group(1):
            continue
        start = m.end()
        depth = 1
        i = start
        while i < len(css) and depth > 0:
            if css[i] == '{':
                depth += 1
            elif css[i] == '}':
                depth -= 1
            i += 1
        blocks.append(css[start:i - 1])
    return blocks


_PHONE_MEDIA_RE = re.compile(r"@media\s*\([^)]*max-width:\s*(?:600px|480px)[^)]*\)")


def _iter_css_rules(css, skip_phone=False):
    """Yield ``(selector, declarations)`` for every style rule in ``css``.

    Descends into at-rule blocks (@media/@container/@keyframes) so a rule
    nested in one is still seen; an at-rule's own prelude is never reported as
    a selector. With ``skip_phone`` the rules inside a
    ``@media (max-width: 600px|480px)`` block are omitted (those set mobile
    paddings, not a desktop reading measure).
    """
    i, n = 0, len(css)
    while i < n:
        j = css.find("{", i)
        if j < 0:
            break
        prelude = css[i:j].strip()
        depth, k = 1, j + 1
        while k < n and depth:
            if css[k] == "{":
                depth += 1
            elif css[k] == "}":
                depth -= 1
            k += 1
        body = css[j + 1:k - 1]
        if prelude.startswith("@"):
            if not (skip_phone and _PHONE_MEDIA_RE.search(prelude)):
                for rule in _iter_css_rules(body, skip_phone):
                    yield rule
        else:
            yield prelude, body
        i = k


class TestPageCSS(unittest.TestCase):
    """Test that the assembled page's CSS is syntactically valid and complete."""

    def test_no_premature_comment_terminators(self):
        """Detect `-*/` sequences that would close a comment prematurely.

        The telltale of this bug is the presence of `--*` followed immediately
        by `/` (e.g., `--surface-*/` inside a comment), which terminates the
        comment early and silently breaks all subsequent rules.

        This test:
          1. Builds the page and extracts the assembled CSS.
          2. Scans for the `-*/` sequence.
          3. Also scans each source *.css file individually to pinpoint the
             offender.
        """
        html = _read_page()
        assembled_css = _extract_style_content(html)

        # Check for premature terminators in the assembled CSS.
        if '-*/' in assembled_css:
            # Find the offending file by scanning sources.
            offenders = []
            for name in sorted(os.listdir(_WEB)):
                if not name.endswith('.css'):
                    continue
                path = os.path.join(_WEB, name)
                with open(path, encoding='utf-8') as fh:
                    content = fh.read()
                if '-*/' in content:
                    # Find the line number.
                    for line_num, line in enumerate(content.split('\n'), 1):
                        if '-*/' in line:
                            offenders.append(f"{name}:{line_num}: {line.strip()}")

            self.fail(
                "Found premature comment terminators (-*/) that would close CSS "
                "comments early and break all subsequent rules:\n" +
                "\n".join(f"  {o}" for o in offenders)
            )

    def test_comments_are_balanced(self):
        """Verify every `/*` has a matching `*/` and nesting never goes negative."""
        html = _read_page()
        assembled_css = _extract_style_content(html)

        # Walk through the CSS and count comment open/close.
        depth = 0
        i = 0
        while i < len(assembled_css):
            if i + 1 < len(assembled_css) and assembled_css[i:i+2] == '/*':
                depth += 1
                i += 2
            elif i + 1 < len(assembled_css) and assembled_css[i:i+2] == '*/':
                depth -= 1
                if depth < 0:
                    context_start = max(0, i - 40)
                    context = assembled_css[context_start:i+20]
                    self.fail(
                        f"Stray `*/` found (no matching `/*` before it) at offset {i}. "
                        f"Context: ...{context}..."
                    )
                i += 2
            else:
                i += 1

        self.assertEqual(
            depth, 0,
            f"Unbalanced CSS comments: {depth} more `/*` than `*/` "
            f"(unclosed comment)"
        )

    def test_braces_balanced(self):
        """Verify `{` and `}` counts match in the assembled CSS and per-file."""
        html = _read_page()
        assembled_css = _extract_style_content(html)

        # Strip comments and strings so we only count structural braces.
        clean_css = _strip_css_comments_and_strings(assembled_css)

        open_count = clean_css.count('{')
        close_count = clean_css.count('}')

        self.assertEqual(
            open_count, close_count,
            f"Unbalanced braces in assembled CSS: {open_count} `{{` vs {close_count} `}}`"
        )

        # Also check each source file individually.
        failed_files = []
        for name in sorted(os.listdir(_WEB)):
            if not name.endswith('.css'):
                continue
            path = os.path.join(_WEB, name)
            with open(path, encoding='utf-8') as fh:
                content = fh.read()

            clean = _strip_css_comments_and_strings(content)
            o_count = clean.count('{')
            c_count = clean.count('}')

            if o_count != c_count:
                failed_files.append(f"{name}: {o_count} `{{` vs {c_count} `}}`")

        self.assertEqual(
            failed_files, [],
            f"Unbalanced braces in source files:\n" +
            "\n".join(f"  {f}" for f in failed_files)
        )

    def test_expected_selectors_survive(self):
        """Assert selectors from each ext_cr_*.css file appear in assembled CSS.

        This is the regression guard: if an upstream CSS syntax error swallows a
        later file's rules, this test catches it. For each ext_cr_*.css file, we
        extract a distinctive class selector and verify it appears in the
        assembled <style> block.

        Discovery is dynamic: the test globs for ext_cr_*.css files, so it works
        as files are added without requiring a hardcoded selector list that rots.
        """
        html = _read_page()
        assembled_css = _extract_style_content(html)

        missing = []
        for name in sorted(os.listdir(_WEB)):
            if not (name.startswith('ext_cr_') and name.endswith('.css')):
                continue

            path = os.path.join(_WEB, name)
            selector = _extract_selector_from_file(path)

            if selector is None:
                # File has no class selectors; skip it.
                continue

            # Verify the selector appears in the assembled CSS.
            # (We search the raw assembled CSS, not the stripped version, so we
            # catch cases where the selector is in a comment due to parse errors.)
            if selector not in assembled_css:
                missing.append(f"{name}: selector `{selector}` not found in assembled CSS")

        self.assertEqual(
            missing, [],
            f"Selectors from ext_cr_*.css files are missing from assembled CSS. "
            f"This indicates an upstream CSS syntax error broke the file parsing. "
            f"Missing:\n" +
            "\n".join(f"  {m}" for m in missing)
        )

    def test_timeline_chip_row_has_phone_escape(self):
        """The detail view's TIMELINE chip row must not clip at phone width.

        `.crd-timeline-filters` (prompts/narration/tools/results + all/talk
        only + the pop-out button, 7 controls) is a `display:flex` group
        with no `flex-wrap` of its own. Unwrapped, it runs ~437px wide --
        wider than the ~336px of usable width a 390px phone column leaves
        after `.crd-columns` and `.crd-panel-head` padding -- so without an
        escape hatch the rightmost chips become unreachable: the exact
        top-bar defect this project already shipped once, recurring here.

        Pins the fix to the phone tier specifically (inside a
        `max-width: 480px` block, not merely present somewhere in the file)
        so a future edit that drops `flex-wrap` or moves the rule out of
        that breakpoint regresses this test instead of shipping silently.
        """
        html = _read_page()
        assembled_css = _extract_style_content(html)

        phone_blocks = _extract_media_blocks(assembled_css, "max-width: 480px")
        self.assertTrue(
            phone_blocks,
            "No `@media (max-width: 480px)` block found in assembled CSS"
        )

        escaped = False
        for block in phone_blocks:
            rule_match = re.search(r'\.cr\s+\.crd-timeline-filters\s*\{([^}]*)\}', block)
            if rule_match and re.search(r'flex-wrap\s*:\s*wrap', rule_match.group(1)):
                escaped = True
                break

        self.assertTrue(
            escaped,
            "`.cr .crd-timeline-filters` has no `flex-wrap: wrap` inside a "
            "`max-width: 480px` block -- the timeline chip row can overflow "
            "unreachably on phone."
        )

    def test_pending_tile_rule_and_tokens_survive(self):
        """The pending-work tile's rule and its three tokens reach the assembled CSS."""
        css = _extract_style_content(_read_page())
        self.assertIn(".tracker-next .cr-tile--pending", css)
        for tok in ("--state-pending", "--surface-pending", "--line-pending"):
            self.assertGreaterEqual(css.count(tok + ":"), 2, tok)

    def test_config_rows_and_confirm_card(self):
        """Config rows: sans prose, wrapping rows, shrinkable control, sized readonly; confirm card hides via [hidden]."""
        import re
        css = _extract_style_content(_read_page())

        def body(sel):
            m = re.search(sel + r"\s*\{([^}]*)\}", css)
            self.assertIsNotNone(m, sel)
            return m.group(1)

        sub = body(r"\.cr\s+\.cr-cfg-row-sub")
        self.assertIn("--font-sans", sub)
        self.assertNotIn("--font-mono", sub)
        self.assertRegex(body(r"\.cr\s+\.cr-cfg-row"), r"flex-wrap\s*:\s*wrap")
        self.assertRegex(body(r"\.cr\s+\.cr-cfg-row-label"), r"flex\s*:\s*1 1 200px")
        ctl = body(r"\.cr\s+\.cr-cfg-row-control")
        self.assertRegex(ctl, r"min-width\s*:\s*0")
        self.assertRegex(ctl, r"max-width\s*:\s*100%")
        self.assertRegex(css, r"\.cr\s+\.cr-cfg-row-control\s*>\s*\.cr-btn\s*\+\s*\.cr-btn\s*\{[^}]*margin-left")
        self.assertRegex(body(r"\.cr\s+\.cr-readonly"), r"font-size")
        self.assertRegex(css, r"\.cr\s+\.cr-update-confirm\[hidden\]\s*\{[^}]*display\s*:\s*none")
        self.assertGreater(css.index(".cr .cr-cfg-row-sub.cr-claude-login-status {"), css.index(".cr .cr-cfg-row-sub {"))

    def test_p2_columns_place_side_and_convo(self):
        """The final spec: a 2fr/3fr split (the conversation larger) below a
        full-width band. .crd-col-side is grid-column 1, .crd-col-convo
        grid-column 2; the .crd-band spans both columns (grid-column 1 / -1);
        the <=1024px CONTAINER query resets both columns to auto (one column)."""
        css = _extract_style_content(_read_page())

        def body(sel):
            m = re.search(sel + r"\s*\{([^}]*)\}", css)
            self.assertIsNotNone(m, sel)
            return m.group(1)

        cols = body(r"\.cr\s+\.crd-columns")
        # 2fr / 3fr, the conversation larger; the side column keeps a 320px floor.
        self.assertRegex(
            cols,
            r"grid-template-columns\s*:\s*minmax\(320px\s*,\s*2fr\)\s+minmax\(0(?:px)?\s*,\s*3fr\)",
            "the columns must be a minmax(320px,2fr) / minmax(0,3fr) split")
        # The detail is a CONTAINER so the collapse responds to the space it has.
        crd = body(r"\.cr\s+\.crd")
        self.assertRegex(crd, r"container-type\s*:\s*inline-size",
                         "the detail must be a size container for the column query")
        self.assertRegex(crd, r"container-name\s*:\s*crd")
        self.assertRegex(body(r"\.cr\s+\.crd-col-side"), r"grid-column\s*:\s*1")
        self.assertRegex(body(r"\.cr\s+\.crd-col-convo"), r"grid-column\s*:\s*2")
        # The full-width band spans both columns.
        self.assertRegex(body(r"\.cr\s+\.crd-band"), r"grid-column\s*:\s*1\s*/\s*-1")
        # The <=1024px CONTAINER rule resets both to auto.
        m = re.search(r"@container\s+crd\s*\(max-width:\s*1024px\)\s*\{([^@]*)\}", css)
        self.assertIsNotNone(m, "1024px container rule missing")
        narrow = m.group(1)
        self.assertRegex(narrow, r"\.cr\s+\.crd-col-convo\s*\{[^}]*grid-column\s*:\s*auto")
        self.assertRegex(narrow, r"\.cr\s+\.crd-col-side\s*\{[^}]*grid-column\s*:\s*auto")
        # B1: resetting grid-column alone is not enough -- both columns are
        # locked to grid-row 2 by the wide rule, and two row-2 items with an
        # auto column in a one-column grid are placed SIDE BY SIDE (an implicit
        # 33px second column) instead of stacked. grid-row must go auto too.
        self.assertRegex(narrow, r"\.cr\s+\.crd-col-convo\s*\{[^}]*grid-row\s*:\s*auto")
        self.assertRegex(narrow, r"\.cr\s+\.crd-col-side\s*\{[^}]*grid-row\s*:\s*auto")
        # B1 follow-up: the columns keep min-height:0 for the wide scroll panes,
        # so under an auto row inside this definite-height flex item each row
        # shrank to ~100px and the conversation overflowed over State/Evidence.
        # Content-sized implicit rows keep the one-column stack sequential.
        self.assertRegex(narrow, r"grid-auto-rows\s*:\s*max-content")

    def test_p2_columns_are_two_scroll_panes_not_a_clipped_sticky_side(self):
        """The left column's top must never be clipped, and a tall band must not
        starve the columns.

        The grid is two rows: an auto-sized full-width band, then a row with a
        usable FLOOR -- minmax(min(320px, 55vh), 1fr) -- that the two columns live
        in. A tall band therefore scrolls the grid instead of squeezing both
        columns to 0px; `overflow: hidden` used to make the clipped part
        unreachable. Each column is still its own scroll pane starting at its own
        top, so scrolling the conversation never drags the state/evidence column
        up and clips its first card. This test pins the CSS shape that caused the
        clipping so it cannot come back.
        """
        css = _extract_style_content(_read_page())

        def body(sel):
            m = re.search(sel + r"\s*\{([^}]*)\}", css)
            self.assertIsNotNone(m, sel)
            return m.group(1)

        cols = body(r"\.cr\s+\.crd-columns")
        # The band row is auto; the columns row keeps a usable floor.
        self.assertRegex(cols, r"grid-template-rows\s*:\s*auto\s+minmax\((?:min\()?\d+px")
        # A tall band scrolls the grid; it is not clipped and unreachable.
        self.assertRegex(cols, r"overflow-y\s*:\s*auto")
        # The side column is NOT sticky any more (sticky was inert and clipped).
        self.assertIsNone(
            re.search(r"\.cr\s+\.crd-col-side\s*\{[^}]*position\s*:\s*sticky", css),
            "the side column must not be position: sticky (it clips its own top)")
        # Both columns are their own scroll pane within the definite row.
        panes = body(r"\.cr\s+\.crd-col-convo\s*,\s*\.cr\s+\.crd-col-side")
        self.assertRegex(panes, r"overflow-y\s*:\s*auto")
        self.assertRegex(panes, r"min-height\s*:\s*0")

    def test_band_overview_clamp_and_heartbeat_fit_the_half_column(self):
        """Layout follow-up 2: the overview is a ONE-line lead-in INLINE on the
        header's title row (not a standalone band row), the gaps between the band
        and the columns are tight so the conversation starts high, and the
        heartbeat -- which leads the LEFT column -- wraps its summary instead of
        overflowing a half-width pane."""
        css = _extract_style_content(_read_page())

        def body(sel):
            m = re.search(sel + r"\s*\{([^}]*)\}", css)
            self.assertIsNotNone(m, sel)
            return m.group(1)

        # Overview: clamped to ONE line at wide widths (it shares the title row).
        goal = body(r"\.cr\s+\.crd-goalline")
        self.assertRegex(goal, r"-webkit-line-clamp\s*:\s*1\b",
                         "the inline overview must clamp to 1 line at wide widths")
        # It fills the remaining width of the title row and is secondary text.
        self.assertRegex(goal, r"color\s*:\s*var\(--text-muted\)")
        self.assertRegex(goal, r"flex\s*:\s*1\s+1\s+auto")
        # The title row wraps so the overview can drop under the title when expanded.
        self.assertRegex(body(r"\.cr\s+\.crd-id-row2"), r"flex-wrap\s*:\s*wrap")
        # Narrow (<=1024px): the overview drops to its own line, clamped to 2 lines.
        narrow_goal = None
        for blk in re.findall(r"@container\s+crd\s*\(max-width:\s*1024px\)\s*\{(.*?)\n\}", css, re.S):
            m = re.search(r"\.cr\s+\.crd-goalline\s*\{([^}]*)\}", blk)
            if m:
                narrow_goal = m.group(1)
                break
        self.assertIsNotNone(narrow_goal, "the narrow block must restyle the overview")
        self.assertRegex(narrow_goal, r"-webkit-line-clamp\s*:\s*2\b",
                         "the overview must clamp to 2 lines at <=1024px")
        self.assertRegex(narrow_goal, r"flex-basis\s*:\s*100%",
                         "the overview must drop onto its own line at <=1024px")
        # Tight vertical rhythm: band gap and the band-to-columns gap. `px` reads
        # BOTH values of the `gap` shorthand -- row first, then column.
        def gaps(v):
            m = re.search(r"gap\s*:\s*(\d+)px(?:\s+(\d+)px)?", v)
            self.assertIsNotNone(m)
            row = int(m.group(1))
            col = int(m.group(2)) if m.group(2) else row
            return row, col
        brow, bcol = gaps(body(r"\.cr\s+\.crd-band"))
        self.assertLessEqual(brow, 10, "the band's own gaps must be tight")
        self.assertLessEqual(bcol, 10, "the band's own gaps must be tight")
        crow, ccol = gaps(body(r"\.cr\s+\.crd-columns"))
        self.assertLessEqual(crow, 12, "the band-to-columns row gap must be tight")
        self.assertEqual(ccol, 18,
                         "only the VERTICAL gaps tightened: the State/Conversation "
                         "column gutter must stay 18px")
        # The heartbeat head wraps and its summary clips with an ellipsis, so
        # the one-line out/in/cached/calls/age summary fits the half column.
        self.assertRegex(body(r"\.cr\s+\.crd-hb\s+\.crd-panel-head"), r"flex-wrap\s*:\s*wrap")
        summary = body(r"\.cr\s+\.crd-hb\s+\.crd-panel-count")
        self.assertRegex(summary, r"text-overflow\s*:\s*ellipsis")
        self.assertRegex(summary, r"min-width\s*:\s*0")

    def test_heartbeat_summary_drops_low_value_pieces_by_PANEL_width(self):
        """M1: in the half column the summary drops `cached` and the span so
        "out · in · calls · incl. N agents" survives. That has to key on the
        PANEL's width (a size container), not the viewport: at 1025-1190px, and
        at 1280px with the session rail expanded, the viewport is wide but the
        panel is not."""
        css = _extract_style_content(_read_page())
        self.assertRegex(
            css, r"\.cr\s+\.crd-hb\s*\{[^}]*container-type\s*:\s*inline-size",
            "the heartbeat must be a size container")
        m = re.search(r"@container\s*\(max-width:\s*(\d+)px\)\s*\{([^}]*)\}", css)
        self.assertIsNotNone(m, "the heartbeat needs a @container width rule")
        blk = m.group(2)
        self.assertIn("crd-hb-sum-cache", blk, "the cache piece must drop at half width")
        self.assertIn("crd-hb-sum-span", blk, "the span piece must drop at half width")
        self.assertRegex(blk, r"display\s*:\s*none", "both pieces must be hidden")

    def test_expanded_heartbeat_is_not_a_nested_scroller_in_the_left_column(self):
        """m1: the 300px inner scroller belonged to the old full-width band row.
        In the left column it is a second scrollbar inside `.crd-col-side`, and
        the Models list falls below an inner fold."""
        css = _extract_style_content(_read_page())
        m = re.search(
            r"\.cr\s+\.crd-col-side\s+\.crd-hb\s+\.crd-panel-body\s*\{([^}]*)\}", css)
        self.assertIsNotNone(m, "the left column must let the heartbeat body flow")
        self.assertRegex(m.group(1), r"max-height\s*:\s*none")
        self.assertRegex(m.group(1), r"overflow-y\s*:\s*visible")

    def test_convo_timeline_is_the_only_scroll_pane_in_the_wide_layout(self):
        """m2: in the wide layout the conversation column does not scroll; its
        timeline's own scroller fills the column (max-height: none), so
        stick-to-latest keeps the newest entry in view instead of the inner 62vh
        scroller pushing it past the column's bottom edge. The 62vh cap returns
        at 1024px and below, where the column flows again."""
        css = _extract_style_content(_read_page())
        self.assertRegex(
            css,
            r"\.cr\s+\.crd-col-convo\s+\.crd-timeline-scroll\s*\{[^}]*max-height\s*:\s*none",
            "the wide timeline scroller must not cap its height")
        m = re.search(r"@container\s+crd\s*\(max-width:\s*1024px\)\s*\{([^@]*)\}", css)
        self.assertIsNotNone(m, "1024px container rule missing")
        self.assertRegex(
            m.group(1),
            r"\.cr\s+\.crd-col-convo\s+\.crd-timeline-scroll\s*\{[^}]*max-height\s*:\s*62vh",
            "the 62vh cap must be restored at <=1024px of container")

    def test_loading_and_error_hide_every_per_session_region(self):
        """M2: switching session (or a fetch error) must hide the previous
        session's overview, chips, heartbeat and State/Evidence panels too.

        Those regions are no longer `.crd-col-body`/`.crd-header` (the overview
        and chips moved into `.crd-band`, the rail bodies are `.crd-rail-group`),
        so the loading/error rules must name each one. The backline is not
        hidden -- it is the user's way back.
        """
        css = _extract_style_content(_read_page())
        for kind in ("loading", "error"):
            m = re.search(
                r"\.cr\s+\.crd\.crd-is-%s\s+:is\(([^)]*)\)" % kind, css)
            self.assertIsNotNone(m, "no .crd-is-%s region-hide rule" % kind)
            names = m.group(1)
            # `.crd-col-side` joins the list because the heartbeat panel now
            # lives in the left column: its title would otherwise survive a
            # session switch while everything under it went blank.
            for sel in (".crd-band", ".crd-rail-group", ".crd-col-body", ".crd-header", ".crd-col-side"):
                self.assertIn(sel, names,
                              ".crd-is-%s must hide %s" % (kind, sel))
            self.assertNotIn(".crd-backline", names,
                             "the backline is the way back; never hide it")


    def test_right_column_cards_fill_the_column_and_compact_by_container(self):
        """F3: the conversation column's cards run edge to edge -- the Now card,
        the CONVERSATION label row and the TIMELINE panel all fill the full
        column width. Nothing in the right column carries a fixed `ch` measure
        any more (the 80ch on the timeline panel and 88ch on narration were what
        left a ~170px strip empty at 1850px), the Now card has no horizontal
        margin inset, and the collapse to one column is a CONTAINER query so it
        tracks the space the detail actually has."""
        css = _extract_style_content(_read_page())

        def body(sel):
            m = re.search(sel + r"\s*\{([^}]*)\}", css)
            self.assertIsNotNone(m, sel)
            return m.group(1)

        # No `ch` measure on the conversation's cards or their text: that cap
        # is what left the 170px strip empty.
        self.assertIsNone(
            re.search(r"\.cr\s+\.crd-col-convo\s+\.crd-timeline-panel\s*\{[^}]*max-width", css),
            "the timeline panel must not carry a fixed max-width cap again")
        self.assertNotRegex(body(r"\.cr\s+\.crd-narration-text"), r"max-width\s*:",
                            "narration must flow to the card width, not a ch measure")
        # The Now card is flush with the column (label row) edges. Anchored so a
        # 24px fourth value (the old inset) can never pass as a prefix match.
        self.assertRegex(body(r"\.cr\s+\.crd-now"), r"margin\s*:\s*16px\s+0(?:\s+0)?\s*;",
                         "the Now card must not be inset from the column edge")
        # Widened after the follow-up 3 review (M1): the literal checks above only
        # see ONE spelling of the selector, so the same defect could come back
        # through a neighbouring one (`.cr .crd-timeline-panel { max-width: 80ch }`,
        # `.crd-entry .crd-narration-text { max-width: 88ch }`). Scan EVERY rule
        # whose selector list reaches these elements and refuse any `ch` measure.
        # Phone blocks are excluded: they set mobile paddings, not a reading cap.
        scannable = _strip_css_comments_and_strings(css)
        for selector, decls in _iter_css_rules(scannable, skip_phone=True):
            if not re.search(r"crd-(?:timeline-panel|now|narration-text)|crd-col-convo",
                             selector):
                continue
            self.assertIsNone(
                re.search(r"max-width\s*:\s*[^;]*ch\b", decls),
                "a `ch` max-width came back through %r" % selector)
        # The conversation timeline fills its column.
        self.assertRegex(body(r"\.cr\s+\.crd-col-convo\s*>\s*\.crd-col-body"),
                         r"flex\s*:\s*1\s+1\s+auto")
        # The collapse is a container query, not only a viewport media query.
        self.assertRegex(css, r"@container\s+crd\s*\(max-width:\s*1024px\)\s*\{",
                         "the one-column fallback must be a container query")
        self.assertIsNone(
            re.search(r"@media\s*\(max-width:\s*1024px\)\s*\{", css),
            "the 1024px fallback must be a container query, not a viewport one")


if __name__ == "__main__":
    unittest.main()
