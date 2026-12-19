"""Context history must reflect each provider's actual usage records."""
import json
import os
import tempfile
import unittest
from unittest import mock

from aitracker import config, util
from aitracker.providers import auggie, claude
from tests.test_agent_cache import _asst


class ContextSeriesTests(unittest.TestCase):
    def test_sampling_keeps_each_bucket_peak(self):
        points = [[i, i if i != 31 else 1000] for i in range(241)]
        sample = util.context_series(points)
        self.assertLessEqual(len(sample), 120)
        self.assertIn([31, 1000], sample)
        self.assertEqual([], util.context_series([]))

    def test_incremental_fold_preserves_existing_context_points(self):
        usage = lambda n: {'input_tokens': n, 'cache_read_input_tokens': 2}
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, 'session.jsonl')
            with open(path, 'w') as f:
                f.write(json.dumps(_asst('2026-07-13T12:00:00Z', [], 'm1', usage(10))) + '\n')
            first = util.file_fold('test.context-series', path, claude._TP_FOLD)
            with open(path, 'a') as f:
                f.write(json.dumps(_asst('2026-07-13T12:00:02Z', [], 'm2', usage(20))) + '\n')
            updated = util.file_fold('test.context-series', path, claude._TP_FOLD)
            cold = claude._transcript_pass(path)
        self.assertEqual([12], [p[1] for p in first['context_series']])
        self.assertEqual([12, 22], [p[1] for p in updated['context_series']])
        self.assertEqual(cold['context_series'], updated['context_series'])

    def test_synthetic_usage_does_not_add_context_point(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, 'session.jsonl')
            rows = [_asst('2026-07-13T12:00:00Z', [], 'm1', {'input_tokens': 10}),
                    _asst('2026-07-13T12:00:01Z', [], 'err', {'input_tokens': 0}),
                    _asst('2026-07-13T12:00:02Z', [], 'm2', {'input_tokens': 20})]
            rows[1]['message']['model'] = '<synthetic>'
            with open(path, 'w') as f:
                for row in rows: f.write(json.dumps(row) + '\n')
            self.assertEqual([10, 20], [p[1] for p in claude._transcript_pass(path)['context_series']])

    def test_claude_series_and_agent_peak(self):
        u = lambda n: {'input_tokens': n, 'cache_read_input_tokens': 2,
                       'cache_creation_input_tokens': 3, 'output_tokens': 1}
        with tempfile.TemporaryDirectory() as root:
            main = os.path.join(root, 'session.jsonl')
            with open(main, 'w') as f:
                f.write(json.dumps(_asst('2026-07-13T12:00:00Z', [], 'm1', u(10))) + '\n')
                f.write(json.dumps(_asst('2026-07-13T12:00:02Z', [], 'm2', u(20))) + '\n')
            adir = os.path.join(root, 'session', 'subagents')
            os.makedirs(adir)
            with open(os.path.join(adir, 'agent-aaa.jsonl'), 'w') as f:
                f.write(json.dumps(_asst('2026-07-13T12:00:00Z', [], 'a1', u(30))) + '\n')
                f.write(json.dumps(_asst('2026-07-13T12:00:02Z', [], 'a2', u(4))) + '\n')
            with mock.patch.object(claude, 'load_tasks', return_value=[]), \
                 mock.patch.object(claude, 'load_titles', return_value={}), \
                 mock.patch.object(claude, 'load_notes', return_value={}), \
                 mock.patch.object(claude, '_host_start', return_value=0), \
                 mock.patch.object(claude, '_blocked_jobs', return_value={}), \
                 mock.patch.object(claude, '_live_daemon_shorts', return_value=set()), \
                 mock.patch.object(claude, 'job_for', return_value=None), \
                 mock.patch.object(claude, 'mcp_state', return_value={}), \
                 mock.patch.object(claude, 'child_agent_sessions', return_value=[]):
                result = claude.parse_session(main)
            self.assertEqual([15, 25], [p[1] for p in result['context_series']])
            self.assertEqual(35, result['agents_bg'][0]['ctx_peak'])
            self.assertIsNone(result['agents_bg'][0]['ctx_peak_relative'])

    def test_agent_peak_is_relative_to_largest_known_peer(self):
        with tempfile.TemporaryDirectory() as root:
            main = os.path.join(root, 'session.jsonl')
            open(main, 'w').close()
            adir = os.path.join(root, 'session', 'subagents')
            os.makedirs(adir)
            for aid, value in [('a', 20), ('b', 40)]:
                with open(os.path.join(adir, 'agent-' + aid + '.jsonl'), 'w') as f:
                    f.write(json.dumps(_asst('2026-07-13T12:00:00Z', [], aid,
                        {'input_tokens': value, 'cache_read_input_tokens': 0,
                         'cache_creation_input_tokens': 0})) + '\n')
            rows = claude.parse_agents(main)[0]
            self.assertEqual([50.0, 100.0], sorted(row['ctx_peak_relative'] for row in rows))

    def test_sparkline_handles_empty_and_shows_real_points(self):
        from tests import test_page_bundle as bundle
        if not bundle._HAS_NODE:
            self.skipTest('node unavailable')
        js = bundle._JS_PREAMBLE + bundle._extract_script_content(bundle._read_page()) + r'''
if(contextSeriesHtml([])!=="" || contextSeriesHtml(null)!=="") throw Error('empty chart');
const html=contextSeriesHtml([[1700000000,5],[1700000060,20]]);
if(!html.includes('<polyline') || !html.includes('<table>') || !html.includes('20 tokens') || !html.includes('ctx-point')) throw Error('chart missing');
''' + bundle._JS_EPILOGUE
        code, out, err = bundle._run_node(js)
        self.assertEqual(0, code, out + err)
        from pathlib import Path
        web = Path(__file__).resolve().parents[1] / 'aitracker' / 'web'
        self.assertIn('contextSeriesHtml(d.context_series)', (web / 'app.js').read_text())
        self.assertIn('contextSeriesHtml(session.context_series)', (web / 'ext_cr_detail.js').read_text())
        self.assertIn('contextSeriesHtml(series)', (web / 'ext_vt.js').read_text())

    def test_history_data_disclosure_survives_rerender(self):
        from tests import test_page_bundle as bundle
        if not bundle._HAS_NODE:
            self.skipTest('node unavailable')
        js = bundle._JS_PREAMBLE + bundle._extract_script_content(bundle._read_page()) + r'''
const html=contextSeriesHtml([[1700000000,5]]);
if (!html.includes('aria-expanded="false"') || !html.includes('class="ctx-table" hidden') || html.includes('<details')) throw Error('bad disclosure');
let attrs={'aria-expanded':'false'}, table={hidden:true};
let button={getAttribute:k=>attrs[k],setAttribute:(k,v)=>attrs[k]=v};
let root={querySelector:s=>s==='.ctx-toggle'?button:s==='.ctx-table'?table:null};
button.parentNode=root;
contextSeriesToggle(button);
if (table.hidden || !contextSeriesOpen(root) || attrs['aria-expanded']!=='true') throw Error('not opened');
let nextAttrs={'aria-expanded':'false'}, nextTable={hidden:true};
let nextButton={getAttribute:k=>nextAttrs[k],setAttribute:(k,v)=>nextAttrs[k]=v};
let nextRoot={querySelector:s=>s==='.ctx-toggle'?nextButton:s==='.ctx-table'?nextTable:null};
contextSeriesSetOpen(nextRoot,contextSeriesOpen(root));
if (nextTable.hidden || nextAttrs['aria-expanded']!=='true') throw Error('lost open state');
contextSeriesToggle(button);
if (!table.hidden || contextSeriesOpen(root)) throw Error('not closed');
''' + bundle._JS_EPILOGUE
        code, out, err = bundle._run_node(js)
        self.assertEqual(0, code, out + err)

    def test_peak_ui_uses_relative_width_and_no_percentage_or_limit(self):
        from tests import test_page_bundle as bundle
        if not bundle._HAS_NODE:
            self.skipTest('node unavailable')
        js = bundle._JS_PREAMBLE + bundle._extract_script_content(bundle._read_page()) + r'''
const small=contextPeakHtml({ctx_peak:62000,ctx_peak_relative:50});
const big=contextPeakHtml({ctx_peak:124000,ctx_peak_relative:100});
const solo=contextPeakHtml({ctx_peak:62000,ctx_peak_relative:null});
if(!small.includes('62k peak context') || !small.includes('width="50"') ||
   !big.includes('width="100"') || !small.includes('relative to the largest agent in this session') ||
   small.includes('%') || small.includes('limit') || solo.includes('<svg')) throw Error('bad peak meter');
''' + bundle._JS_EPILOGUE
        code, out, err = bundle._run_node(js)
        self.assertEqual(0, code, out + err)
        from pathlib import Path
        web = Path(__file__).resolve().parents[1] / 'aitracker' / 'web'
        self.assertIn('${contextPeakHtml(a)}', (web / 'app.js').read_text())
        self.assertIn('? contextPeakHtml(a) : ""', (web / 'ext_cr_detail.js').read_text())

    def test_auggie_series_and_limit(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, 'session.json'), 'w') as f:
                json.dump({'sessionId': 'session', 'chatHistory': [{'finishedAt': '2026-07-13T12:00:00Z',
                    'exchange': {'response_nodes': [{'token_usage': {'input_tokens': 10,
                        'cache_read_input_tokens': 5, 'cache_creation_input_tokens': 3,
                        'max_context_tokens': 500}}]}}]}, f)
            with mock.patch.object(config, 'AUGGIE_SESSIONS', root):
                result = auggie.parse_auggie('session')
            self.assertEqual([18], [p[1] for p in result['context_series']])
            self.assertEqual(500, result['context']['limit'])
