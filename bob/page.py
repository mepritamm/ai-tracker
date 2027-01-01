"""Assemble the single self-contained HTML page from web/ assets (inlined at serve time)."""
import json
import os

from . import config, deeplink

LIVE_MARK = "300/*__LIVE_WINDOW__*/"
DEEPLINK_CODES_MARK = "{}/*__DEEPLINK_CODES__*/"
DEEPLINK_KINDS_MARK = "[]/*__DEEPLINK_KINDS__*/"
SHELL_ROOTS_MARK = "[]/*__SHELL_ROOTS__*/"
TERM_TAB_MARK = "false/*__TERM_TAB_HOSTS__*/"
TERM_THEME_MARK = '<html data-term-theme="black">'
UI_VIEW_MARK = "var v='cr'/*__UI_VIEW__*/"
_WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")

# Shared foundation, loaded before app.css/app.js in both build_page() and
# scripts/bundle.py (the parity test asserts the tuples match).
SHARED_CSS = ("tokens.css", "ui.css", "shared.css", "session_search.css")
SHARED_JS = ("ui.js", "shared.js", "session_search.js")


def build_page():
    def read(name):
        with open(os.path.join(_WEB, name), encoding="utf-8") as fh:
            return fh.read()
    def read_ext(suffix):
        # ponytail: sorted glob so the baked page is byte-stable across restarts
        names = sorted(n for n in os.listdir(_WEB) if n.startswith("ext_") and n.endswith(suffix))
        return "\n".join(read(n) for n in names)
    html = read("index.html").replace(TERM_THEME_MARK, '<html data-term-theme="%s">' % config.TERM_THEME)
    html = html.replace(UI_VIEW_MARK, "var v=%s/*__UI_VIEW__*/" % json.dumps(config.UI_VIEW))
    # The explicit "\n" joins are deliberate: a file ending in a // comment
    # without a trailing newline must not swallow the next file's first line.
    js = ("\n".join(read(n) for n in SHARED_JS) + "\n" + read("app.js") + read_ext(".js")).replace(LIVE_MARK, str(int(config.LIVE_WINDOW)))
    for marker, value in (("5000/*__LIST_POLL_MS__*/", config.LIST_POLL_MS),
                          ("15000/*__LIST_GAP_MS__*/", config.LIST_GAP_MS),
                          ("15000/*__LIST_STREAM_POLL_MS__*/", config.LIST_STREAM_POLL_MS),
                          ("60000/*__HIDDEN_RECOVERY_MS__*/", config.HIDDEN_RECOVERY_MS),
                          ("2/*__LIST_FAILURE_COUNT__*/", config.LIST_FAILURE_COUNT),
                          ("20000/*__LIST_SLOW_START_MS__*/", config.LIST_SLOW_START_MS)):
        js = js.replace(marker, str(int(value)))
    # Login cookie is host-only (no Domain= attribute, see server.py) so *.localhost subdomains
    # would all hit the login page while auth is on -- force the flag off whenever AUTH is set.
    js = js.replace(TERM_TAB_MARK, "true" if (config.TERM_TAB_HOSTS and not config.AUTH) else "false")
    # Deep-link policy is server-owned: the error-code registry and the shell
    # view list are substituted here exactly like LIVE_WINDOW, so JS holds no copy.
    js = js.replace(DEEPLINK_CODES_MARK, json.dumps(deeplink.CODES, sort_keys=True))
    js = js.replace(DEEPLINK_KINDS_MARK, json.dumps(list(deeplink.KINDS)))
    js = js.replace(SHELL_ROOTS_MARK, json.dumps(list(deeplink.SHELL_ROOTS)))
    css = "\n".join(read(n) for n in SHARED_CSS) + "\n" + read("app.css") + read_ext(".css")
    return (html.replace("__CSS__", css)
                .replace("__JS__", js))
