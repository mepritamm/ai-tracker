import unittest

from aitracker.util import annotate_liveness, display_path


class TestDisplayPath(unittest.TestCase):
    def test_display_paths(self):
        cases = [
            ('/w/proj/reports/a/p.md', '/w/proj', ('reports/a/p.md', 'reports/a', 'md', '/w/proj/reports/a/p.md')),
            ('/w/proj/x.py', '/w/proj', ('x.py', '', 'py', '/w/proj/x.py')),
            ('/w/proj2/x.py', '/w/proj', ('/w/proj2/x.py', '/w/proj2', 'py', '/w/proj2/x.py')),
            ('/h/.claude/plans/x.md', '/w/proj', ('~/.claude/plans/x.md', '~/.claude/plans', 'md', '/h/.claude/plans/x.md')),
            ('/tmp/x.py', '/w/proj', ('/tmp/x.py', '/tmp', 'py', '/tmp/x.py')),
            ('sub/./a.py', '/w/proj', ('sub/a.py', 'sub', 'py', '/w/proj/sub/a.py')),
        ]
        for path, cwd, expected in cases:
            with self.subTest(path=path):
                d = display_path(path, cwd, '/h')
                self.assertEqual(tuple(d[k] for k in ('rel', 'dir', 'ext', 'absolute')), expected)
        for path in ('sub/a.py', 'https://github.com/o/r/pull/1'):
            d = display_path(path, None, '/h')
            self.assertEqual((d['rel'], d['dir']), (path, None))
        self.assertEqual(display_path('sub/a.py', None, '/h')['ext'], 'py')
        self.assertEqual(display_path('/foo/x.py', None, '/')['rel'], '~/foo/x.py')
        for name, ext in (('.env', ''), ('Makefile', ''), ('X.PY', 'py')):
            self.assertEqual(display_path('/w/proj/' + name, '/w/proj', '/h')['ext'], ext)
        long = '/'.join('segment%d' % n for n in range(12)) + '/file.py'
        self.assertEqual(display_path('/w/proj/' + long, '/w/proj', '/h')['rel'], long)

    def test_relative_cwd_never_guesses_server_absolute_path(self):
        self.assertIsNone(display_path('x.py', 'relative', '/h')['absolute'])


class TestAnnotateCarriesDisplay(unittest.TestCase):
    def test_merged_and_malformed(self):
        rows = annotate_liveness([{'path': '/w/proj/a.py'}, {'path': 'a.py'}, {'path': ['bad']}], '/w/proj')
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['rel'], 'a.py')
        self.assertEqual(rows[0]['absolute'], '/w/proj/a.py')
        self.assertNotIn('rel', rows[1])
