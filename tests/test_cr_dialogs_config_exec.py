"""EXECUTED test (Node + a tiny fake DOM) for the Config dialog's Terminal section:
the "OpenRouter: launcher not configured" note must follow the SERVER's
OPENROUTER_CONFIGURED flag live -- after a successful POST of OPENROUTER_LAUNCHER the
dialog re-reads GET /api/config and toggles the note in place (no re-render, so focus and
the row's Saved badge survive), instead of keeping it painted from the first open. Skipped when `node` is absent."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

_WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "aitracker", "web")
_HAS_NODE = shutil.which("node") is not None

_HARNESS = r"""
class Cls { constructor(el){this.el=el;}
  _l(){return (this.el.className||'').split(/\s+/).filter(Boolean);}
  add(...c){const l=this._l();c.forEach(x=>{if(!l.includes(x))l.push(x)});this.el.className=l.join(' ');}
  remove(...c){this.el.className=this._l().filter(x=>!c.includes(x)).join(' ');}
  toggle(c,f){const on=f===undefined?!this._l().includes(c):f;on?this.add(c):this.remove(c);return on;}
  contains(c){return this._l().includes(c);} }
class El { constructor(tag){this.tagName=tag;this.children=[];this.parentNode=null;this.className='';
  this.attrs={};this.handlers={};this.classList=new Cls(this);this._text='';this.value='';this.style={};}
  get firstChild(){return this.children[0]||null;}
  get firstElementChild(){return this.children.find(c=>c.tagName)||null;}
  get offsetParent(){return {};}
  appendChild(c){if(c.parentNode)c.parentNode.removeChild(c);c.parentNode=this;this.children.push(c);return c;}
  removeChild(c){this.children=this.children.filter(x=>x!==c);c.parentNode=null;return c;}
  set innerHTML(v){this.children.forEach(c=>c.parentNode=null);this.children=[];this._text='';}
  get innerHTML(){return '';}
  set textContent(v){this.children=[];this._text=String(v);}
  get textContent(){return this._text+this.children.map(c=>c.textContent).join('');}
  setAttribute(k,v){this.attrs[k]=String(v);} getAttribute(k){return this.attrs[k];}
  addEventListener(t,f){(this.handlers[t]=this.handlers[t]||[]).push(f);}
  removeEventListener(){} focus(){}
  fire(t){(this.handlers[t]||[]).forEach(f=>f({target:this,preventDefault(){}}));}
  _all(out){this.children.forEach(c=>{if(c.tagName){out.push(c);c._all(out);}});return out;}
  _m(sel){return sel.split(',').some(s=>{s=s.trim();
    if(s[0]==='.')return this.classList.contains(s.slice(1));
    return s===this.tagName||s==='*';});}
  querySelectorAll(sel){return this._all([]).filter(e=>e._m(sel));}
  querySelector(sel){return this.querySelectorAll(sel)[0]||null;} }
class Txt { constructor(t){this.textContent=t;this.parentNode=null;} }
global.window = global; global.CR = undefined;
global.document = { createElement:t=>new El(t), createElementNS:(n,t)=>new El(t),
  createTextNode:t=>new Txt(t), addEventListener(){}, activeElement:null };
