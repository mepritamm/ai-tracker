"""Execute both real client entry points against verified and misleading list rows."""
import json
import unittest

from tests import test_term_vt_exec as h


@unittest.skipUnless(h._HAS_NODE, "node not available")
class TestResumePeek(unittest.TestCase):
    def check(self, row, reuse):
        payload = json.dumps({"terminals": [dict({"tty": "tty-42"}, **row)]})
        common = "\nmain().catch(function(e){console.error(e.stack || String(e));process.exit(1);});\n"
        open_script = h._HARNESS_PRELUDE + h._OPENVT_MOCKS + h._PEEK_TERM_SRC + h._OPENVT_SRC + """
async function main() {
  __listQueue = [%s];
  openVT('sess1', 'resume'); await __flush(); flushRAF(); await __flush();
  console.log(JSON.stringify({peek: __windowOpenCalls.length, post: __ptyCalls.length,
                              url: __windowOpenCalls[0] || '', fetch: __fetchCalls[0]}));
}
""" % payload + common
        mount_script = "'use strict';\n" + h._MOUNTINTO_MOCKS + h._MOUNTINTO_SRC + """
async function main() {
  __listResponse = %s;
  var handle = mountInto(__makeEl('div'), {session:'sess1', mode:'resume'}, {renderer:'grid'});
  await __flush(); flushRAF(); await __flush();
  console.log(JSON.stringify({peek: __terminalCtorCalls.length, post: __ptyCalls.length,
                              bound: ttySession('tty-42'), fetch: __fetchCalls[0]}));
}
""" % payload + common
        for source in (open_script, mount_script):
            result = h._run_node(source)
            self.assertEqual(result['fetch'], '/api/term/list?fresh=1')
            self.assertEqual((result['peek'], result['post']), (1, 0) if reuse else (0, 1), result)
            if reuse and 'bound' in result:
                self.assertEqual(result['bound'], 'sess1')
            if reuse and 'url' in result:
                self.assertIn('sid=sess1', result['url'])

    def test_labels_never_count_as_identity(self):
        for row in (
            {"session": "sess1", "mode": "new", "live_session": "other"},
            {"session": "sess1", "mode": "resume", "live_session": ""},
            {"session": "other", "fg": {"session": "sess1"}},
            {"session": "sess1", "live_session": "sess1", "forked": True},
        ):
            with self.subTest(row=row):
                self.check(row, False)

    def test_verified_session_reuses_even_if_display_label_differs(self):
        self.check({"session": "other", "mode": "cwd", "live_session": "sess1"}, True)
