"""S3 — shared primitives, modal stack, nav seam and ui.css token discipline.

Written from the signatures in reports/ui-normalisation-impl-plan.md §2.5, not
from C1's implementation: C1 writes bob/web/ui.js + ui.css in parallel and
this suite is the independent check that the two agree.

The node smoke reuses the DOM-shim recipe of tests/test_page_bundle.py's
_JS_PREAMBLE (extended with createElement/setAttribute/classList/appendChild/
addEventListener/dispatchEvent/activeElement and a small selector engine), so
the builders and the modal stack run against the real shipped ui.js.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests import _websrc

WEB = _websrc.WEB
_HAS_NODE = shutil.which("node") is not None

# app.js:91-96 at base 84cd7b3 — the default "icons" markup, byte for byte.
ICO_CHECK = ('<svg class="ico" viewBox="0 0 24 24" aria-hidden="true" '
             'focusable="false"><use href="#i-check"/></svg>')


def _read(name):
    return _websrc.read(name)


def _strip_comments(text):
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def _run_node(source, timeout=60):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "harness.js")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(source)
        proc = subprocess.run(["node", path], capture_output=True, text=True,
                              timeout=timeout)
    return proc.returncode, proc.stdout, proc.stderr


# ---------------------------------------------------------------------------
# DOM shim — the test_page_bundle.py recipe, extended for the primitives.
# ---------------------------------------------------------------------------
_SHIM = r"""
var window = globalThis;
var __warns = [];
(function(){
  console.warn = function(){ __warns.push(Array.prototype.slice.call(arguments).join(" ")); };
})();

function El(tag){
  this.tagName = String(tag || "div").toUpperCase();
  this.nodeType = 1;
  this.childNodes = [];
  this.children = [];
  this.parentNode = null;
  this._attrs = {};
  this._listeners = [];
  this.style = {cssText: "" };
  this.hidden = false;
  this.disabled = false;
  this.value = "";
  this._text = "";
  this._html = "";
  this._classes = [];
  var self = this;
  this.classList = {
    add: function(){ for (var i=0;i<arguments.length;i++){ var c=String(arguments[i]); if (c && self._classes.indexOf(c)<0) self._classes.push(c); } },
    remove: function(){ for (var i=0;i<arguments.length;i++){ var c=String(arguments[i]); var j=self._classes.indexOf(c); if (j>=0) self._classes.splice(j,1); } },
    toggle: function(c, on){ c=String(c); var has=self._classes.indexOf(c)>=0; if (on===undefined) on=!has; if (on){ if(!has) self._classes.push(c); } else { var j=self._classes.indexOf(c); if (j>=0) self._classes.splice(j,1); } return !!on; },
    contains: function(c){ return self._classes.indexOf(String(c))>=0; }
  };
  var dataKey = function(k){ return "data-" + String(k).replace(/[A-Z]/g, function(m){ return "-" + m.toLowerCase(); }); };
  this.dataset = new Proxy({}, {
    get: function(_, k){ return self._attrs[dataKey(k)]; },
    set: function(_, k, v){ self._attrs[dataKey(k)]=String(v); return true; },
    deleteProperty: function(_, k){ delete self._attrs[dataKey(k)]; return true; }
  });
}
Object.defineProperty(El.prototype, "className", {
  get: function(){ return this._classes.join(" "); },
  set: function(v){ this._classes = String(v==null?"":v).split(/\s+/).filter(Boolean); }
});
Object.defineProperty(El.prototype, "id", {
  get: function(){ return this._attrs.id || ""; },
  set: function(v){ this._attrs.id = String(v); }
});
Object.defineProperty(El.prototype, "textContent", {
  get: function(){
    if (this.nodeType === 3) return this._text;
    if (this._html) return this._html.replace(/<[^>]*>/g, "");
    var s = this._text;
    for (var i=0;i<this.childNodes.length;i++) s += this.childNodes[i].textContent;
    return s;
  },
  set: function(v){
    this.childNodes.forEach(function(c){ c.parentNode=null; });
    this.childNodes = []; this.children = []; this._html = "";
    this._text = String(v==null?"":v);
  }
});
Object.defineProperty(El.prototype, "innerHTML", {
  get: function(){ return this._html; },
  set: function(v){
    this.childNodes.forEach(function(c){ c.parentNode=null; });
    this.childNodes = []; this.children = []; this._text = "";
    this._html = String(v==null?"":v);
  }
});
Object.defineProperty(El.prototype, "firstElementChild", { get: function(){ return this.children[0] || null; } });
Object.defineProperty(El.prototype, "lastElementChild", { get: function(){ return this.children[this.children.length-1] || null; } });
Object.defineProperty(El.prototype, "isConnected", {
  get: function(){ for (var n=this;n;n=n.parentNode) if (n===document) return true; return false; }
});

