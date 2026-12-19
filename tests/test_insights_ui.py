import json
import os
import shutil
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(__file__))
SCRIPT = os.path.join(ROOT, 'aitracker', 'web', 'ext_insights.js')

@unittest.skipUnless(shutil.which('node'), 'node required')
class InsightsUiTests(unittest.TestCase):
    def draw(self, data):
        preamble = r'''
class N {
 constructor(tag) { this.tag=tag; this.children=[]; this.textContent=''; this.classList={add() {}}; this.style={}; }
 appendChild(c) { this.children.push(c); return c; }
 replaceChildren() { this.children=[]; }
 setAttribute() {} addEventListener() {} querySelectorAll() { return []; }
}
const window = globalThis.window = {};
const document = globalThis.document = {createElement: tag => new N(tag), createElementNS: (_,tag) => new N(tag), createTextNode: text => {let n=new N('text');n.textContent=text;return n;}};
'''
        with open(SCRIPT, encoding='utf8') as f:
            source = f.read()
        driver = preamble + source + r'''
const root = new N('root'); window.CR.insights.mount(root, {});
window.CR.insights.draw(DATA);
function all(n) { return n.textContent + ' ' + n.children.map(all).join(' '); }
function count(n, tag) { return (n.tag === tag ? 1 : 0) + n.children.reduce((a,c) => a + count(c, tag),0); }
console.log(JSON.stringify({text:all(root), svg:count(root,'svg')}));
'''.replace('DATA', json.dumps(data))
        p = subprocess.run(['node', '-e', driver], text=True, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_no_lock_view_shows_message_without_charts_or_series(self):
        result = self.draw({'ready': False, 'note': 'Different unavailable message', 'day': '2025-01-01',
                            'spend': {'buckets': [{'label': 'unexpected', 'series': []}], 'total': 1},
                            'tools': {'items': []}, 'commands': [], 'timeline': []})
        self.assertIn('Different unavailable message', result['text'])
        self.assertNotIn('unexpected', result['text'])
        self.assertEqual(result['svg'], 0)

    def test_ready_rebuild_note_renders_panels(self):
        result = self.draw({'ready': True, 'note': 'Usage history unavailable on this platform: old data rebuilt',
                            'day_start': 0, 'day_end': 86400, 'spend': {'total': 0, 'buckets': []},
                            'tools': {'items': []}, 'commands': [], 'timeline': []})
        self.assertIn('Spend over time', result['text'])

    def test_all_four_panels_render_populated_data(self):
        result = self.draw({'note': '', 'day': '2025-01-01', 'day_start': 0, 'day_end': 86400,
                            'spend': {'total': 1, 'bucket_size': 'hour', 'legend': [{'model': 'm', 'who': ''}],
                                      'buckets': [{'label': 'date', 'total': 1, 'series': [{'model': 'm', 'who': '', 'usd': 1}]}]},
                            'tools': {'items': [{'server': 's', 'name': 'read', 'count': 2}], 'dead_weight': ['unused']},
                            'commands': [{'head': 'git', 'count': 1, 'failures': 1, 'p50_ms': 2, 'p95_ms': 2}],
                            'timeline': [{'sid': 'c', 'spans': [{'t0': 0, 't1': 10, 'who': ''}]}]})
        for text in ('Spend over time', 'Tool distribution', 'Command failures and timing', 'Agent day timeline', 'unused'):
            self.assertIn(text, result['text'])
        self.assertEqual(result['svg'], 4)

    def test_caveat_and_oversized_label_render_from_server(self):
        result = self.draw({'note': '', 'oversized': 3, 'day': '2025-01-01', 'day_start': 0, 'day_end': 86400,
                            'spend': {'total': 0, 'buckets': [], 'caveat': 'server caveat'},
                            'tools': {'items': [], 'dead_weight': []}, 'commands': [], 'timeline': []})
        self.assertIn('server caveat', result['text'])
        self.assertIn('oversized records skipped (whole cache): 3', result['text'])

    def test_empty_data_renders_without_fabricated_charts(self):
        result = self.draw({'note': '', 'day': '2025-01-01', 'day_start': 0, 'day_end': 86400,
                            'spend': {'total': 0, 'buckets': [], 'bucket_size': 'day'},
                            'tools': {'items': [], 'dead_weight': []}, 'commands': [], 'timeline': []})
        self.assertIn('No recorded spend in this window.', result['text'])
        self.assertEqual(result['svg'], 0)
