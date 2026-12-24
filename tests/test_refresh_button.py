"""Always-on Refresh button: static checks on the assembled page (no node needed)."""
import json
import re
import shutil
import subprocess
import unittest

from aitracker.page import build_page


def _fn_body(src, name):
    i = src.index("async function %s(" % name)
    j = src.index("\n}\n", i)
    return src[i:j]


class RefreshButtonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = build_page()

    def test_refreshnow_defined_once_and_delegates(self):
        self.assertEqual(self.page.count("async function refreshNow("), 1)
        body = _fn_body(self.page, "refreshNow")
        self.assertIn("loadSide()", body)
        self.assertIn("poll()", body)
        self.assertNotIn("fetch(", body, "refreshNow must not own a fetch path")

    def test_inflight_guard_and_aria_busy(self):
        body = _fn_body(self.page, "refreshNow")
        self.assertIn("if(refreshBusy)return", body)
        self.assertIn('setAttribute("aria-busy"', body)
        self.assertIn("finally", body)
        self.assertIn('removeAttribute("aria-busy")', body)

    def test_no_host_gating(self):
        body = _fn_body(self.page, "refreshNow")
        for bad in ("readonly", "isLocal", "tunnel", "hostname"):
            self.assertNotIn(bad, body)

    def test_cr_button_between_alerts_and_config(self):
        a = self.page.index("els.topbar.appendChild(els.bell)")
        r = self.page.index("cr-icon-btn cr-refresh")
        c = self.page.index("title: 'Config'")
        self.assertLess(a, r)
        self.assertLess(r, c)
        blk = self.page[r:c]
        self.assertIn("'data-refresh'", blk)
        self.assertIn("refreshNow()", blk)
        self.assertIn("['Refresh']", blk)
        # topIconButton maps ariaLabel -> the real aria-label attribute.
        self.assertIn("ariaLabel: 'Refresh now'", blk)
        self.assertIn("btn.setAttribute('aria-label', opts.ariaLabel)", self.page)

    def test_classic_button_in_served_page(self):
        m = re.search(r"<button[^>]*id=refreshbtn[^>]*>", self.page)
        self.assertIsNotNone(m)
        tag = m.group(0)
        for need in ("data-refresh", "onclick=refreshNow()", 'aria-label="Refresh now"'):
            self.assertIn(need, tag)

    def test_css_spin_and_reduced_motion(self):
        self.assertIn("@keyframes refreshSpin", self.page)
        m = re.search(r"@media \(prefers-reduced-motion: reduce\)\{\.tracker-refreshing \[data-refresh\][^\n]*", self.page)
        self.assertIsNotNone(m)
        self.assertIn("animation:none", m.group(0))

    def test_icon_only_tier_raised_for_refresh(self):
        m = re.search(r"@media \(min-width: 1280px\) and \(max-width: (\d+)px\)", self.page)
        self.assertGreaterEqual(int(m.group(1)), 1759)

    def _key_handler(self):
        i = self.page.index('// `r` = Refresh now.')
        j = self.page.index("\n});\n", i)
        return self.page[i:j]

    def test_r_shortcut_calls_refreshnow(self):
        h = self._key_handler()
        self.assertIn('document.addEventListener("keydown"', h)
        self.assertIn('e.key!=="r"', h)
        self.assertTrue(h.rstrip().endswith("refreshNow();"))

    def test_r_shortcut_modifier_and_repeat_guards(self):
        h = self._key_handler()
        for need in ("e.repeat", "e.ctrlKey", "e.metaKey", "e.altKey", "e.shiftKey", "e.defaultPrevented"):
            self.assertIn(need, h)

    def test_r_shortcut_editable_terminal_and_modal_guards(self):
        h = self._key_handler()
        for need in ("INPUT|TEXTAREA|SELECT", "isContentEditable", ".xterm,#cr-term-root",
                     "msgmodal", "diffmodal", "cr-dialog-layer"):
            self.assertIn(need, h)

    def test_buttons_advertise_shortcut(self):
        tag = re.search(r"<button[^>]*id=refreshbtn[^>]*>", self.page).group(0)
        self.assertIn('aria-keyshortcuts="r"', tag)
        self.assertIn('title="Refresh now (r)"', tag)
        blk = self.page[self.page.index("cr-icon-btn cr-refresh"):self.page.index("title: 'Config'")]
        self.assertIn("'aria-keyshortcuts': 'r'", blk)
        self.assertIn("title: 'Refresh now (r)'", blk)