global.sessionStorage = {getItem(){return null;},setItem(){}};
global.location = {host:'x'};
// server state the stubbed fetch serves: configured flips with the launcher value
let launcher = '';
const calls = [];
global.fetch = (url, opt) => {
  calls.push((opt && opt.method || 'GET') + ' ' + url);
  const json = (body, ok=true) => Promise.resolve({ok, json: () => Promise.resolve(body)});
  if (url === '/api/tunnel') return json({on:false});
  if (url === '/api/config' && opt && opt.method === 'POST') {
    const b = JSON.parse(opt.body);
    if (b.key === 'OPENROUTER_LAUNCHER') launcher = b.value;
    return json({value: b.value});
  }
  if (url === '/api/config') return json({OPENROUTER_CONFIGURED: launcher !== '', OPENROUTER_ENABLED: true,
    OPENROUTER_LAUNCHER: {value: launcher}, OPENROUTER_SLOTS_FILE: {value: ''}});
  return json({});
};
const tick = () => new Promise(r => setTimeout(r, 20));
const SRC = require('fs').readFileSync(process.argv[2], 'utf8');
(async () => {
  (0, eval)(SRC);
  const root = new El('div');
  window.CR.dialogs.mount(root, {icon: () => ''});
  await tick();
  window.CR.dialogs.open('config', {section: 'Terminal'});
  await tick();
  const NOTE = 'launcher not configured';
  const has = () => root.querySelectorAll('p').some(n => !n.hidden && n.textContent.includes(NOTE));
  const rowInput = (label) => root.querySelectorAll('.cr-cfg-row')
    .filter(r => r.querySelector('.cr-cfg-row-name').textContent.startsWith(label))[0].querySelector('input');
  const out = {before: has()};
  const slot = rowInput('OpenRouter slot file');
  const inp = rowInput('OpenRouter launcher');
  inp.value = '/bin/launch'; inp.fire('change');
  await tick(); await tick();
  out.afterSet = has();
  out.badge = root.querySelectorAll('.cr-cfg-row').filter(r => r.querySelector('.cr-cfg-row-name').textContent.startsWith('OpenRouter launcher'))[0]
    .querySelector('.cr-cfg-status').textContent;
  out.sameSlot = rowInput('OpenRouter slot file') === slot;
  const n0 = calls.filter(c => c === 'GET /api/config').length;
  slot.value = '/tmp/slots.env'; slot.fire('change');
  await tick(); await tick();
  out.slotRefetch = calls.filter(c => c === 'GET /api/config').length - n0;
  const inp2 = rowInput('OpenRouter launcher');
  inp2.value = ''; inp2.fire('change');
  await tick(); await tick();
  out.afterClear = has();
  out.calls = calls;
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


_TERM_TAIL = r"""
const rec = [], posts = [];
let failNext = false;
global.applyTermTheme = v => rec.push(v);
global.fetch = (url, opt) => {
  const json = (body, ok=true) => Promise.resolve({ok, json: () => Promise.resolve(body)});
  if (url === '/api/tunnel') return json({on:false});
  if (url === '/api/config' && opt && opt.method === 'POST') {
    const b = JSON.parse(opt.body); posts.push(b);
    if (failNext) return json({error: 'invalid value for TERM_THEME'}, false);
    return json({value: b.value});
  }
  if (url === '/api/config') return json({TERM_THEME: {value: 'black', overridden: false, restart: false}});
  return json({});
};
const tick = () => new Promise(r => setTimeout(r, 20));
const SRC = require('fs').readFileSync(process.argv[2], 'utf8');
(async () => {
  (0, eval)(SRC);
  const root = new El('div');
  window.CR.dialogs.mount(root, {icon: () => ''});
  await tick();
  window.CR.dialogs.open('config', {section: 'Terminal'});
  await tick();
  const row = () => root.querySelectorAll('.cr-cfg-row')
    .filter(r => r.querySelector('.cr-cfg-row-name').textContent.startsWith('Terminal colours'))[0];
  const btn = (label) => row().querySelectorAll('.cr-seg-btn').filter(b => b.textContent === label)[0];
  const active = () => row().querySelectorAll('.cr-seg-btn').filter(b => b.classList.contains('is-active'))[0].textContent;
  btn('Follow app theme').fire('click');
  await tick(); await tick();
  const out = {afterOk: rec.slice(), badge: row().querySelector('.cr-cfg-status').textContent};
  failNext = true;
  btn('Black').fire('click');
  await tick(); await tick();
  out.rec = rec; out.posts = posts; out.active = active();
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""
_TERM_HARNESS = _HARNESS.split("// server state the stubbed fetch serves")[0] + _TERM_TAIL

_BYPASS_TAIL = r"""
const posts = [], initial = process.argv[3] !== 'off', refused = process.argv[3] === 'refused';
global.fetch = (url, opt) => {
  const json = (body, ok=true) => Promise.resolve({ok, json: () => Promise.resolve(body)});
  if (url === '/api/tunnel') return json({on:false});
  if (url === '/api/config' && opt && opt.method === 'POST') {
    const b = JSON.parse(opt.body); posts.push(b);
    if (refused) return json({error: 'bypass permissions can only be changed from this machine'}, false);
    return json({value: b.value});
  }
  if (url === '/api/config') return json({BYPASS_PERMISSIONS:{value:initial}});
  return json({});
};
const tick = () => new Promise(r => setTimeout(r, 20));
const SRC = require('fs').readFileSync(process.argv[2], 'utf8');
(async () => {
  (0, eval)(SRC);
  const root = new El('div');
  window.CR.dialogs.mount(root, {icon: () => ''});
  await tick();
  window.CR.dialogs.open('config', {section: 'Terminal'});
  await tick();
  const row = () => root.querySelectorAll('.cr-cfg-row').find(r => r.querySelector('.cr-cfg-row-name').textContent === 'Offer bypass permissions');
  if (!row()) {console.log(JSON.stringify({found:false})); return;}
  const btn = row().querySelector('.cr-toggle');
  const on = !!btn && btn.classList.contains('is-on');
  if (btn) btn.fire('click');
  await tick(); await tick();
  console.log(JSON.stringify({found:true, on, posts, onAfter: row().querySelector('.cr-toggle').classList.contains('is-on'),
    status: row().querySelector('.cr-cfg-status').textContent}));
})().catch(e => { console.error(e); process.exit(1); });
"""
_BYPASS_HARNESS = _HARNESS.split("// server state the stubbed fetch serves")[0] + _BYPASS_TAIL


# Revision 3 (no OpenRouter key): the Models tab and the Gateway/OpenRouter-launcher rows follow the server's
# OPENROUTER_ENABLED flag -- hidden until /api/config says a key is saved, and shown live after a key save.
_NAV_TAIL = r"""
let keySet = false, startModels = process.argv[3] === 'models';
const posts = [];
global.fetch = (url, opt) => {
  const json = (body, ok=true) => Promise.resolve({ok, status: ok ? 200 : 400, json: () => Promise.resolve(body)});
  if (url === '/api/tunnel') return json({on:false});
  if (url === '/api/config' && opt && opt.method === 'POST') {
    const b = JSON.parse(opt.body); posts.push(b.key);
    if (b.key === 'OPENROUTER_API_KEY') keySet = !!b.value;
    return json({value: b.value});
  }
  if (url === '/api/config') return json({OPENROUTER_ENABLED: keySet, OPENROUTER_CONFIGURED: true,
    GATEWAY: {value: 'openrouter'}, OPENROUTER_LAUNCHER: {value: ''}, OPENROUTER_SLOTS_FILE: {value: ''}});
  if (url.indexOf('/api/usage/openrouter') === 0) return json({key_set: keySet, file: 'cfg.json'});
  if (url.indexOf('/api/models') === 0) return json({wrappers: [], roles: [], catalog: []});
  return json({});
};
const tick = () => new Promise(r => setTimeout(r, 20));
const SRC = require('fs').readFileSync(process.argv[2], 'utf8');
(async () => {
  (0, eval)(SRC);
  const root = new El('div');
  window.CR.dialogs.mount(root, {icon: () => ''});
  await tick();
  window.CR.dialogs.open('config', {section: startModels ? 'Models' : 'Terminal'});
  const nav = () => root.querySelectorAll('.cr-cfg-nav-btn').map(b => b.textContent);
  const active = () => root.querySelectorAll('.cr-cfg-nav-btn').filter(b => b.classList.contains('is-active')).map(b => b.textContent)[0];
  const click = (label) => root.querySelectorAll('.cr-cfg-nav-btn').filter(b => b.textContent === label)[0].fire('click');
  const rows = () => root.querySelectorAll('.cr-cfg-row-name').map(n => n.textContent);
  const out = {beforeConfig: nav()};
  await tick(); await tick();
  out.navNoKey = nav(); out.activeNoKey = active(); out.rowsNoKey = rows();
  click('Server'); await tick();
  const setBtn = root.querySelectorAll('button').filter(b => b.textContent === 'Set')[0];
  setBtn.fire('click'); await tick();
  root.querySelectorAll('input').filter(i => i.className.indexOf('cr-or-key-input') >= 0)[0].value = 'sk-or-v1-x';
  root.querySelectorAll('button').filter(b => b.textContent === 'Save')[0].fire('click');
  for (let i = 0; i < 6; i++) await tick();
  out.navKey = nav();
  click('Terminal'); await tick();
  out.rowsKey = rows();
  out.posts = posts;
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""
_NAV_HARNESS = _HARNESS.split("// server state the stubbed fetch serves")[0] + _NAV_TAIL
_KEYSAVE_HARNESS = _NAV_HARNESS.replace("let keySet = false,", "let keySet = true,").replace(
    "return json({value: b.value});", "return json({value: b.value, restart_error: 'RESTART-BOOM'});").replace(
    "  out.navKey = nav();", "  out.navKey = nav(); out.serverText = root.textContent;").replace(
    "b.textContent === 'Set'", "b.textContent === 'Replace'")


def _run(harness=None, *args):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "h.js")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(harness or _HARNESS)
        proc = subprocess.run(["node", p, os.path.join(_WEB, "ext_cr_dialogs.js"), *args],
                              capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise AssertionError("node exited %d\n%s\n%s" % (proc.returncode, proc.stdout, proc.stderr))
    return json.loads(proc.stdout.strip().splitlines()[-1])


@unittest.skipUnless(_HAS_NODE, "node not on PATH")
class ConfigOpenRouterNoteLive(unittest.TestCase):
    def test_note_follows_server_flag_after_launcher_commit(self):
        r = _run()
        self.assertTrue(r["before"], "note shown while server says not configured")
        self.assertFalse(r["afterSet"], "note must vanish after launcher saved")
        self.assertEqual(r["badge"], "Saved", "no re-render: Saved badge survives")
        self.assertTrue(r["sameSlot"], "no re-render: other inputs keep identity/focus")
        self.assertEqual(r["slotRefetch"], 0, "slot file commit must not refetch config")
        self.assertTrue(r["afterClear"], "note must reappear after launcher cleared")


@unittest.skipUnless(_HAS_NODE, "node not on PATH")
class ConfigTermThemeLivePreview(unittest.TestCase):
    def test_preview_then_revert_on_failed_save(self):
        r = _run(_TERM_HARNESS)
        self.assertEqual(r["afterOk"], ["app"], "live preview applied on click")
        self.assertEqual(r["badge"], "Saved")
        self.assertEqual(r["posts"], [{"key": "TERM_THEME", "value": "app"},
                                      {"key": "TERM_THEME", "value": "black"}])
        self.assertEqual(r["rec"], ["app", "black", "app"], "failed save reverts to last-good value")
        self.assertEqual(r["active"], "Follow app theme", "control snaps back to last-good")


@unittest.skipUnless(_HAS_NODE, "node not on PATH")
class ConfigNoKeyHidesOpenRouter(unittest.TestCase):
    def test_models_tab_and_gateway_follow_the_server_flag(self):
        r = _run(_NAV_HARNESS)
        self.assertNotIn("Models", r["beforeConfig"], "hidden until /api/config is known (fail closed)")
        self.assertNotIn("Models", r["navNoKey"])
        self.assertIn("Terminal", r["navNoKey"])
        self.assertEqual(r["activeNoKey"], "Terminal")
        has = lambda rows, name: any(x.startswith(name) for x in rows)
        for row in ("Model gateway", "OpenRouter launcher", "OpenRouter slot file"):
            self.assertFalse(has(r["rowsNoKey"], row), row)
            self.assertTrue(has(r["rowsKey"], row), "shown once a key is saved: " + row)
        self.assertTrue(has(r["rowsNoKey"], "Max terminals"))
        self.assertIn("OPENROUTER_API_KEY", r["posts"])
        self.assertIn("Models", r["navKey"], "a key save adds the tab without reopening Config")

    def test_requested_models_section_lands_there_once_enabled(self):
        r = _run(_NAV_HARNESS, "models")
        self.assertEqual(r["activeNoKey"], "Interface", "Models asked for but hidden: Interface")
        self.assertIn("Models", r["navKey"])

    def test_key_save_keeps_restart_message(self):          # R3 review B5
        r = _run(_KEYSAVE_HARNESS)
        self.assertIn("Models", r["navKey"])
        self.assertIn("RESTART-BOOM", r["serverText"], "the save's own restart status survives onSaved")


@unittest.skipUnless(_HAS_NODE, "node not on PATH")
class ConfigBypassToggle(unittest.TestCase):
    def test_row_renders_and_posts_false(self):
        r = _run(_BYPASS_HARNESS)
        self.assertTrue(r["found"])
        self.assertTrue(r["on"])
        self.assertEqual(r["posts"], [{"key": "BYPASS_PERMISSIONS", "value": False}])

    def test_row_renders_off_and_posts_true(self):
        r = _run(_BYPASS_HARNESS, "off")
        self.assertTrue(r["found"])
        self.assertFalse(r["on"])
        self.assertEqual(r["posts"], [{"key": "BYPASS_PERMISSIONS", "value": True}])

    def test_refused_shows_reason(self):
        r = _run(_BYPASS_HARNESS, "refused")
        self.assertTrue(r["onAfter"], "rejected toggle snaps back to ON")
        self.assertIn("only be changed from this machine", r["status"])


if __name__ == "__main__":
    unittest.main()
