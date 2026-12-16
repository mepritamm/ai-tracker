"""Guard the distributed sources and this branch against a project-name leak."""

import os
from pathlib import Path
import re
import subprocess
import unittest


_ROOT = Path(__file__).resolve().parent.parent
_PAT = re.compile("li" + "nk" + r"[\s._-]*" + "pa" + "ge", re.I)


def _git(*args):
    return subprocess.check_output(
        ["git", *args], cwd=_ROOT, stderr=subprocess.DEVNULL, timeout=10
    )


def _tracked():
    try:
        return [os.fsdecode(p) for p in _git("ls-files", "-z").split(b"\0") if p]
    except (OSError, subprocess.SubprocessError):
        paths = []
        for root, dirs, files in os.walk(_ROOT):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "dist")]
            if Path(root) == _ROOT / ".claude":
                dirs[:] = [d for d in dirs if d != "worktrees"]
            paths.extend(str((Path(root) / name).relative_to(_ROOT)) for name in files)
        return paths


class TestNameScrub(unittest.TestCase):
    def test_pattern_matches_every_spelling(self):
        for value in ("Link" + " " + "Page", "link" + "-" + "page",
                      "LINK" + "PAGE", "link" + "_" + "page"):
            with self.subTest(value=value):
                self.assertIsNotNone(_PAT.search(value))

    def test_no_banned_name_in_tracked_files(self):
        hits = []
        for name in _tracked():
            if name == "reports" or name.startswith("reports/"):
                continue
            if _PAT.search(name):
                hits.append(name + ":path")
            path = _ROOT / name
            if not path.is_file():
                continue
            with path.open(encoding="utf-8", errors="replace") as source:
                hits.extend("%s:%d" % (name, number)
                            for number, line in enumerate(source, 1)
                            if _PAT.search(line))
        self.assertEqual(hits, [])

    def test_no_banned_name_in_branch_or_commits(self):
        try:
            branch = os.fsdecode(_git("rev-parse", "--abbrev-ref", "HEAD")).strip()
        except (OSError, subprocess.SubprocessError):
            self.skipTest("git branch unavailable")
        self.assertIsNone(_PAT.search(branch))
        try:
            commits = os.fsdecode(_git("log", "--format=%B", "personal/main..HEAD"))
        except (OSError, subprocess.SubprocessError):
            self.skipTest("base ref unavailable")
        self.assertIsNone(_PAT.search(commits))

    def test_this_file_is_clean(self):
        self.assertIsNone(_PAT.search(Path(__file__).read_text(encoding="utf-8")))
