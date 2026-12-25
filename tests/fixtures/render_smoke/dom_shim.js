// Minimal DOM shim for offline render smoke tests. Not a browser: just enough
// tree, selectors and HTML parsing for the real assembled page to execute.
(function () {
  "use strict";
  var G = globalThis;
  G.window = G;

  var VOID = {area:1,base:1,br:1,col:1,embed:1,hr:1,img:1,input:1,link:1,meta:1,param:1,source:1,track:1,wbr:1};
  var ENT = {amp:"&", lt:"<", gt:">", quot:'"', apos:"'", nbsp:"\u00a0", "#39":"'"};
  function decode(s) {
    return String(s).replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, function (m, e) {
      if (e[0] === "#") {
        var n = e[1] === "x" || e[1] === "X" ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
        return isFinite(n) ? String.fromCodePoint(n) : m;
      }
      return Object.prototype.hasOwnProperty.call(ENT, e.toLowerCase()) ? ENT[e.toLowerCase()] : m;
    });
  }

  function TextNode(text) {
    this.nodeType = 3;
    this.tagName = "#TEXT";
    this.parentNode = null;
    this._text = String(text == null ? "" : text);
    this._children = [];
    this.style = {};
    this.dataset = {};
  }
  Object.defineProperty(TextNode.prototype, "textContent", {
    get: function () { return this._text; },
    set: function (v) { this._text = String(v == null ? "" : v); }
  });
  Object.defineProperty(TextNode.prototype, "nodeValue", {
    get: function () { return this._text; },
    set: function (v) { this._text = String(v == null ? "" : v); }
  });
  TextNode.prototype.cloneNode = function () { return new TextNode(this._text); };
  TextNode.prototype.remove = function () { if (this.parentNode) this.parentNode.removeChild(this); };
  Object.defineProperty(TextNode.prototype, "nextSibling", { get: function () { return sibling(this, 1); } });
  Object.defineProperty(TextNode.prototype, "previousSibling", { get: function () { return sibling(this, -1); } });

  function sibling(node, dir) {
    var p = node.parentNode;
    if (!p) return null;
    var a = p._children || [];
    var i = a.indexOf(node);
    return i < 0 ? null : (a[i + dir] || null);
  }

  function El(tag) {
    this.nodeType = 1;
    this.tagName = String(tag || "div").toUpperCase();
    this.parentNode = null;
    this._children = [];
    this._attrs = {};
    this._classes = new Set();
    this._text = "";
    this._html = null;
    this._listeners = {};
    this.style = {};
    this.dataset = {};
    this.hidden = false;
    this.value = "";
    this.disabled = false;
    this.checked = false;
    this.scrollTop = 0;
    this.scrollLeft = 0;
    this.scrollHeight = 0;
    this.scrollWidth = 0;
    this.clientHeight = 0;
    this.clientWidth = 0;
    this.isConnected = true;
    this._id = "";
  }
  Object.defineProperty(El.prototype, "children", { get: function () { return this._children.slice(); } });
  Object.defineProperty(El.prototype, "childNodes", { get: function () { return this._children.slice(); } });
  Object.defineProperty(El.prototype, "firstChild", { get: function () { return this._children[0] || null; } });
  Object.defineProperty(El.prototype, "lastChild", { get: function () { return this._children[this._children.length - 1] || null; } });
  Object.defineProperty(El.prototype, "firstElementChild", {
    get: function () { for (var i = 0; i < this._children.length; i++) if (this._children[i].nodeType === 1) return this._children[i]; return null; }
  });
  Object.defineProperty(El.prototype, "nextElementSibling", { get: function () { var n = sibling(this, 1); while (n && n.nodeType !== 1) n = sibling(n, 1); return n; } });
  Object.defineProperty(El.prototype, "previousElementSibling", { get: function () { var n = sibling(this, -1); while (n && n.nodeType !== 1) n = sibling(n, -1); return n; } });
  Object.defineProperty(El.prototype, "nextSibling", { get: function () { return sibling(this, 1); } });
  Object.defineProperty(El.prototype, "previousSibling", { get: function () { return sibling(this, -1); } });
  Object.defineProperty(El.prototype, "parentElement", { get: function () { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; } });
  Object.defineProperty(El.prototype, "id", {
    get: function () { return this._id; },
    set: function (v) { this._id = String(v == null ? "" : v); if (this._id) idRegistry[this._id] = this; }
  });
  Object.defineProperty(El.prototype, "className", {
    get: function () { return Array.from(this._classes).join(" "); },
    set: function (v) { this._classes = new Set(String(v == null ? "" : v).split(/\s+/).filter(Boolean)); }
  });
  Object.defineProperty(El.prototype, "textContent", {
    get: function () {
      if (this.tagName === "#TEXT") return this._text;
      if (!this._children.length) return this._text;
      return this._children.map(function (c) { return c.textContent; }).join("");
    },
    set: function (v) {
      this._children.forEach(function (c) { c.parentNode = null; });
      this._children = [];
      this._html = null;
      this._text = String(v == null ? "" : v);
    }
  });
  Object.defineProperty(El.prototype, "innerText", {
    get: function () { return this.textContent; },
    set: function (v) { this.textContent = v; }
  });
  Object.defineProperty(El.prototype, "innerHTML", {
    get: function () { return this._html != null ? this._html : serializeChildren(this); },
    set: function (v) {
      var html = String(v == null ? "" : v);
      this._html = html;
      this._children.forEach(function (c) { c.parentNode = null; });
      this._children = [];
      if (this.tagName === "TEMPLATE") {
        var frag = new El("#fragment");
        var tkids = parseFragment(html);
        for (var ti = 0; ti < tkids.length; ti++) frag.appendChild(tkids[ti]);
        this.content = frag;
        return;
      }
      var kids = parseFragment(html);
      for (var i = 0; i < kids.length; i++) { kids[i].parentNode = this; this._children.push(kids[i]); }
    }
  });
  Object.defineProperty(El.prototype, "outerHTML", { get: function () { return serialize(this); } });
  El.prototype.classList = null;
  function classListOf(el) {
    return {
      add: function () { for (var i = 0; i < arguments.length; i++) if (arguments[i]) el._classes.add(String(arguments[i])); },
      remove: function () { for (var i = 0; i < arguments.length; i++) el._classes.delete(String(arguments[i])); },
      toggle: function (c, force) {
        var has = el._classes.has(c);
        var want = force === undefined ? !has : !!force;
        if (want) el._classes.add(c); else el._classes.delete(c);
        return want;
      },
      contains: function (c) { return el._classes.has(c); },
      item: function (i) { return Array.from(el._classes)[i] || null; },
      get length() { return el._classes.size; }
    };
  }
  Object.defineProperty(El.prototype, "classList", { get: function () { return classListOf(this); } });

  El.prototype.setAttribute = function (k, v) {
    k = String(k).toLowerCase();
    v = String(v);
    this._attrs[k] = v;
    if (k === "id") this.id = v;
    else if (k === "class") this.className = v;
    else if (k === "hidden") this.hidden = true;
    else if (k === "value") this.value = v;
    else if (k === "disabled") this.disabled = true;
    else if (k === "checked") this.checked = true;
    else if (k === "style") this._parseStyle(v);
  };
  El.prototype.getAttribute = function (k) {
    k = String(k).toLowerCase();
    if (k === "class") return this.className || null;
    if (k === "id") return this._id || null;
    if (k === "value" && this.tagName === "INPUT") return this.value;
    return Object.prototype.hasOwnProperty.call(this._attrs, k) ? this._attrs[k] : null;
  };
  El.prototype.hasAttribute = function (k) { return Object.prototype.hasOwnProperty.call(this._attrs, String(k).toLowerCase()); };
  El.prototype.removeAttribute = function (k) {
    k = String(k).toLowerCase();
    delete this._attrs[k];
    if (k === "hidden") this.hidden = false;
    if (k === "disabled") this.disabled = false;
    if (k === "checked") this.checked = false;
    if (k === "id") this._id = "";
  };
  El.prototype.toggleAttribute = function (k, force) {
    var has = this.hasAttribute(k);
    var want = force === undefined ? !has : !!force;
    if (want) this.setAttribute(k, ""); else this.removeAttribute(k);
    return want;
  };
  El.prototype._parseStyle = function (v) {
    var self = this;
    String(v).split(";").forEach(function (decl) {
      var i = decl.indexOf(":");
      if (i > 0) self.style[decl.slice(0, i).trim()] = decl.slice(i + 1).trim();
    });
  };
  El.prototype.appendChild = function (c) {
    if (!c) return c;
    if (c.parentNode) c.parentNode.removeChild(c);
    this._children.push(c);
    c.parentNode = this;
    this._html = null;
    return c;
  };
  El.prototype.append = function () { for (var i = 0; i < arguments.length; i++) this.appendChild(arguments[i]); };
  El.prototype.insertBefore = function (c, ref) {
    if (!c) return c;
    if (c.parentNode) c.parentNode.removeChild(c);
    var i = ref ? this._children.indexOf(ref) : -1;
    if (i < 0) this._children.push(c); else this._children.splice(i, 0, c);
    c.parentNode = this;
    this._html = null;
    return c;
  };
  El.prototype.replaceChild = function (neu, old) {
    var i = this._children.indexOf(old);
    if (i < 0) return old;
    if (neu.parentNode) neu.parentNode.removeChild(neu);
    this._children[i] = neu; neu.parentNode = this; old.parentNode = null; this._html = null;
    return old;
  };
  El.prototype.removeChild = function (c) {
    var i = this._children.indexOf(c);
    if (i >= 0) this._children.splice(i, 1);
    c.parentNode = null;
    this._html = null;
    return c;
  };
  El.prototype.replaceChildren = function () {
    this._children.forEach(function (c) { c.parentNode = null; });
    this._children = [];
    this._html = null;
    for (var i = 0; i < arguments.length; i++) this.appendChild(arguments[i]);
  };
  El.prototype.remove = function () { if (this.parentNode) this.parentNode.removeChild(this); };
  El.prototype.contains = function (n) {
    if (n === this) return true;
    for (var i = 0; i < this._children.length; i++) {
      var c = this._children[i];
      if (c === n) return true;
      if (c.nodeType === 1 && c.contains(n)) return true;
    }
    return false;
  };
  El.prototype.addEventListener = function (t, fn) { (this._listeners[t] = this._listeners[t] || []).push(fn); };
  El.prototype.removeEventListener = function (t, fn) {
    var a = this._listeners[t] || [];
    var i = a.indexOf(fn);
    if (i >= 0) a.splice(i, 1);
  };
  El.prototype.dispatchEvent = function (ev) {
    ev = ev || {};
    ev.target = ev.target || this;
    var a = (this._listeners[ev.type] || []).slice();
    for (var i = 0; i < a.length; i++) a[i].call(this, ev);
    if (ev.bubbles && this.parentNode && !ev.cancelBubble) this.parentNode.dispatchEvent(ev);
    return !ev.defaultPrevented;
  };
  El.prototype.focus = function () { if (document) document.activeElement = this; };
  El.prototype.blur = function () { if (document && document.activeElement === this) document.activeElement = document.body; };
  El.prototype.click = function () { this.dispatchEvent({type: "click", bubbles: true}); };
  El.prototype.scrollIntoView = function () { this._scrolledIntoView = true; };
  El.prototype.scrollTo = function () {};
  El.prototype.getBoundingClientRect = function () { return {left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0}; };
  El.prototype.getClientRects = function () { return []; };
  El.prototype.insertAdjacentElement = function (pos, el) { this.appendChild(el); return el; };
  El.prototype.insertAdjacentHTML = function (pos, html) {
    var kids = parseFragment(String(html));
    for (var i = 0; i < kids.length; i++) this.appendChild(kids[i]);
  };
  El.prototype.cloneNode = function (deep) {
    var c = new El(this.tagName);
    c._attrs = JSON.parse(JSON.stringify(this._attrs));
    c._classes = new Set(this._classes);
    c._text = this._text;
    c.hidden = this.hidden;
    c.value = this.value;
    if (deep) {
      var self = this;
      this._children.forEach(function (ch) { c.appendChild(ch.cloneNode ? ch.cloneNode(true) : new TextNode(ch._text)); });
    }
    return c;
  };
  El.prototype.matches = function (sel) { return matchesSelector(this, sel); };
  El.prototype.closest = function (sel) {
    var n = this;
    while (n && n.nodeType === 1) { if (matchesSelector(n, sel)) return n; n = n.parentNode; }
    return null;
  };
  El.prototype.querySelector = function (sel) { return queryAll(this, sel)[0] || null; };
  El.prototype.querySelectorAll = function (sel) { return queryAll(this, sel); };
  El.prototype.getElementsByTagName = function (tag) {
    tag = String(tag).toUpperCase();
    return queryAll(this, "*").filter(function (e) { return tag === "*" || e.tagName === tag; });
  };
  El.prototype.getElementsByClassName = function (cls) { return queryAll(this, "." + cls); };

  function serialize(el) {
    if (el.nodeType === 3) return el._text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    var attrs = "";
    Object.keys(el._attrs).forEach(function (k) { attrs += " " + k + '="' + String(el._attrs[k]).replace(/"/g, "&quot;") + '"'; });
    if (el.id) attrs += ' id="' + el.id + '"';
    var inner = el._html != null ? el._html : serializeChildren(el);
    return "<" + el.tagName.toLowerCase() + attrs + ">" + inner + "</" + el.tagName.toLowerCase() + ">";
  }
  function serializeChildren(el) {
    return (el._children || []).map(function (c) { return c.nodeType === 3 ? c._text : serialize(c); }).join("");
  }

  // ---- tiny HTML parser (enough for the page's own templates) ----
  function parseFragment(html) {
    var root = new El("#fragment");
    var stack = [root];
    var i = 0;
    var n = html.length;
    function top() { return stack[stack.length - 1]; }
    while (i < n) {
      var lt = html.indexOf("<", i);
      if (lt < 0) { addText(html.slice(i)); break; }
      if (lt > i) addText(html.slice(i, lt));
      if (html.substr(lt, 4) === "<!--") {
        var endc = html.indexOf("-->", lt + 4);
        i = endc < 0 ? n : endc + 3;
        continue;
      }
      if (html.substr(lt, 9).toLowerCase() === "<!doctype") {
        var endd = html.indexOf(">", lt);
        i = endd < 0 ? n : endd + 1;
        continue;
      }
      if (html[lt + 1] === "/") {
        var endclose = html.indexOf(">", lt);
        if (endclose < 0) break;
        var closeName = html.slice(lt + 2, endclose).trim().toLowerCase();
        for (var s = stack.length - 1; s > 0; s--) {
          if (stack[s].tagName.toLowerCase() === closeName) { stack.length = s; break; }
        }
        i = endclose + 1;
        continue;
      }
      // opening tag: scan to the closing >, respecting quotes
      var j = lt + 1;
      var quote = null;
      for (; j < n; j++) {
        var ch = html[j];
        if (quote) { if (ch === quote) quote = null; continue; }
        if (ch === '"' || ch === "'") { quote = ch; continue; }
        if (ch === ">") break;
      }
      if (j >= n) { addText(html.slice(lt)); break; }
      var inside = html.slice(lt + 1, j);
      i = j + 1;
      var selfClose = /\/\s*$/.test(inside);
      if (selfClose) inside = inside.replace(/\/\s*$/, "");
      var m = /^\s*([^\s\/>]+)/.exec(inside);
      if (!m) continue;
      var tag = m[1];
      var el = new El(tag);
      var rest = inside.slice(m[0].length);
      var am;
      var attrRe = /([^\s=/>]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s>]+))?/g;
      while ((am = attrRe.exec(rest))) {
        var name = am[1].toLowerCase();
        var val = am[2] == null ? "" : am[2];
        if ((val[0] === '"' && val[val.length - 1] === '"') || (val[0] === "'" && val[val.length - 1] === "'")) val = val.slice(1, -1);
        el.setAttribute(name, decode(val));
      }
      top().appendChild(el);
      if (!VOID[tag.toLowerCase()] && !selfClose) stack.push(el);
    }
    return root._children;
  }
  function addText(s) {
    if (!s) return;
    var t = new TextNode(decode(s));
    var p = stackTop();
    p.appendChild(t);
  }
  function stackTop() { return arguments.callee.stack ? arguments.callee.stack[arguments.callee.stack.length - 1] : null; }
  // addText needs the same stack; redefine with closure-friendly helper
  parseFragment = (function (orig) { return orig; })(parseFragment);

  // Rewire addText to the parser's stack via a module-level current stack.
  var CURRENT_STACK = null;
  var _origParse = parseFragment;
  parseFragment = function (html) {
    var saved = CURRENT_STACK;
    CURRENT_STACK = [null];
    try { return _origParseInner(html, CURRENT_STACK); } finally { CURRENT_STACK = saved; }
  };
  function _origParseInner(html, stack) {
    var root = new El("#fragment");
    stack[0] = root;
    var i = 0, n = html.length;
    function top() { return stack[stack.length - 1]; }
    function addText2(s) { if (!s) return; var t = new TextNode(decode(s)); top().appendChild(t); }
    while (i < n) {
      var lt = html.indexOf("<", i);
      if (lt < 0) { addText2(html.slice(i)); break; }
      if (lt > i) addText2(html.slice(i, lt));
      if (html.substr(lt, 4) === "<!--") { var ec = html.indexOf("-->", lt + 4); i = ec < 0 ? n : ec + 3; continue; }
      if (html.substr(lt, 9).toLowerCase() === "<!doctype") { var ed = html.indexOf(">", lt); i = ed < 0 ? n : ed + 1; continue; }
      if (html[lt + 1] === "/") {
        var ec2 = html.indexOf(">", lt);
        if (ec2 < 0) break;
        var cn = html.slice(lt + 2, ec2).trim().toLowerCase();
        // HTML5-ish implied close: an unclosed foreign (svg/math) element is
        // popped when a closing tag for one of its ancestors arrives (the
        // tracker's sprite icons rely on the browser doing exactly this).
        while (stack.length > 1) {
          var found = -1;
          for (var s2 = stack.length - 1; s2 > 0; s2--) if (stack[s2].tagName.toLowerCase() === cn) { found = s2; break; }
          if (found > 0) { stack.length = found; break; }
          var topTag = stack[stack.length - 1].tagName.toLowerCase();
          if (topTag === "svg" || topTag === "math") { stack.pop(); continue; }
          break;
        }
        i = ec2 + 1;
        continue;
      }
      var j = lt + 1, quote = null;
      for (; j < n; j++) {
        var ch = html[j];
        if (quote) { if (ch === quote) quote = null; continue; }
        if (ch === '"' || ch === "'") { quote = ch; continue; }
        if (ch === ">") break;
      }
      if (j >= n) { addText2(html.slice(lt)); break; }
      var inside = html.slice(lt + 1, j);
      i = j + 1;
      var selfClose = /\/\s*$/.test(inside);
      if (selfClose) inside = inside.replace(/\/\s*$/, "");
      var m = /^\s*([^\s\/>]+)/.exec(inside);
      if (!m) continue;
      var tag = m[1];
      var el = new El(tag);
      var rest = inside.slice(m[0].length);
      var am, attrRe = /([^\s=/>]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s>]+))?/g;
      while ((am = attrRe.exec(rest))) {
        var name = am[1].toLowerCase();
        var val = am[2] == null ? "" : am[2];
        if ((val[0] === '"' && val[val.length - 1] === '"') || (val[0] === "'" && val[val.length - 1] === "'")) val = val.slice(1, -1);
        el.setAttribute(name, decode(val));
      }
      top().appendChild(el);
      if (!VOID[tag.toLowerCase()] && !selfClose) stack.push(el);
    }
    return root._children;
  }

  // ---- selector engine ----
  function splitGroups(sel) {
    var out = [], cur = "", q = null, depth = 0;
    for (var i = 0; i < sel.length; i++) {
      var c = sel[i];
      if (q) { cur += c; if (c === q) q = null; continue; }
      if (c === '"' || c === "'") { q = c; cur += c; continue; }
      if (c === "[") depth++;
      if (c === "]") depth--;
      if (c === "," && depth === 0) { out.push(cur); cur = ""; continue; }
      cur += c;
    }
    if (cur.trim()) out.push(cur);
    return out;
  }
  function parseCompound(s) {
    var c = {tag: null, id: null, classes: [], attrs: [], not: []};
    var i = 0;
    var m = /^([a-zA-Z0-9_-]+|\*)/.exec(s.slice(i));
    if (m) { if (m[1] !== "*") c.tag = m[1].toUpperCase(); i += m[0].length; }
    while (i < s.length) {
      var ch = s[i];
      if (ch === "#") { var mm = /^#([\w-]+)/.exec(s.slice(i)); if (!mm) break; c.id = mm[1]; i += mm[0].length; }
      else if (ch === ".") { var mc = /^\.([\w-]+)/.exec(s.slice(i)); if (!mc) break; c.classes.push(mc[1]); i += mc[0].length; }
      else if (ch === "[") {
        var ma = /^\[\s*([^\s\]=]+)\s*(?:=\s*("[^"]*"|'[^']*'|[^\]\s]+)\s*)?\]/.exec(s.slice(i));
        if (!ma) break;
        var val = ma[2];
        if (val != null && ((val[0] === '"' && val[val.length - 1] === '"') || (val[0] === "'" && val[val.length - 1] === "'"))) val = val.slice(1, -1);
        c.attrs.push([ma[1].toLowerCase(), val == null ? null : val]);
        i += ma[0].length;
      } else if (ch === ":") {
        var mn = /^:not\(\s*([^\)]+)\)/.exec(s.slice(i));
        if (mn) { c.not.push(parseCompound(mn[1])); i += mn[0].length; continue; }
        var mf = /^:first-child/.exec(s.slice(i));
        if (mf) { c.first = true; i += mf[0].length; continue; }
        var ml = /^:last-child/.exec(s.slice(i));
        if (ml) { c.last = true; i += ml[0].length; continue; }
        i++;
      } else { i++; }
    }
    return c;
  }
  function compoundMatch(el, c) {
    if (!el || el.nodeType !== 1) return false;
    if (c.tag && el.tagName !== c.tag) return false;
    if (c.id && el.id !== c.id) return false;
    for (var i = 0; i < c.classes.length; i++) if (!el._classes.has(c.classes[i])) return false;
    for (var j = 0; j < c.attrs.length; j++) {
      var a = c.attrs[j];
      var actual = a[0] === "id" ? el.id : a[0] === "class" ? el.className : el.getAttribute(a[0]);
      if (a[1] == null) { if (actual == null && !el.hasAttribute(a[0])) return false; }
      else if (String(actual) !== a[1]) return false;
    }
    for (var k = 0; k < c.not.length; k++) if (compoundMatch(el, c.not[k])) return false;
    if (c.first || c.last) {
      var p = el.parentNode;
      if (!p) return false;
      var sibs = p._children.filter(function (x) { return x.nodeType === 1; });
      if (c.first && sibs[0] !== el) return false;
      if (c.last && sibs[sibs.length - 1] !== el) return false;
    }
    return true;
  }
  function matchesSelector(el, sel) {
    var groups = splitGroups(sel);
    for (var g = 0; g < groups.length; g++) {
      var parts = [];
      var cur = "", q = null, depth = 0;
      var s = groups[g].trim();
      for (var i = 0; i < s.length; i++) {
        var ch = s[i];
        if (q) { cur += ch; if (ch === q) q = null; continue; }
        if (ch === '"' || ch === "'") { q = ch; cur += ch; continue; }
        if (ch === "[") depth++;
        if (ch === "]") depth--;
        if (depth === 0 && (ch === " " || ch === ">" || ch === "\t" || ch === "\n")) {
          if (cur) { parts.push({comb: " ", sel: cur}); cur = ""; }
          if (ch === ">") parts.push({comb: ">", sel: null});
          continue;
        }
        cur += ch;
      }
      if (cur) parts.push({comb: " ", sel: cur});
      // collapse: each part's comb describes relation to previous real part
      var seq = [];
      for (var p = 0; p < parts.length; p++) {
        if (parts[p].sel == null) { if (seq.length) seq[seq.length - 1].rel = ">"; continue; }
        seq.push({sel: parts[p].sel, rel: p === 0 ? null : (parts[p - 1].sel == null ? ">" : " ")});
      }
      if (!seq.length) continue;
      var node = el;
      var idx = seq.length - 1;
      if (!compoundMatch(node, parseCompound(seq[idx].sel))) continue;
      var ok = true;
      for (var k = idx; k > 0; k--) {
        var rel = seq[k].rel;
        if (rel === ">") {
          node = node.parentNode;
          if (!node || !compoundMatch(node, parseCompound(seq[k - 1].sel))) { ok = false; break; }
        } else {
          node = node.parentNode;
          while (node && node.nodeType === 1 && !compoundMatch(node, parseCompound(seq[k - 1].sel))) node = node.parentNode;
          if (!node || node.nodeType !== 1) { ok = false; break; }
        }
      }
      if (ok) return true;
    }
    return false;
  }
  function queryAll(root, sel) {
    var out = [];
    (function walk(node) {
      var kids = node._children || [];
      for (var i = 0; i < kids.length; i++) {
        var c = kids[i];
        if (c.nodeType === 1) {
          if (matchesSelector(c, sel)) out.push(c);
          walk(c);
        }
      }
    })(root);
    return out;
  }

  // ---- document ----
  var idRegistry = {};
  var docEl = new El("html");
  var headEl = new El("head");
  var bodyEl = new El("body");
  docEl.appendChild(headEl);
  docEl.appendChild(bodyEl);
  var document = {
    nodeType: 9,
    documentElement: docEl,
    head: headEl,
    body: bodyEl,
    readyState: "complete",
    title: "",
    activeElement: bodyEl,
    createElement: function (tag) { return new El(tag); },
    createElementNS: function (ns, tag) { return new El(tag); },
    createTextNode: function (t) { return new TextNode(t); },
    createDocumentFragment: function () { return new El("#fragment"); },
    createComment: function (t) { return new TextNode(""); },
    getElementById: function (id) { return idRegistry[id] || null; },
    querySelector: function (sel) { return queryAll(docEl, sel)[0] || null; },
    querySelectorAll: function (sel) { return queryAll(docEl, sel); },
    getElementsByTagName: function (tag) {
      tag = String(tag).toUpperCase();
      return queryAll(docEl, "*").filter(function (e) { return tag === "*" || e.tagName === tag; });
    },
    getElementsByClassName: function (cls) { return queryAll(docEl, "." + cls); },
    addEventListener: function (t, fn) { (this._listeners = this._listeners || {}); (this._listeners[t] = this._listeners[t] || []).push(fn); },
    removeEventListener: function () {},
    dispatchEvent: function (ev) { var a = ((this._listeners || {})[ev.type] || []).slice(); for (var i = 0; i < a.length; i++) a[i].call(this, ev); return true; },
    hasFocus: function () { return true; },
    execCommand: function () { return false; },
    createRange: function () { return {selectNodeContents: function () {}, collapse: function () {}, cloneRange: function () { return this; }}; },
    createEvent: function () { return {initEvent: function (t) { this.type = t; }}; }
  };
  G.document = document;
  G.Node = El;
  G.HTMLElement = El;
  G.Element = El;
  G.Text = TextNode;
  G.DocumentFragment = El;

  // ids present in the static index.html body are created up-front so the
  // classic renderer's getElementById() lookups resolve.
  var staticBody = G.__STATIC_BODY__ || "";
  if (staticBody) {
    var sbKids = parseFragment(staticBody).slice();
    for (var sbi = 0; sbi < sbKids.length; sbi++) bodyEl.appendChild(sbKids[sbi]);
  }
  var staticIds = (G.__STATIC_IDS__ || []);
  staticIds.forEach(function (id) {
    if (idRegistry[id]) return;
    var e = new El("div");
    e.id = id;
    bodyEl.appendChild(e);
  });

  var store = {};
  G.localStorage = {
    getItem: function (k) { return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null; },
    setItem: function (k, v) { store[k] = String(v); },
    removeItem: function (k) { delete store[k]; },
    clear: function () { store = {}; },
    key: function (i) { return Object.keys(store)[i] || null; },
    get length() { return Object.keys(store).length; }
  };
  G.sessionStorage = G.localStorage;
  function put(k, v) { try { Object.defineProperty(G, k, {value: v, writable: true, configurable: true}); } catch (e) { try { G[k] = v; } catch (e2) {} } }
  put("navigator", {userAgent: "node", clipboard: {writeText: function () { return Promise.resolve(); }}, platform: "node"});
  G.location = {href: "http://localhost/", search: "", pathname: "/", host: "localhost", hostname: "localhost", origin: "http://localhost", protocol: "http:"};
  G.history = {pushState: function () {}, replaceState: function () {}};
  G.matchMedia = function (q) {
    var dark = !!G.__DARK__ && /dark/i.test(String(q));
    return {matches: dark, media: String(q), addEventListener: function () {}, removeEventListener: function () {}, addListener: function () {}, removeListener: function () {}};
  };
  G.getComputedStyle = function () { return {getPropertyValue: function () { return ""; }}; };
  G.getSelection = function () { return {toString: function () { return ""; }, removeAllRanges: function () {}, addRange: function () {}}; };
  G.requestAnimationFrame = function () { return 0; };
  G.cancelAnimationFrame = function () {};
  G.requestIdleCallback = function (fn) { return 0; };
  G.setTimeout = function () { return 0; };
  G.clearTimeout = function () {};
  G.setInterval = function () { return 0; };
  G.clearInterval = function () {};
  G.queueMicrotask = function (fn) { Promise.resolve().then(fn); };
  // Never resolve: the page's boot poll must not race the driver's explicit
  // render calls (and a pending fetch cannot produce a rejection).
  G.fetch = function () { return new Promise(function () {}); };
  G.open = function () { return null; };
  G.alert = function () {};
  G.scrollTo = function () {};
  G.scroll = function () {};
  G.addEventListener = function () {};
  G.removeEventListener = function () {};
  G.dispatchEvent = function () { return true; };
  G.CSS = {escape: function (s) { return String(s); }};
  G.CustomEvent = function (type, opts) { this.type = type; this.detail = opts && opts.detail; this.bubbles = !!(opts && opts.bubbles); };
  G.Event = function (type, opts) { this.type = type; this.bubbles = !!(opts && opts.bubbles); this.cancelable = !!(opts && opts.cancelable); };
  G.CustomEvent.prototype.preventDefault = G.Event.prototype.preventDefault = function () { this.defaultPrevented = true; };
  G.CustomEvent.prototype.stopPropagation = G.Event.prototype.stopPropagation = function () { this.cancelBubble = true; };
  G.MutationObserver = function () { return {observe: function () {}, disconnect: function () {}, takeRecords: function () { return []; }}; };
  G.ResizeObserver = function () { return {observe: function () {}, disconnect: function () {}, unobserve: function () {}}; };
  G.IntersectionObserver = function () { return {observe: function () {}, disconnect: function () {}, unobserve: function () {}}; };
  G.EventSource = function () { this.close = function () {}; this.addEventListener = function () {}; };
  G.Image = function () { return new El("img"); };
  G.DOMParser = function () { return {parseFromString: function (s) { var d = new El("html"); var kids = parseFragment(s); kids.forEach(function (k) { d.appendChild(k); }); return d; }}; };
  G.XMLHttpRequest = function () { return {open: function () {}, send: function () {}, setRequestHeader: function () {}, addEventListener: function () {}}; };
  G.URLSearchParams = G.URLSearchParams || function () { this.get = function () { return null; }; this.set = function () {}; this.toString = function () { return ""; }; };
  G.console = G.console || console;
})();