function _detach(c){
  if (!c || !c.parentNode) return;
  var p=c.parentNode, i=p.childNodes.indexOf(c);
  if (i>=0) p.childNodes.splice(i,1);
  var j=p.children.indexOf(c);
  if (j>=0) p.children.splice(j,1);
  c.parentNode=null;
}
El.prototype.appendChild=function(c){
  if (!c) return c;
  if (c.nodeType===11){ var kids=c.childNodes.slice(); for (var i=0;i<kids.length;i++) this.appendChild(kids[i]); return c; }
  _detach(c);
  this.childNodes.push(c);
  if (c.nodeType===1) this.children.push(c);
  c.parentNode=this;
  return c;
};
El.prototype.append=function(){ for (var i=0;i<arguments.length;i++) this.appendChild(arguments[i]); };
El.prototype.prepend=function(){ for (var i=arguments.length-1;i>=0;i--) this.insertBefore(arguments[i], this.childNodes[0]||null); };
El.prototype.insertBefore=function(c, ref){
  if (!ref) return this.appendChild(c);
  if (c.nodeType===11){ var kids=c.childNodes.slice(); for (var i=0;i<kids.length;i++) this.insertBefore(kids[i], ref); return c; }
  _detach(c);
  var idx=this.childNodes.indexOf(ref);
  if (idx<0) return this.appendChild(c);
  this.childNodes.splice(idx,0,c);
  if (c.nodeType===1){
    var ei=this.children.indexOf(ref);
    if (ei<0) ei=this.children.length;
    this.children.splice(ei,0,c);
  }
  c.parentNode=this;
  return c;
};
El.prototype.removeChild=function(c){ _detach(c); return c; };
El.prototype.remove=function(){ _detach(this); };
El.prototype.contains=function(n){ for (;n;n=n.parentNode) if (n===this) return true; return false; };
El.prototype.setAttribute=function(k,v){ k=String(k); this._attrs[k]=String(v); if (k==="class") this.className=v; };
El.prototype.getAttribute=function(k){ k=String(k); return Object.prototype.hasOwnProperty.call(this._attrs,k)?this._attrs[k]:null; };
El.prototype.hasAttribute=function(k){ return Object.prototype.hasOwnProperty.call(this._attrs,String(k)); };
El.prototype.removeAttribute=function(k){ k=String(k); delete this._attrs[k]; if (k==="class") this._classes=[]; };
El.prototype.addEventListener=function(type, fn, opts){
  if (typeof fn!=="function") return;
  var capture = opts===true || !!(opts && opts.capture);
  this._listeners.push({type:String(type), fn:fn, capture:capture});
};
El.prototype.removeEventListener=function(type, fn){
  type=String(type);
  this._listeners=this._listeners.filter(function(l){ return !(l.type===type && l.fn===fn); });
};
function _invoke(node, ev, capture){
  var list=node._listeners.slice();
  for (var i=0;i<list.length;i++){
    var l=list[i];
    if (l.type!==ev.type) continue;
    if (capture && !l.capture) continue;
    if (!capture && l.capture && node!==ev.target) continue;
    l.fn.call(node, ev);
  }
}
El.prototype.dispatchEvent=function(ev){
  if (!ev) return true;
  if (!ev.target) ev.target=this;
  ev.currentTarget=this;
  if (!ev.preventDefault) ev.preventDefault=function(){ this.defaultPrevented=true; };
  if (!ev.stopPropagation) ev.stopPropagation=function(){ this._stopped=true; };
  if (!ev.stopImmediatePropagation) ev.stopImmediatePropagation=function(){ this._stopped=true; };
  var path=[]; for (var n=this;n;n=n.parentNode) path.push(n);
  for (var i=path.length-1;i>=1;i--){ _invoke(path[i], ev, true); if (ev._stopped) return !ev.defaultPrevented; }
  _invoke(this, ev, false);
  if (ev._stopped) return !ev.defaultPrevented;
  if (ev.bubbles!==false){
    for (var j=1;j<path.length;j++){ _invoke(path[j], ev, false); if (ev._stopped) break; }
  }
  return !ev.defaultPrevented;
};
function _parseSimple(s){
  var out={tag:null,id:null,classes:[],attrs:[],not:null};
  s=String(s||"").replace(/:scope\b/g,"").trim();
  var re=/([a-zA-Z][\w-]*|\*)|#([\w-]+)|\.([\w-]+)|\[([^\]]+)\]|:not\(([^)]+)\)/g;
  var m;
  while ((m=re.exec(s))){
    if (m[1]) out.tag=m[1].toLowerCase();
    else if (m[2]) out.id=m[2];
    else if (m[3]) out.classes.push(m[3]);
    else if (m[4]){
      var a=m[4], eq=a.indexOf("=");
      if (eq<0) out.attrs.push({name:a.trim(), value:null});
      else out.attrs.push({name:a.slice(0,eq).trim(), value:a.slice(eq+1).trim().replace(/^["']|["']$/g,"")});
    } else if (m[5]) out.not=m[5];
  }
  return out;
}
function _matchesSimple(el, simple){
  if (!el || el.nodeType!==1) return false;
  var p=_parseSimple(simple);
  if (p.tag && p.tag!=="*" && el.tagName.toLowerCase()!==p.tag) return false;
  if (p.id && el.id!==p.id) return false;
  for (var i=0;i<p.classes.length;i++) if (!el.classList.contains(p.classes[i])) return false;
  for (var j=0;j<p.attrs.length;j++){
    var a=p.attrs[j];
    if (!el.hasAttribute(a.name)) return false;
    if (a.value!==null && el.getAttribute(a.name)!==a.value) return false;
  }
  if (p.not && _matchesSimple(el, p.not)) return false;
  return true;
}
function _matchChain(el, parts){
  if (!_matchesSimple(el, parts[parts.length-1])) return false;
  var idx=parts.length-2, node=el.parentNode;
  while (idx>=0){
    while (node && node.nodeType!==1) node=node.parentNode;
    if (!node) return false;
    if (_matchesSimple(node, parts[idx])) idx--;
    node=node.parentNode;
  }
  return true;
}
function _matches(el, selector){
  var groups=String(selector||"").split(",");
  for (var g=0;g<groups.length;g++){
    var sel=groups[g].trim();
    if (!sel) continue;
    var parts=[], cur="", depth=0;
    for (var i=0;i<sel.length;i++){
      var c=sel[i];
      if (c==="["||c==="(") depth++;
      else if (c==="]"||c===")") depth--;
      if ((/\s/.test(c) || c===">" || c==="+" || c==="~") && depth===0){ if (cur){parts.push(cur);cur="";} }
      else cur+=c;
    }
    if (cur) parts.push(cur);
    if (parts.length && _matchChain(el, parts)) return true;
  }
  return false;
}
function _walk(root, out){
  for (var i=0;i<root.childNodes.length;i++){
    var c=root.childNodes[i];
    if (c.nodeType===1){ out.push(c); _walk(c,out); }
  }
  return out;
}
El.prototype.querySelectorAll=function(sel){
  var all=_walk(this,[]), out=[];
  for (var i=0;i<all.length;i++) if (_matches(all[i], sel)) out.push(all[i]);
  return out;
};
El.prototype.querySelector=function(sel){ return this.querySelectorAll(sel)[0] || null; };
El.prototype.matches=function(sel){ return _matches(this, sel); };
El.prototype.closest=function(sel){
  var n=this;
  while (n && n.nodeType===1){ if (_matches(n, sel)) return n; n=n.parentNode; }
  return null;
};
El.prototype.focus=function(){ document.activeElement=this; };
El.prototype.blur=function(){ if (document.activeElement===this) document.activeElement=null; };
El.prototype.click=function(){ this.dispatchEvent({type:"click", bubbles:true}); };

var document = new El("document");
document.nodeType=9;
document.activeElement=null;
document.documentElement=new El("html");
document.head=new El("head");
document.body=new El("body");
document.documentElement.appendChild(document.head);
document.documentElement.appendChild(document.body);
document.appendChild(document.documentElement);
document.createElement=function(tag){ return new El(tag); };
document.createTextNode=function(t){ var e=new El("#text"); e.nodeType=3; e._text=String(t); return e; };
document.createDocumentFragment=function(){ var e=new El("fragment"); e.nodeType=11; return e; };
document.getElementById=function(id){
  var all=_walk(document,[]);
  for (var i=0;i<all.length;i++) if (all[i].id===String(id)) return all[i];
  return null;
};
document.querySelector=function(sel){ return document.documentElement.querySelector(sel); };
document.querySelectorAll=function(sel){ return document.documentElement.querySelectorAll(sel); };
document.readyState="complete";
window.document=document;

window.__docListeners=0;
window.__winListeners=0;
(function(){
  var add=document.addEventListener.bind(document);
  var rem=document.removeEventListener.bind(document);
  document.addEventListener=function(t,f,o){ window.__docListeners++; return add(t,f,o); };
  document.removeEventListener=function(t,f,o){ return rem(t,f,o); };
})();
window.addEventListener=function(){ window.__winListeners++; };
window.removeEventListener=function(){};
window.dispatchEvent=function(){ return true; };

var _ls={};
window.localStorage=new Proxy({
  getItem:function(k){ return _ls[k]===undefined?null:String(_ls[k]); },
  setItem:function(k,v){ _ls[k]=String(v); },
  removeItem:function(k){ delete _ls[k]; }
}, {
  get:function(t,k){ if (k in t) return t[k]; return _ls[k]===undefined?null:_ls[k]; },
  set:function(t,k,v){ if (k in t){ t[k]=v; return true; } _ls[k]=String(v); return true; }
});
window.matchMedia=function(){ return {matches:false, addEventListener:function(){}, removeEventListener:function(){}, addListener:function(){}, removeListener:function(){}}; };
window.getComputedStyle=function(){ return {getPropertyValue:function(){ return ""; }, overflowX:"visible", overflowY:"visible"}; };
window.getSelection=function(){ return {toString:function(){ return ""; }}; };
window.location={href:"", search:"", pathname:"/"};
window.__copied=null;
window.navigator={userAgent:"node", clipboard:{writeText:function(t){ window.__copied=String(t); return Promise.resolve(); }}};
window.fetch=function(){ return Promise.resolve({ok:true, json:function(){return Promise.resolve({});}, text:function(){return Promise.resolve("");}, headers:{get:function(){return null;}}}); };
window.__timers = [];
window.setTimeout=function(fn){ if (typeof fn==="function") window.__timers.push(fn); return window.__timers.length; };
window.clearTimeout=function(){};
window.setInterval=function(){ return 0; };
window.clearInterval=function(){};
window.__flushTimers=function(){ var q=window.__timers; window.__timers=[]; q.forEach(function(fn){ try{ fn(); }catch(e){} }); };
window.requestAnimationFrame=function(){ return 0; };
function CustomEvent(type, opts){ this.type=type; this.detail=opts&&opts.detail; this.bubbles=!!(opts&&opts.bubbles); this.cancelable=true; }
CustomEvent.prototype.preventDefault=function(){ this.defaultPrevented=true; };
CustomEvent.prototype.stopPropagation=function(){ this._stopped=true; };
CustomEvent.prototype.stopImmediatePropagation=function(){ this._stopped=true; };
window.CustomEvent=CustomEvent;
window.Event=CustomEvent;
process.on("unhandledRejection", function(){});
"""


def _run_ui(script):
    """Run `script` against the real ui.js; return the JSON it leaves in __RESULT."""
    source = (_SHIM + "\n" + _read("ui.js") + "\n" + script +
              "\n;console.log('OUT:' + JSON.stringify(globalThis.__RESULT));\n")
    rc, out, err = _run_node(source)
    if rc != 0:
        raise AssertionError("node exited %d\nstdout:\n%s\nstderr:\n%s" % (rc, out, err))
    lines = [line for line in out.splitlines() if line.startswith("OUT:")]
    if not lines:
        raise AssertionError("no OUT: result\nstdout:\n%s\nstderr:\n%s" % (out, err))
    return json.loads(lines[-1][4:])


def _split_top(body, sep=","):
    """Split a JS literal body on top-level separators (strings/brackets aware)."""
    parts, cur, depth, quote = [], "", 0, None
    i = 0
    while i < len(body):
        c = body[i]
        if quote:
            cur += c
            if c == "\\":
                cur += body[i + 1] if i + 1 < len(body) else ""
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c in "'\"`":
            quote = c
            cur += c
            i += 1
            continue
        if c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
        if c == sep and depth == 0:
            parts.append(cur)
            cur = ""
            i += 1
            continue
        cur += c
        i += 1
    if cur.strip():
        parts.append(cur)
    return parts


def _js_object(src, start):
    """Parse the plain object literal beginning at src[start] == '{'."""
    assert src[start] == "{"
    depth = 0
    end = start
    for i in range(start, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    out = {}
    for part in _split_top(src[start + 1:end - 1]):
        if ":" not in part:
            continue
        key, value = part.split(":", 1)
        key = key.strip().strip("\"'")
        value = value.strip()
        if value.startswith("["):
            vals = re.findall(r"\"([^\"]*)\"|'([^']*)'", value)
            out[key] = [a if a != "" else b for a, b in vals]
        elif value[:1] in "\"'":
            out[key] = value[1:-1]
        elif value in ("true", "false"):
            out[key] = value == "true"
        else:
            out[key] = value
    return out


def _ui_maps(kind):
    """Every `UI.<name>.<kind> = {...}` literal in ui.js (variants/defaults)."""
    src = _read("ui.js")
    found = {}
    # The plan writes UI.<name>.variants; C1 keeps the builder in a local and
    # assigns <name>.variants. Both are the same plain-literal map.
    pattern = r"(?:UI\.)?([A-Za-z0-9_]+)\." + re.escape(kind) + r"\s*=\s*\{"
    for match in re.finditer(pattern, src):
        found[match.group(1)] = _js_object(src, src.index("{", match.start()))
    return found


@unittest.skipUnless(_HAS_NODE, "node not available")
class PrimitiveNodeTests(unittest.TestCase):
    """Behavioural checks of the §2.5 builders against the real ui.js."""

    def test_dom_helpers_cx_esc_h(self):
        out = _run_ui(r"""
var clicks = 0;
var child = UI.h('i');
var el = UI.h('div', {class:'x', onclick:function(){ clicks++; }}, 'a', [child, null]);
el.dispatchEvent({type:'click'});
__RESULT = {
  cx: UI.cx('a', ['b', 'a'], {c:true, d:false}),
  esc: UI.esc('&<>'),
  escq: UI.esc('<"&\''),
  tag: el.tagName,
  cls: el.className,
  text: el.textContent,
  icons: el.querySelectorAll('i').length,
  childCount: el.children.length,
  clicks: clicks
};
""")
        self.assertEqual(out["cx"], "a b c")
        self.assertEqual(out["esc"], "&amp;&lt;&gt;")
        # UI.esc is the & < > " ' superset; the exact entity for quotes is free.
        self.assertNotIn("<", out["escq"])
        self.assertNotIn(">", out["escq"])
        self.assertNotIn('"', out["escq"])
        self.assertNotIn("'", out["escq"])
        self.assertIn("&lt;", out["escq"])
        self.assertIn("&amp;", out["escq"])
        self.assertRegex(out["escq"],
                         r"^(?:&(?:amp|lt|gt|quot|apos|#0*34|#0*39|#x22|#x27);)+$")
        self.assertEqual(out["tag"], "DIV")
        self.assertEqual(out["cls"], "x")
        self.assertEqual(out["text"], "a")
        self.assertEqual(out["icons"], 1)
        self.assertEqual(out["childCount"], 1)
        self.assertEqual(out["clicks"], 1)

    def test_builders_exist_and_no_options_match_defaults(self):
        out = _run_ui(r"""
var builders = {
  chip: function(){ return UI.chip('x'); },
  dot: function(){ return UI.dot('working'); },
  loader: function(){ return UI.loader('line'); },
  button: function(){ return UI.button('Go'); },
  icon: function(){ return UI.icon('check'); },
  seg: function(){ return UI.seg([{value:'a', label:'A'}]); },
  input: function(){ return UI.input({}); },
  banner: function(){ return UI.banner({text:'t'}); },
  meter: function(){ return UI.meter(1); },
  spark: function(){ return UI.spark([1,2]); },
  copy: function(){ return UI.copy('x'); },
  card: function(){ return UI.card({title:'T'}); }
};
var out = {missing:[], bad:[], noDefaults:[], maps:{}};
for (var name in builders){
  if (typeof UI[name] !== 'function'){ out.missing.push(name); continue; }
  var el;
  try { el = builders[name](); }
  catch (e){ out.bad.push(name + ':throw:' + e); continue; }
  if (!el || el.nodeType !== 1){ out.bad.push(name + ':notElement'); continue; }
  var d = UI[name].defaults, v = UI[name].variants;
  if (!d || !v){ out.noDefaults.push(name); continue; }
  var attrs = {};
  for (var k in d) attrs[k] = el.getAttribute('data-' + k);
  out.maps[name] = {defaults:d, attrs:attrs};
}
out.tooltip = typeof UI.tooltip;
out.popover = typeof UI.popover;
out.toast = typeof UI.toast;
out.modals = {open:typeof UI.modals.open, front:typeof UI.modals.front,
              closeAll:typeof UI.modals.closeAll};
out.buttonDefaults = UI.button && UI.button.defaults;
out.buttonVariants = UI.button && UI.button.variants;
__RESULT = out;
""")
        self.assertEqual(out["missing"], [])
        self.assertEqual(out["bad"], [])
        self.assertEqual(out["tooltip"], "function")
        self.assertEqual(out["popover"], "function")
        self.assertEqual(out["toast"], "function")
        self.assertEqual(out["modals"], {"open": "function", "front": "function",
                                          "closeAll": "function"})
        self.assertIn("button", out["maps"])
        for name, entry in out["maps"].items():
            for key, value in entry["defaults"].items():
                expected = str(value).lower() if isinstance(value, bool) else str(value)
                self.assertEqual(entry["attrs"].get(key), expected,
                                 "%s data-%s" % (name, key))
        self.assertEqual(out["buttonDefaults"], {"kind": "outline", "size": "md"})
        self.assertEqual(out["buttonVariants"], {
            "kind": ["solid", "outline", "ghost", "icon", "danger"],
            "size": ["sm", "md"],
        })

    def test_variants_unknown_value_falls_back_and_warns_once(self):
        out = _run_ui(r"""
__warns.length = 0;
var a = UI.variants('button', {kind:'nope'});
var b = UI.variants('button', {kind:'nope'});
var c = UI.variants('button', {});
__RESULT = {a:a, b:b, c:c, warns:__warns.length};
""")
        self.assertEqual(out["a"], {"data-kind": "outline", "data-size": "md"})
        self.assertEqual(out["b"], out["a"])
        self.assertEqual(out["c"], {"data-kind": "outline", "data-size": "md"})
        self.assertEqual(out["warns"], 1)

    def test_modal_stack_order_escape_terminal_exception_and_scrim(self):
        out = _run_ui(r"""
function frontIs(x){
  var f = UI.modals.front();
  if (!f) return false;
  return f === x || f === x.el || (f.el && (f.el === x || f.el === x.el));
}
function focusIn(cls, attr){
  var host = attr ? UI.h('div', {dataset:{ownEscape:'1'}}) : UI.h('div', {class:cls});
  var inner = UI.h('textarea');
  host.appendChild(inner);
  document.body.appendChild(host);
  inner.focus();
}
var A = UI.modals.open({title:'A'});
var B = UI.modals.open({title:'B'});
var frontB = frontIs(B);
document.dispatchEvent({type:'keydown', key:'Escape'});
var afterEscB = frontIs(A);
var C = UI.modals.open({title:'C'});
focusIn('xterm');
document.dispatchEvent({type:'keydown', key:'Escape'});
var afterXterm = frontIs(C);
focusIn('vttermwrap');
document.dispatchEvent({type:'keydown', key:'Escape'});
var afterVt = frontIs(C);
focusIn(null, true);
document.dispatchEvent({type:'keydown', key:'Escape'});
var afterOwn = frontIs(C);
var scrim = A.el.querySelector('.ui-scrim');
if (!scrim && A.el.parentNode) scrim = A.el.parentNode.querySelector('.ui-scrim');
if (!scrim && A.el.classList.contains('ui-scrim')) scrim = A.el;
var raised = false;
if (scrim){ scrim.dispatchEvent({type:'click', bubbles:true}); raised = frontIs(A); }
var normal = UI.h('button', {}, 'ok');
document.body.appendChild(normal);
normal.focus();
document.dispatchEvent({type:'keydown', key:'Escape'});
var afterNormal = frontIs(C);
__RESULT = {frontB:frontB, afterEscB:afterEscB, afterXterm:afterXterm,
            afterVt:afterVt, afterOwn:afterOwn, afterNormal:afterNormal,
            hasScrim:!!scrim, raised:raised};
UI.modals.closeAll();
""")
        self.assertTrue(out["frontB"], "last opened layer is front")
        self.assertTrue(out["afterEscB"], "Escape closes only the front layer")
        self.assertTrue(out["afterXterm"], "Escape inside .xterm is left to the terminal")
        self.assertTrue(out["afterVt"], "Escape inside .vttermwrap is left to the terminal")
        self.assertTrue(out["afterOwn"], "Escape inside [data-own-escape] is left to the widget")
        self.assertTrue(out["afterNormal"], "Escape outside a terminal closes the front")
        self.assertTrue(out["hasScrim"], "each layer exposes its .ui-scrim")
        self.assertTrue(out["raised"], "clicking a covered layer's scrim raises it")

    def test_nav_return_value_and_fallback_event(self):
        out = _run_ui(r"""
var seen = null;
function onNav(e){ seen = e.detail; }
document.addEventListener('ui:navigate', onNav);
var off = UI.nav.on('t', function(){ return 42; });
var v = UI.nav.open('t');
off();
var afterOff = UI.nav.open('t');
var other = UI.nav.open('other', {a:1});
document.removeEventListener('ui:navigate', onNav);
__RESULT = {v:v,
            afterOff:(afterOff === undefined ? null : afterOff),
            other:(other === undefined ? null : other),
            seen:seen};
""")
        self.assertEqual(out["v"], 42)
        self.assertIsNone(out["afterOff"])
        self.assertIsNone(out["other"])
        self.assertEqual(out["seen"], {"target": "other", "args": {"a": 1}})

    def test_toast_creates_lazy_host_and_prefers_toasts(self):
        out = _run_ui(r"""
var host0 = document.querySelector('.ui-toasts');
UI.toast('hello');
var host = document.querySelector('.ui-toasts');
var existing = UI.h('div', {id:'toasts'});
document.body.appendChild(existing);
var before = document.querySelectorAll('.ui-toasts').length;
UI.toast('second');
var after = document.querySelectorAll('.ui-toasts').length;
__RESULT = {had:!!host0, has:!!host,
            inBody: host ? host.parentNode === document.body : false,
            usedExisting: existing.childNodes.length > 0 && after === before};
""")
        self.assertFalse(out["had"])
        self.assertTrue(out["has"])
        self.assertTrue(out["inBody"])
        self.assertTrue(out["usedExisting"])

    def test_tooltip_lazily_creates_one_host(self):
        out = _run_ui(r"""
var el = UI.h('button', {}, 'B');
document.body.appendChild(el);
var before = document.querySelectorAll('.ui-tooltip').length;
var ret = UI.tooltip(el, 'hint', {placement:'top', delay:0});
['mouseenter','mouseover','pointerenter','focus','focusin'].forEach(function(type){
  el.dispatchEvent({type:type});
});
var hosts = document.querySelectorAll('.ui-tooltip');
__RESULT = {ret:(ret === undefined ? null : ret), before:before,
            count:hosts.length, text:hosts.length ? hosts[0].textContent : ''};
""")
        self.assertIsNone(out["ret"])
        self.assertEqual(out["before"], 0)
        self.assertEqual(out["count"], 1)
        self.assertIn("hint", out["text"])

    def test_chip_badge_and_filter_kinds(self):
        out = _run_ui(r"""
var clicks = 0;
var badge = UI.chip('New', {kind:'badge', tone:'state', state:'live', pressed:true});
var filter = UI.chip('Open', {kind:'filter', pressed:false,
                               onClick:function(){ clicks++; }});
filter.dispatchEvent({type:'click'});
__RESULT = {
  badgeKind:badge.getAttribute('data-kind'),
  badgeTone:badge.getAttribute('data-tone'),
  badgeState:badge.getAttribute('data-state'),
  badgePressed:badge.getAttribute('aria-pressed'),
  badgePressedAttr:badge.getAttribute('pressed'),
  badgeClass:badge.className,
  filterKind:filter.getAttribute('data-kind'),
  filterPressed:filter.getAttribute('aria-pressed'),
  filterClass:filter.className,
  clicks:clicks
};
""")
        self.assertEqual(out["badgeKind"], "badge")
        self.assertEqual(out["badgeTone"], "state")
        self.assertEqual(out["badgeState"], "live")
        self.assertIn(out["badgePressed"] if out["badgePressed"] is not None
                      else out["badgePressedAttr"], ("true", "pressed"))
        self.assertIn("ui-chip", out["badgeClass"].split())
        self.assertEqual(out["filterKind"], "filter")
        self.assertIn("ui-chip", out["filterClass"].split())
        self.assertEqual(out["clicks"], 1)

    def test_button_variants_pressed_and_click(self):
        out = _run_ui(r"""
var clicks = 0;
var b = UI.button('Go', {kind:'solid', size:'sm', pressed:true,
                         onClick:function(){ clicks++; }});
b.dispatchEvent({type:'click'});
__RESULT = {tag:b.tagName, kind:b.getAttribute('data-kind'),
            size:b.getAttribute('data-size'),
            pressed:b.getAttribute('aria-pressed'),
            pressedAttr:b.getAttribute('pressed'),
            cls:b.className, text:b.textContent, clicks:clicks};
""")
        self.assertEqual(out["tag"], "BUTTON")
        self.assertEqual(out["kind"], "solid")
        self.assertEqual(out["size"], "sm")
        self.assertIn(out["pressed"] if out["pressed"] is not None
                      else out["pressedAttr"], ("true", "pressed"))
        self.assertIn("ui-button", out["cls"].split())
        self.assertIn("Go", out["text"])
        self.assertEqual(out["clicks"], 1)

    def test_segmented_change(self):
        out = _run_ui(r"""
var got = null;
var seg = UI.seg([{value:'a', label:'A'}, {value:'b', label:'B'}],
                 {value:'a', role:'tabs', onChange:function(v){ got = v; }});
var buttons = seg.querySelectorAll('button');
if (!buttons.length) buttons = seg.children;
var count = buttons.length;
if (buttons[1]) buttons[1].dispatchEvent({type:'click', bubbles:true});
__RESULT = {count:count, text:seg.textContent, got:got,
            role:seg.getAttribute('data-role') || seg.getAttribute('role')};
""")
        self.assertEqual(out["count"], 2)
        self.assertIn("A", out["text"])
        self.assertIn("B", out["text"])
        self.assertEqual(out["got"], "b")

    def test_banner_kind_text_and_dismiss(self):
        out = _run_ui(r"""
var b = UI.banner({kind:'warn', text:'Careful', dismissible:true});
document.body.appendChild(b);
var buttons = b.querySelectorAll('button');
var before = b.parentNode === document.body;
if (buttons.length) buttons[buttons.length-1].dispatchEvent({type:'click', bubbles:true});
__RESULT = {kind:b.getAttribute('data-kind'), text:b.textContent,
            hadButton:buttons.length > 0, before:before,
            gone: b.parentNode === null || b.hidden === true || b.getAttribute('hidden') !== null};
""")
        self.assertEqual(out["kind"], "warn")
        self.assertIn("Careful", out["text"])
        self.assertTrue(out["hadButton"], "dismissible banner renders a dismiss button")
        self.assertTrue(out["before"])
        self.assertTrue(out["gone"])

    def test_meter_kinds_and_cached_fresh_parts(self):
        out = _run_ui(r"""
function marks(root){
  var out = {cached:0, fresh:0};
  function walk(n){
    for (var i=0;i<n.childNodes.length;i++){
      var c=n.childNodes[i];
      if (c.nodeType!==1) continue;
      var hay = c.className + ' ' + JSON.stringify(c._attrs) + ' ' + (c.style ? c.style.cssText : '');
      if (/cached/i.test(hay)) out.cached++;
      if (/fresh/i.test(hay)) out.fresh++;
      walk(c);
    }
  }
  walk(root);
  return out;
}
var bar = UI.meter(5, {max:10, kind:'bar'});
var ring = UI.meter(5, {max:10, kind:'ring'});
var stack = UI.meter(3, {max:10, kind:'stack', state:'working', parts:[
  {label:'a', value:1, kind:'cached'},
  {label:'b', value:2, kind:'fresh'}
]});
__RESULT = {bar:bar.getAttribute('data-kind'), ring:ring.getAttribute('data-kind'),
            stack:stack.getAttribute('data-kind'), state:stack.getAttribute('data-state'),
            marks:marks(stack)};
""")
        self.assertEqual(out["bar"], "bar")
        self.assertEqual(out["ring"], "ring")
        self.assertEqual(out["stack"], "stack")
        self.assertEqual(out["state"], "working")
        self.assertGreaterEqual(out["marks"]["cached"], 1)
        self.assertGreaterEqual(out["marks"]["fresh"], 1)

    def test_card_kind_density_and_content(self):
        out = _run_ui(r"""
var c = UI.card({title:'T', body:'B', kind:'panel', density:'compact'});
__RESULT = {kind:c.getAttribute('data-kind'),
            density:c.getAttribute('data-density'),
            cls:c.className, text:c.textContent};
""")
        self.assertEqual(out["kind"], "panel")
        self.assertEqual(out["density"], "compact")
        self.assertIn("ui-card", out["cls"].split())
        self.assertIn("T", out["text"])
        self.assertIn("B", out["text"])

    def test_icon_html_and_ico_are_byte_identical(self):
        _, ico_def = _websrc.find_def("ico")
        out = _run_ui(ico_def + r"""
__RESULT = {icon:UI.icon.html('check'), ico:ico('check'),
            withCls:UI.icon.html('check', 'x')};
""")
        self.assertEqual(out["icon"], ICO_CHECK)
        self.assertEqual(out["ico"], ICO_CHECK)
        self.assertEqual(out["withCls"],
                         ICO_CHECK.replace('class="ico"', 'class="ico x"'))

    def test_icon_html_empty_or_unknown_name_has_no_dangling_use(self):
        # An empty name (the old stateIcon fallback for an unmapped state) must
        # not emit <use href="#i-">; once the page's sprite is present an
        # unknown name is refused the same way.
        out = _run_ui(r"""
var sym = document.createElement('symbol');
sym.id = 'i-check';
document.body.appendChild(sym);
__RESULT = {empty: UI.icon.html(''), nil: UI.icon.html(null),
            known: UI.icon.html('check'), unknown: UI.icon.html('no-such-icon')};
""")
        self.assertEqual(out["empty"], "")
        self.assertEqual(out["nil"], "")
        self.assertNotIn('href="#i-"', out["empty"])
        self.assertIn('href="#i-check"', out["known"])
        self.assertEqual(out["unknown"], "")

    def test_ui_js_installs_no_listener_at_load(self):
        out = _run_ui("__RESULT = {doc:window.__docListeners, win:window.__winListeners};")
        self.assertEqual(out["doc"], 0, "ui.js must not add a document listener at load")
        self.assertEqual(out["win"], 0, "ui.js must not add a window listener at load")


class UiCssTests(unittest.TestCase):
    """Static contract between ui.js's variant maps and ui.css's token-only rules."""

    def setUp(self):
        self.css = _strip_comments(_read("ui.css"))

    def test_ui_css_uses_only_tokens_no_hex_no_zindex_literal(self):
        self.assertNotRegex(self.css, r"#[0-9a-fA-F]{3,8}\b", "hex colour literal")
        self.assertNotRegex(self.css, r"\b(?:rgb|rgba|hsl|hsla)\(", "colour function literal")
        self.assertNotRegex(self.css, r"z-index\s*:\s*[0-9]+", "z-index literal")
        self.assertNotRegex(self.css, r"var\(--[a-z0-9-]+\s*,\s*#", "hex fallback")

    def test_every_variant_key_value_has_a_css_rule(self):
        variants = _ui_maps("variants")
        self.assertTrue(variants, "ui.js declares no UI.<name>.variants maps")
        self.assertIn("button", variants)
        missing = []
        for name, mapping in variants.items():
            for key, values in mapping.items():
                if not isinstance(values, list):
                    values = [values]
                for value in values:
                    value = str(value).lower() if isinstance(value, bool) else str(value)
                    pattern = (r"\.ui-" + re.escape(name) +
                               r"\[data-" + re.escape(str(key)) +
                               r"\s*=\s*[\"']?" + re.escape(value) + r"[\"']?\s*\]")
                    if not re.search(pattern, self.css):
                        missing.append(".ui-%s[data-%s=%s]" % (name, key, value))
        self.assertEqual(missing, [])

    def test_a_disabled_button_has_its_own_look(self):                                      # screens 2, N4
        css = _strip_comments(self.css)
        rule = re.search(r"([^{}]*\.ui-btn:disabled[^{}]*)\{([^}]*)\}", css)
        self.assertIsNotNone(rule, "ui.css has no :disabled rule for the button")
        for sel in (".ui-btn:disabled", ".ui-button:disabled", ".ui-btn[data-kind]:disabled", ".ui-button[data-kind]:disabled"):
            self.assertIn(sel, [s.strip() for s in rule.group(1).split(",")])
        for prop in ("background", "border", "color", "cursor"):
            self.assertRegex(rule.group(2), r"(?m)^\s*%s\s*:" % prop)
        # equal specificity: it must come after every kind, hover and pressed rule
        self.assertGreater(rule.start(), max(m.start() for m in re.finditer(r"\.ui-btn(\[[^\]]*\])?(:hover)?\s*[,{]", css)
                                             if "svg" not in css[m.start():m.end()]))

    def test_every_ui_class_has_a_builder(self):
        # Structural/internal classes named by the design (S3 modal/toast/tooltip
        # hosts) are parts of a builder, not builders of their own.
        internal = ("modal", "scrim", "toast", "toasts", "tooltip")
        aliases = {"btn": "button"}
        builders = set(_ui_maps("variants")) | set(_ui_maps("defaults")) | {
            "chip", "dot", "loader", "button", "icon", "seg", "input",
            "banner", "meter", "spark", "copy", "card", "tooltip", "popover",
            "toast",
        }
        classes = set(re.findall(r"\.ui-([A-Za-z0-9_-]+)", self.css))
        missing = []
        for cls in sorted(classes):
            if "__" in cls:
                continue  # BEM part of a builder's root
            if cls in internal or any(cls.startswith(p + "-") for p in internal):
                continue
            if cls in aliases:
                continue
            if cls not in builders:
                missing.append(".ui-" + cls)
        self.assertEqual(missing, [])

    def test_no_other_stylesheet_declares_ui_selectors(self):
        offenders = []
        for name in sorted(os.listdir(WEB)):
            if not name.endswith(".css") or name == "ui.css":
                continue
            css = _strip_comments(_read(name))
            match = re.search(r"\.ui-[A-Za-z0-9_-]+", css)
            if match:
                offenders.append("%s: %s" % (name, match.group(0)))
        self.assertEqual(offenders, [])

    def test_focus_ring_is_the_one_shared_ring(self):
        rules = re.findall(r"([^{}]+)\{([^{}]*)\}", self.css)
        focus = [(sel, body) for sel, body in rules if ":focus-visible" in sel]
        self.assertTrue(focus, "ui.css has no :focus-visible rule")
        selectors = " , ".join(sel for sel, _ in focus)
        bodies = " ".join(body for _, body in focus)
        self.assertRegex(bodies, r"outline\s*:\s*2px\s+solid\s+var\(--line-focus\)")
        self.assertRegex(bodies, r"outline-offset\s*:\s*1px")
        self.assertRegex(selectors, r'\.ui-|\[class\^?="ui-\]|\[class\*=" ui-"\]')
        self.assertRegex(selectors, r"\[role\s*=\s*[\"']?button[\"']?\]")
        for token in ("button", "input", "select", "textarea"):
            self.assertRegex(selectors, r"(?<![\w-])" + token + r"(?![\w-])")
        self.assertRegex(selectors, r"(?<![\w-])a(?![\w-])")

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_node_check_ui_js(self):
        proc = subprocess.run(["node", "--check", os.path.join(WEB, "ui.js")],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
