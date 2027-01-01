"""Shared test setup: no test reads the REAL Claude-daemon roster through open_pty.

`term_vt._background_target` asks the provider whether a live daemon REPL hosts a session -- a read
of ~/.claude/daemon/roster.json. Every existing open_pty test uses made-up ids, so the answer is
always "not a background session"; stub it that way once, here. Tests of the feature itself patch
it back per test (`mock.patch.object(term_vt, "_background_target", ...)`), and the roster-reading
original stays reachable as `term_vt._real_background_target`.
"""
import os as _os

# Git hooks export repository and index overrides. Clear them before any test imports
# or subprocesses so Git commands in a temporary fixture cannot act on the caller's repo.
for _key in tuple(_os.environ):
    if _key.startswith("GIT_"):
        del _os.environ[_key]

from bob import term_vt as _term_vt

from bob import term_launch as _term_launch

_term_vt._real_background_target = _term_vt._background_target
_term_vt._background_target = lambda sid: ""
_term_launch._real_background_target = _term_launch._background_target
_term_launch._background_target = lambda sid: ""

# Hermetic login shells. Many tests spawn the real `$SHELL -l`; with the user's own dotfiles every
# `make check` ran their ~/.zshrc -- `pyenv rehash` writing into ~/.pyenv -- and a test-teardown kill
# mid-rehash once leaked pyenv's lock, making every terminal on the machine wait 2 minutes. An empty
# ZDOTDIR gives zsh (the macOS default) no user rc files; the system ones still run.
# ponytail: zsh only -- a bash login shell reads ~/.bash_profile via HOME, which tests can't swap
# globally (config paths derive from it). Add a temp HOME for spawned shells if bash users appear.
import atexit as _atexit
import shutil as _shutil
import tempfile as _tempfile

# The suite must not inherit the caller's auth: a shell that exports BOB_AUTH (or the
# legacy TRACKER_AUTH) turns every route 401 and the gate fails ~33 tests.
_os.environ.pop("BOB_AUTH", None)
_os.environ.pop("TRACKER_AUTH", None)

_ZDOTDIR = _tempfile.mkdtemp(prefix="bob-test-zdotdir-")
_os.environ["ZDOTDIR"] = _ZDOTDIR
# In-process cli.main() calls must not wrap the test runner's stdout/stderr with timestamps.
_os.environ["BOB_LOG_STAMP"] = "0"
_atexit.register(_shutil.rmtree, _ZDOTDIR, True)

# The suite never writes the real "Resume all prior terminals" record (bob/last_terms.json): the write
# gate term_vt._REMEMBER_ON stays off because start_remember is stubbed; the path redirect is a second layer.
from bob import config as _config
_config.LAST_TERMS_FILE = _os.path.join(_tempfile.mkdtemp(prefix="ait-lastterms-"), "last_terms.json")
_config.PROMPTS_FILE = _os.path.join(_tempfile.mkdtemp(prefix="ait-prompts-"), "prompts.json")
_atexit.register(_shutil.rmtree, _os.path.dirname(_config.PROMPTS_FILE), True)
_config.NOTE_QUEUE_FILE = _os.path.join(_tempfile.mkdtemp(prefix="ait-note-queue-"), "note_queue.json")
_atexit.register(_shutil.rmtree, _os.path.dirname(_config.NOTE_QUEUE_FILE), True)
_atexit.register(_shutil.rmtree, _os.path.dirname(_config.LAST_TERMS_FILE), True)
# Same for the Config login outcome (bob/last_login.json, written via store.record_login).
_config.LAST_LOGIN_FILE = _os.path.join(_tempfile.mkdtemp(prefix="ait-lastlogin-"), "last_login.json")
_atexit.register(_shutil.rmtree, _os.path.dirname(_config.LAST_LOGIN_FILE), True)
_term_vt._real_start_remember = _term_vt.start_remember
_term_vt.start_remember = lambda: False
# server.run() adopts the children an earlier image of the same pid left behind; in a test that is the
# runner itself, whose own Popen/pty children must never be waited on by the reaper.
_term_vt._real_adopt_inherited = _term_vt.adopt_inherited
_term_vt.adopt_inherited = lambda t0: 0
from bob import term_notes as _term_notes
_term_notes._real_start = _term_notes.start
_term_notes.start = lambda: False
from bob import events as _events
_events._real_start = _events.start
_events.start = lambda: False
# Never start the local-command worker as a side effect of a test server.
from bob import notify as _notify
_notify._real_start = _notify.start
_notify.start = lambda: False
# No integration server may index the user's real transcripts.
from bob import tindex as _tindex
_tindex._real_start = _tindex.start
_tindex.start = lambda: False
from bob import usage_acc as _usage_acc
_usage_acc._real_start = _usage_acc.start
_usage_acc.start = lambda: False
# Tests never read the REAL bob/config.json (a saved OpenRouter key there changes behaviour).
_config.CONFIG_FILE = _os.path.join(_tempfile.mkdtemp(prefix="ait-config-"), "config.json")
_atexit.register(_shutil.rmtree, _os.path.dirname(_config.CONFIG_FILE), True)
# Same for bob/mix.json: a migration test that moves a config.json triggers
# models._upgrade_created(), which re-bakes every wrapper in mix.json's `created` records.
# Left on the real path it rewrites the developer's wrappers with a @KEYCMD@ naming a temp
# config that is deleted at teardown. models reads config.MIX_FILE at call time.
_config.MIX_FILE = _os.path.join(_tempfile.mkdtemp(prefix="ait-mix-"), "mix.json")
_atexit.register(_shutil.rmtree, _os.path.dirname(_config.MIX_FILE), True)
