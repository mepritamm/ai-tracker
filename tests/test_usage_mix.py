"""Session usage mix must include first-seen main and sub-agent usage."""
import json
import os
import tempfile
import unittest
import subprocess
import sys
from unittest import mock
from aitracker import config
from aitracker.providers import claude, auggie
from tests.test_agent_cache import _asst


class UsageMixTests(unittest.TestCase):
    def test_claude_main_and_agent_first_usage_are_counted_once(self):
        first = {'input_tokens': 100, 'cache_read_input_tokens': 20,
                 'cache_creation_input_tokens': 40,
                 'cache_creation': {'ephemeral_5m_input_tokens': 30, 'ephemeral_1h_input_tokens': 10},
                 'output_tokens': 12, 'output_tokens_details': {'thinking_tokens': 2}}
        repeated = dict(first, input_tokens=999, output_tokens=999)
        agent = {'input_tokens': 50, 'cache_read_input_tokens': 5,
                 'cache_creation_input_tokens': 5,
                 'cache_creation': {'ephemeral_5m_input_tokens': 3, 'ephemeral_1h_input_tokens': 2},
                 'output_tokens': 9, 'output_tokens_details': {'thinking_tokens': 3}}
        with tempfile.TemporaryDirectory() as root:
            main = os.path.join(root, 'session.jsonl')
            with open(main, 'w') as f:
                for u in (first, repeated):
                    f.write(json.dumps(_asst('2026-07-13T12:00:00Z', [], 'same', u)) + '\n')
            adir = os.path.join(root, 'session', 'subagents')
            os.makedirs(adir)
            with open(os.path.join(adir, 'agent-aaa.jsonl'), 'w') as f:
                f.write(json.dumps(_asst('2026-07-13T12:00:01Z', [], 'same', agent)) + '\n')
            with mock.patch.object(claude, 'load_tasks', return_value=[]), \
                 mock.patch.object(claude, 'load_titles', return_value={}), \
                 mock.patch.object(claude, 'load_notes', return_value={}), \
                 mock.patch.object(claude, '_host_start', return_value=0), \
                 mock.patch.object(claude, '_blocked_jobs', return_value={}), \
                 mock.patch.object(claude, '_live_daemon_shorts', return_value=set()), \
                 mock.patch.object(claude, 'job_for', return_value=None), \
                 mock.patch.object(claude, 'mcp_state', return_value={}), \
                 mock.patch.object(claude, 'child_agent_sessions', return_value=[]):
                mix = claude.parse_session(main)['usage_mix']
                with open(main, 'a') as f:
                    f.write(json.dumps(_asst('2026-07-13T12:00:02Z', [], 'same', repeated)) + '\n')
                self.assertEqual(mix, claude.parse_session(main)['usage_mix'])
        self.assertEqual(150, mix['uncached_in'])
        self.assertEqual(25, mix['cache_read'])
        self.assertEqual((33, 12), (mix['cache_write_5m'], mix['cache_write_1h']))
        self.assertEqual((16, 5), (mix['out_visible'], mix['out_thinking']))
        self.assertAlmostEqual(100 * 25 / 220, mix['cache_hit_pct'], places=1)

    def test_auggie_reports_missing_split_as_unknown(self):
        with tempfile.TemporaryDirectory() as root:
            p = os.path.join(root, 'session.json')
            with open(p, 'w') as f:
                json.dump({'sessionId': 'session', 'chatHistory': [{'finishedAt': '2026-07-13T12:00:00Z',
                    'exchange': {'model_id': 'claude-opus-4-5', 'response_nodes': [
                        {'token_usage': {'input_tokens': 10, 'cache_read_input_tokens': 5,
                                         'cache_creation_input_tokens': 3, 'output_tokens': 4}}]}}]}, f)
            with mock.patch.object(config, 'AUGGIE_SESSIONS', root):
                mix = auggie.parse_auggie('session')['usage_mix']
        self.assertEqual((10, 5), (mix['uncached_in'], mix['cache_read']))
        self.assertIsNone(mix['cache_write_5m'])
        self.assertIsNone(mix['cache_write_1h'])
        self.assertIsNone(mix['out_thinking'])
        self.assertIsNone(mix['out_visible'])
        self.assertEqual(27.8, mix['cache_hit_pct'])
        self.assertEqual((18, 4), (mix['input_total'], mix['out_total']))
        self.assertEqual(3, mix['input_segments'][2]['value'])
        self.assertIn('not reported by Auggie', mix['note'])

    def test_incremental_fold_adds_new_usage_and_matches_full(self):
        from aitracker import util
        usage = {'input_tokens': 10, 'cache_read_input_tokens': 5,
                 'cache_creation_input_tokens': 3, 'output_tokens': 4,
                 'cache_creation': {'ephemeral_5m_input_tokens': 2, 'ephemeral_1h_input_tokens': 1},
                 'output_tokens_details': {'thinking_tokens': 1}}
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, 'increment.jsonl')
            with open(path, 'w') as f:
                f.write(json.dumps(_asst('2026-07-13T12:00:00Z', [], 'm1', usage)) + '\n')
            util.file_fold('test.usage-mix', path, claude._TP_FOLD)
            with open(path, 'a') as f:
                f.write(json.dumps(_asst('2026-07-13T12:00:01Z', [], 'm2', usage)) + '\n')
            incremental = util.file_fold('test.usage-mix', path, claude._TP_FOLD)
            full = util.fold_full(path, claude._TP_FOLD)
            self.assertEqual(full['mix'], incremental['mix'])
            self.assertEqual(20, util.usage_mix_result(incremental['mix'])['uncached_in'])

    def test_missing_components_and_empty_input_are_unknown(self):
        from aitracker import util
        mix = util.usage_mix_new()
        self.assertIsNone(util.usage_mix_result(mix)['cache_hit_pct'])
        util.usage_mix_add(mix, {'input_tokens': 2, 'output_tokens': 3})
        self.assertIsNone(util.usage_mix_result(mix)['out_visible'])
        self.assertIsNone(util.usage_mix_result(mix)['cache_hit_pct'])
        util.usage_mix_add(mix, {'input_tokens': 5, 'output_tokens': 1,
                                 'output_tokens_details': {'thinking_tokens': 1}})
        self.assertIsNone(util.usage_mix_result(mix)['out_thinking'])

    def test_cost_modal_renders_shared_mix_and_nulls_in_assembled_bundle(self):
        from tests import test_page_bundle as bundle
        if not bundle._HAS_NODE:
            self.skipTest('node unavailable')
        js = bundle._JS_PREAMBLE + bundle._extract_script_content(bundle._read_page()) + r'''
const m={cache_hit_pct:50, input_total:50, out_total:4, input_segments:[{label:"Cache read",value:25,pct:50}],
  output_segments:[{label:"Thinking output",value:null,pct:null}],note:"not reported by Auggie"};
const html=usageMixHtml(m);
if(!html.includes("<svg") || !html.includes("25") || !html.includes("50%") ||
   !html.includes("Not reported") || !html.includes("Total: 4 tokens") || !html.includes("not reported by Auggie")) throw Error("usage mix missing");
if(!usageMixHtml({input_segments:[],output_segments:[]}).includes("<svg")) throw Error("empty mix");
if(usageMixHtml(null)!=="") throw Error("null mix");
let inserted=""; stubEl.insertAdjacentHTML=(where,value)=>{inserted=value};
openCostModal({},m);
if(!inserted.includes("Token composition")) throw Error("modal did not render mix");
''' + bundle._JS_EPILOGUE
        code, out, err = bundle._run_node(js)
        self.assertEqual(0, code, out + err)
        from pathlib import Path
        web = Path(__file__).resolve().parents[1] / 'aitracker' / 'web'
        self.assertIn('openCostModal(lastData.cost,lastData.usage_mix)', (web / 'app.js').read_text())
        self.assertIn('(ui.lastSession || {}).usage_mix', (web / 'ext_cr_detail.js').read_text())

    def test_usage_suite_skips_without_sqlite(self):
        root = os.path.dirname(os.path.dirname(__file__))
        script = '''import sys,builtins,unittest
sys.path.insert(0,sys.argv[1])
old=builtins.__import__
def no_sqlite(name,*args,**kwargs):
 if name == 'sqlite3': raise ImportError('unavailable')
 return old(name,*args,**kwargs)
builtins.__import__=no_sqlite
suite=unittest.defaultTestLoader.loadTestsFromName('tests.test_usage_acc')
r=unittest.TextTestRunner().run(suite)
sys.exit(0 if r.wasSuccessful() and len(r.skipped)>0 else 1)
'''
        proc = subprocess.run([sys.executable, '-I', '-c', script, root], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == '__main__':
    unittest.main()