_NODE_REFRESH = """
'use strict';
var sideBusy=false, pollBusy=false, pendingDirty=false;
var attempts={side:0,poll:0}, started={side:0,poll:0}, hold=null;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function loadSide(){ attempts.side++; if(sideBusy)return; sideBusy=true; started.side++;
  try{ if(hold) await hold; else await sleep(20); } finally{ sideBusy=false; } }
async function poll(){ attempts.poll++; if(pollBusy)return; pollBusy=true; started.poll++;
  try{ await sleep(20); } finally{ pollBusy=false; } }
var document={querySelectorAll:()=>[], documentElement:{classList:{add(){},remove(){}}}};
__REFRESH__
(async()=>{
  const out={};
  // repeat clicks while busy collapse to one call
  const r1=refreshNow(), r2=refreshNow(); await Promise.all([r1,r2]);
  out.repeat={side:attempts.side,poll:attempts.poll};
  out.pendingDirty=pendingDirty;
  // click during an in-flight timer tick: wait for it, then a fresh request goes out
  attempts={side:0,poll:0}; started={side:0,poll:0};
  let release; hold=new Promise(r=>{release=r;});
  loadSide();                       // the timer tick, held in flight
  let settled=false; const r=refreshNow().then(()=>{settled=true;});
  await sleep(600);
  out.beforeLand={started:started.side,settled};
  hold=null; release(); await r;
  out.afterLand={started:started.side,settled};
  console.log(JSON.stringify(out));
})();
"""

_NODE_KEYS = """
'use strict';
var calls=0; function refreshNow(){ calls++; }
var handler=null, msg={style:{display:""}};
var document={addEventListener(t,f){ handler=f; }, querySelector:()=>null};
function $(id){ return msg; }
__HANDLER__
function ev(o){ return Object.assign({key:"r",defaultPrevented:false,repeat:false,ctrlKey:false,metaKey:false,altKey:false,shiftKey:false,target:{tagName:"DIV",closest:()=>null}},o); }
function tgt(o){ return {target:Object.assign({tagName:"DIV",closest:()=>null},o)}; }
const ignored=[ev(tgt({tagName:"INPUT"})),ev(tgt({tagName:"TEXTAREA"})),ev(tgt({tagName:"SELECT"})),
  ev(tgt({isContentEditable:true})),ev(tgt({closest:()=>({})})),ev({shiftKey:true}),ev({ctrlKey:true}),
  ev({metaKey:true}),ev({altKey:true}),ev({repeat:true}),ev({key:"x"})];
ignored.forEach(handler);
const afterIgnored=calls;
handler(ev({}));
console.log(JSON.stringify({afterIgnored,afterPlain:calls}));
"""


@unittest.skipUnless(shutil.which("node"), "node not available")
class RefreshBehaviourTest(unittest.TestCase):
    """Runs the REAL refreshNow and `r` key handler from the built page under node, with stubs."""

    @classmethod
    def setUpClass(cls):
        cls.page = build_page()

    def _node(self, script):
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout.strip().splitlines()[-1])

    def test_refreshnow_behaviour_and_r_key_guards(self):
        p = self.page
        i = p.index("let refreshBusy=false;")
        refresh = p[i:p.index("\n}\n", p.index("async function refreshNow(", i)) + 3]
        out = self._node(_NODE_REFRESH.replace("__REFRESH__", refresh))
        self.assertEqual(out["repeat"], {"side": 1, "poll": 1}, "repeat clicks while busy must not double-call")
        self.assertTrue(out["pendingDirty"], "Refresh must mark the pending card stale")
        self.assertEqual(out["beforeLand"], {"started": 1, "settled": False},
                         "must wait for the in-flight tick, not spin-and-finish")
        self.assertEqual(out["afterLand"], {"started": 2, "settled": True},
                         "a fresh request must go out after the in-flight one lands")

        h0 = p.index("document.addEventListener(\"keydown\",e=>{\n  if(e.key!==\"r\"")
        handler = p[h0:p.index("\n});", h0) + 4]
        keys = self._node(_NODE_KEYS.replace("__HANDLER__", handler))
        self.assertEqual(keys["afterIgnored"], 0, "r must be ignored in inputs/terminals/with modifiers/repeat")
        self.assertEqual(keys["afterPlain"], 1, "plain r on a non-editable target must refresh once")

    def test_help_lists_r_shortcut(self):
        # Setup and Help's shortcuts are server content now (GET /api/help),
        # not a literal in the served page.
        from aitracker import help_content
        self.assertIn(["r", "Refresh now"], help_content.REFERENCE["shortcuts"])
        self.assertNotIn("['r', 'Refresh now']", self.page)


if __name__ == "__main__":
    unittest.main()
