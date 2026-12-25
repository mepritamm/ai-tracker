(function(){
  // Shared UI namespace. This file only DEFINES window.UI at load: no DOM
  // writes, no listeners, no reads of app.js globals. Theme/palette are the
  // S2 slice; DOM helpers and primitives land in S3, the view switcher in S4.
  var themeApi = {
    _readKey: function(key){
      var value = null;
      try {
        if (window.localStorage && typeof window.localStorage.getItem === "function") {
          value = window.localStorage.getItem(key);
        }
      } catch (e) {}
      if (value === null || value === undefined || value === "") {
        try { value = window.localStorage ? window.localStorage[key] : null; } catch (e2) { value = null; }
      }
      return (value === null || value === undefined || value === "") ? null : String(value);
    },
    _writeKey: function(key, value){
      try {
        if (window.localStorage && typeof window.localStorage.setItem === "function") {
          window.localStorage.setItem(key, value);
        } else if (window.localStorage) {
          window.localStorage[key] = value;
        }
      } catch (e) {}
    },
    _osDark: function(){
      try {
        return !!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
      } catch (e) { return false; }
    },
    _installMedia: function(){
      if (this._mediaReady) return;
      this._mediaReady = true;
      try {
        if (!window.matchMedia) return;
        var mql = window.matchMedia("(prefers-color-scheme: dark)");
        var self = this;
        var onChange = function(){ if (self.current() === "auto") self.apply("auto"); };
        if (mql.addEventListener) mql.addEventListener("change", onChange);
        else if (mql.addListener) mql.addListener(onChange);
      } catch (e) {}
    },
    current: function(){
      var pref = this._readKey("tracker.theme");
      if (pref === "light" || pref === "dark" || pref === "auto") return pref;
      var legacy = this._readKey("theme");
      if (legacy === "light" || legacy === "dark") return legacy;
      return "auto";
    },
    resolved: function(){
      var pref = this.current();
      if (pref === "light" || pref === "dark") return pref;
      return this._osDark() ? "dark" : "light";
    },
    apply: function(mode, source){
      if (mode !== "light" && mode !== "dark" && mode !== "auto") mode = "auto";
      var resolved = mode === "auto" ? (this._osDark() ? "dark" : "light") : mode;
      var doc = window.document;
      if (doc && doc.documentElement) {
        var root = doc.documentElement;
        if (root.setAttribute) root.setAttribute("data-theme", resolved);
      }
      if (doc) {
        var meta = null;
        if (doc.getElementById) meta = doc.getElementById("themecolor");
        if (!meta && doc.querySelector) meta = doc.querySelector("meta#themecolor");
        if (meta) {
          var page = "";
          try {
            if (window.getComputedStyle && doc.documentElement) {
              page = window.getComputedStyle(doc.documentElement).getPropertyValue("--surface-page").trim();
            }
          } catch (e) {}
          if (page) meta.content = page;
        }
      }
      this._writeKey("tracker.theme", mode);
      this._installMedia();
      if (doc && doc.dispatchEvent) {
        var detail = { theme: resolved };
        if (source) detail.source = source;
        try {
          if (typeof CustomEvent !== "undefined") {
            document.dispatchEvent(new CustomEvent("themechange", { detail: detail }));
          }
        } catch (e) {}
      }
    }
  };

  // Resolve a semantic token to a concrete colour for SVG/mermaid/canvas
  // callers, which need a value rather than a stylesheet rule. The token
  // stays the source of truth; the var() fallback keeps non-browser callers
  // (tests, SSR) honest.
  function _tokenValue(name){
    try {
      if (typeof getComputedStyle === "function") {
        var root = (typeof document !== "undefined" && document.documentElement) || null;
        if (root) {
          var val = getComputedStyle(root).getPropertyValue(name);
          if (val && val.trim()) return val.trim();
        }
      }
    } catch (e) {}
    return "var(" + name + ")";
  }
  function _paletteSeries(){
    var out = [];
    for (var i = 1; i <= 8; i++) out.push(_tokenValue("--series-" + i));
    out.push(_tokenValue("--series-other"));
    return out;
  }

  var paletteApi = {
    apply: function(id){
      var known = false;
      for (var i = 0; i < paletteApi.palettes.length; i++) {
        if (paletteApi.palettes[i].id === id) known = true;
      }
      if (!known) id = "tracker";
      var doc = window.document;
      if (doc && doc.documentElement) {
        if (id === "tracker") {
          if (doc.documentElement.removeAttribute) doc.documentElement.removeAttribute("data-palette");
        } else if (doc.documentElement.setAttribute) {
          doc.documentElement.setAttribute("data-palette", id);
        }
      }
      try {
        if (window.localStorage && typeof window.localStorage.setItem === "function") {
          window.localStorage.setItem("tracker.palette", id);
        } else if (window.localStorage) {
          window.localStorage["tracker.palette"] = id;
        }
      } catch (e) {}
    },
    current: function(){
      var id = null;
      try {
        if (window.localStorage && typeof window.localStorage.getItem === "function") {
          id = window.localStorage.getItem("tracker.palette");
        } else if (window.localStorage) {
          id = window.localStorage["tracker.palette"];
        }
      } catch (e) {}
      return id || "tracker";
    },
    series: _paletteSeries,
    palettes: [
      { id: "tracker", name: "Tracker", modes: ["light", "dark"] },
      { id: "classic", name: "Classic", modes: ["light", "dark"] }
    ]
  };

  var uiApi = (function(){
    // ---- S3: DOM helpers + primitives -------------------------------------
    // Everything in this section only DEFINES builders. It performs no DOM
    // writes, installs no listeners and reads no app.js global at load; the
    // modal key router, tooltip host, toast host and popover listeners all
    // install lazily on first use.

    function doc(){
      if (typeof window !== "undefined" && window.document) return window.document;
      if (typeof document !== "undefined") return document;
      return null;
    }

    function setAttr(el, name, value){
      if (value === undefined || value === null || value === false) return;
      if (value === true) value = "";
      try { el.setAttribute(name, String(value)); } catch (e) {}
    }

    function cx(parts){
      var out = [], seen = {};
      function add(part){
        if (part === undefined || part === null || part === false || part === true) return;
        if (Array.isArray(part)) { part.forEach(add); return; }
        if (typeof part === "object") {
          Object.keys(part).forEach(function(key){ if (part[key]) add(key); });
          return;
        }
        String(part).split(/\s+/).forEach(function(cls){
          if (!cls || seen[cls]) return;
          seen[cls] = true;
          out.push(cls);
        });
      }
      for (var i = 0; i < arguments.length; i++) add(arguments[i]);
      return out.join(" ");
    }

    function esc(value){
      return String(value).replace(/[&<>"']/g, function(c){
        return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
      });
    }

    function appendKids(el, kids){
      kids.forEach(function(child){
        if (child === undefined || child === null || child === false || child === true) return;
        if (Array.isArray(child)) { appendKids(el, child); return; }
        if (typeof child === "string" || typeof child === "number") {
          var text = String(child), d = doc();
          if (d && d.createTextNode) el.appendChild(d.createTextNode(text));
          else {
            var span = d.createElement("span");
            span.textContent = text;
            el.appendChild(span);
          }
          return;
        }
        if (child && (child.nodeType || child.tagName || child.appendChild)) el.appendChild(child);
      });
    }

    function h(tag, attrs){
      var d = doc();
      var el = d.createElement(tag);
      attrs = attrs || {};
      Object.keys(attrs).forEach(function(key){
        var value = attrs[key];
        if (value === undefined || value === null || value === false) return;
        if (key === "class" || key === "className") {
          var cls = cx(value);
          if (cls) {
            try { el.setAttribute("class", cls); } catch (e) {}
            try { el.className = cls; } catch (e2) {}
          }
          return;
        }
        if (key === "style") {
          if (typeof value === "string") {
            try { el.setAttribute("style", value); } catch (e3) {}
            if (el.style) el.style.cssText = value;
          } else if (typeof value === "object") {
            Object.keys(value).forEach(function(sk){
              var sv = value[sk];
              if (sk.indexOf("--") === 0) {
                if (el.style && el.style.setProperty) el.style.setProperty(sk, sv);
              } else if (el.style) {
                el.style[sk] = sv;
              }
            });
          }
          return;
        }
        if (key === "dataset" && typeof value === "object") {
          Object.keys(value).forEach(function(dk){
            setAttr(el, "data-" + dk, value[dk]);
            if (el.dataset) el.dataset[dk] = value[dk];
          });
          return;
        }
        if (key === "text") { el.textContent = String(value); return; }
        if (key === "html") { el.innerHTML = String(value); return; }
        if (key.slice(0, 2) === "on" && typeof value === "function") {
          try { el.addEventListener(key.slice(2).toLowerCase(), value); } catch (e4) {}
          return;
        }
        setAttr(el, key, value);
      });
      appendKids(el, Array.prototype.slice.call(arguments, 2));
      return el;
    }

    var warnedVariant = {};
    function warnVariant(name, key, value){
      var id = name + "." + key;
      if (warnedVariant[id]) return;
      warnedVariant[id] = true;
      try {
        if (typeof console !== "undefined" && console.warn) {
          console.warn("UI." + name + ": unknown " + key + " " + JSON.stringify(value) + "; using the default");
        }
      } catch (e) {}
    }

    function variants(name, opts){
      var api = uiApi[name];
      var map = (api && api.variants) || {};
      var defaults = (api && api.defaults) || {};
      opts = opts || {};
      var out = {};
      Object.keys(map).forEach(function(key){
        var allowed = map[key] || [];
        var value = opts[key];
        if (value === undefined || value === null || value === "") value = defaults[key];
        if (allowed.length && allowed.indexOf(value) < 0) {
          warnVariant(name, key, value);
          value = defaults[key];
        }
        if (value !== undefined) out["data-" + key] = value;
      });
      return out;
    }

    // ---- icons ------------------------------------------------------------
    // The sprite/glyph registry stays in app.js (it is server policy and the
    // classic icon switch rewrites it in place). UI.icon wraps the existing
    // icoChar() renderer, so the emoji/text/SVG choice and its markup stay
    // byte-identical; with no page registry it falls back to the SVG sprite.
    // Known sprite names, read once from the page's own <symbol id="i-*"> set.
    // null = not looked yet; false = no sprite in this document (headless
    // harness), where names stay permissive; object = the real registry.
    var _iconNames = null;
    function knownIcon(name){
      if (!name) return false;
      if (_iconNames === null) {
        _iconNames = false;
        try {
          var syms = (typeof document !== "undefined" && document.querySelectorAll)
            ? document.querySelectorAll('symbol') : [];
          if (syms && syms.length) {
            for (var i = 0; i < syms.length; i++) {
              var id = syms[i].getAttribute ? syms[i].getAttribute("id") : syms[i].id;
              if (id && id.indexOf("i-") === 0) {
                if (_iconNames === false) _iconNames = {};
                _iconNames[id.slice(2)] = 1;
              }
            }
          }
        } catch (e) { _iconNames = false; }
      }
      return _iconNames === false || !!_iconNames[name];
    }
    function iconHTML(name, cls){
      var glyph = null;
      var nm = (name === null || name === undefined) ? "" : String(name);
      if (!nm) return "";
      try {
        if (typeof window !== "undefined" && typeof window.icoChar === "function") {
          glyph = window.icoChar(nm);
        }
      } catch (e) {}
      var c = cls ? " " + cls : "";
      if (!glyph && !knownIcon(nm)) return "";
      return glyph
        ? '<span class="ico ico-glyph' + c + '" aria-hidden="true">' + esc(glyph) + '</span>'
        : '<svg class="ico' + c + '" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><use href="#i-' + nm + '"/></svg>';
    }

    function icon(name, opts){
      opts = opts || {};
      var attrs = { class: cx("ui-icon", opts.class) };
      var v = variants("icon", { size: opts.size });
      Object.keys(v).forEach(function(k){ attrs[k] = v[k]; });
      var el = h("span", attrs);
      el.innerHTML = iconHTML(name, opts.cls || "");
      return el;
    }
    icon.variants = { size: ["sm", "md", "lg"] };
    icon.defaults = { size: "md" };
    icon.html = iconHTML;

    // ---- chip / badge / filter chip ---------------------------------------
    function chip(text, opts){
      opts = opts || {};
      var v = variants("chip", { kind: opts.kind, tone: opts.tone });
      var isFilter = v["data-kind"] === "filter";
      var attrs = { class: cx("ui-chip", opts.class) };
      Object.keys(v).forEach(function(k){ attrs[k] = v[k]; });
      if (opts.state) attrs["data-state"] = opts.state;
      if (opts.title) attrs.title = opts.title;
      if (opts.pressed !== undefined) attrs["aria-pressed"] = opts.pressed ? "true" : "false";
      if (isFilter) attrs.type = "button";
      if (opts.onClick) attrs.onclick = opts.onClick;
      var kids = [];
      if (opts.icon) kids.push(icon(opts.icon, { size: "sm" }));
      if (text !== undefined && text !== null && text !== "") kids.push(String(text));
      return h(isFilter ? "button" : "span", attrs, kids);
    }
    chip.variants = {
      kind: ["badge", "filter"],
      tone: ["state", "agent", "model", "count", "meta", "scope", "unread"]
    };
    chip.defaults = { kind: "badge", tone: "meta" };

    function dot(state, opts){
      opts = opts || {};
      return h("span", {
        class: cx("ui-dot", opts.class),
        "data-state": state || "idle",
        "data-pulse": opts.pulse ? "true" : "false"
      });
    }
    dot.variants = { pulse: ["true", "false"] };
    dot.defaults = { pulse: "false" };

    function loader(kind, opts){
      if (kind && typeof kind === "object") { opts = kind; kind = opts.kind; }
      opts = opts || {};
      var v = variants("loader", { kind: kind, static: opts.static === undefined ? undefined : String(!!opts.static) });
      var attrs = { class: cx("ui-loader", opts.class) };
      Object.keys(v).forEach(function(k){ attrs[k] = v[k]; });
      attrs["data-state"] = opts.state || loader.defaults.state;
      var inner = h("span", { class: attrs["data-kind"] === "ring" ? "ui-loader__ring" : "ui-loader__line" });
      return h("span", attrs, inner);
    }
    loader.variants = { kind: ["line", "ring"], static: ["true", "false"] };
    loader.defaults = { kind: "line", state: "working", static: "false" };

    function button(label, opts){
      opts = opts || {};
      var v = variants("button", { kind: opts.kind, size: opts.size });
      var attrs = { class: cx("ui-btn", "ui-button", opts.class), type: "button" };
      Object.keys(v).forEach(function(k){ attrs[k] = v[k]; });
      if (opts.pressed !== undefined) attrs["aria-pressed"] = opts.pressed ? "true" : "false";
      if (opts.title) attrs.title = opts.title;
      if (opts.onClick) attrs.onclick = opts.onClick;
      var kids = [];
      if (opts.icon) kids.push(icon(opts.icon, { size: opts.size === "sm" ? "sm" : "md" }));
      if (label !== undefined && label !== null && label !== "") {
        kids.push(h("span", { class: "ui-btn__label" }, String(label)));
      }
      return h("button", attrs, kids);
    }
    button.variants = { kind: ["solid", "outline", "ghost", "icon", "danger"], size: ["sm", "md"] };
    button.defaults = { kind: "outline", size: "md" };

    // ---- tooltip ----------------------------------------------------------
    var tooltipHost = null;
    function tooltipEl(){
      if (tooltipHost) return tooltipHost;
      var d = doc();
      tooltipHost = h("div", { class: "ui-tooltip", "data-state": "closed", role: "tooltip" });
      if (d && d.body && d.body.appendChild) d.body.appendChild(tooltipHost);
      return tooltipHost;
    }

    function tooltip(el, text, opts){
      if (!el) return;
      opts = opts || {};
      var placement = opts.placement || "top";
      var delay = opts.delay === undefined ? 300 : opts.delay;
      var timer = null;
      try {
        var native = el.getAttribute ? el.getAttribute("title") : null;
        if (native) {
          el.setAttribute("data-ui-title", native);
          el.removeAttribute("title");
        }
      } catch (e) {}
      function place(){
        var host = tooltipEl();
        host.textContent = text === undefined || text === null ? "" : String(text);
        host.setAttribute("data-placement", placement);
        var rect = null;
        try { rect = el.getBoundingClientRect ? el.getBoundingClientRect() : null; } catch (e2) {}
        var left = rect ? rect.left : 0, top = rect ? rect.top : 0;
        if (placement === "bottom") top = rect ? rect.bottom + 6 : 0;
        else if (placement === "left") { left = rect ? rect.left - 6 : 0; top = rect ? rect.top : 0; }
        else if (placement === "right") { left = rect ? rect.right + 6 : 0; top = rect ? rect.top : 0; }
        else top = rect ? rect.top - 6 : 0;
        host.style.left = left + "px";
        host.style.top = top + "px";
        host.setAttribute("data-state", "open");
      }
      function show(){
        if (timer) clearTimeout(timer);
        if (delay > 0) timer = setTimeout(place, delay);
        else place();
      }
      function hide(){
        if (timer) { clearTimeout(timer); timer = null; }
        var host = tooltipEl();
        host.setAttribute("data-state", "closed");
      }
      try {
        el.addEventListener("mouseenter", show);
        el.addEventListener("mouseleave", hide);
        el.addEventListener("focus", show);
        el.addEventListener("blur", hide);
      } catch (e3) {}
    }

    // ---- segmented control ------------------------------------------------
    function seg(items, opts){
      opts = opts || {};
      items = items || [];
      var v = variants("seg", { size: opts.size, role: opts.role });
      var role = v["data-role"] || "toggle";
      var attrs = { class: cx("ui-seg", opts.class), role: role === "tabs" ? "tablist" : "group" };
      Object.keys(v).forEach(function(k){ attrs[k] = v[k]; });
      var buttons = [];
      var root = h("div", attrs);
      items.forEach(function(item, index){
        var value = item && typeof item === "object" ? item.value : item;
        var label = item && typeof item === "object" ? (item.label === undefined ? item.value : item.label) : item;
        var selected = opts.value !== undefined ? opts.value === value : index === 0;
        var btn = h("button", {
          type: "button",
          class: "ui-seg__item",
          "data-value": value,
          "aria-pressed": role === "tabs" ? null : (selected ? "true" : "false"),
          "aria-selected": role === "tabs" ? (selected ? "true" : "false") : null,
          tabindex: selected ? "0" : "-1"
        });
        if (item && item.icon) btn.appendChild(icon(item.icon, { size: "sm" }));
        if (label !== undefined && label !== null) btn.appendChild(h("span", { class: "ui-seg__label" }, String(label)));
        btn.addEventListener("click", function(){
          select(index, true);
        });
        btn.addEventListener("keydown", function(e){
          var key = e && e.key;
          var to = -1;
          if (key === "ArrowRight" || key === "ArrowDown") to = (index + 1) % buttons.length;
          else if (key === "ArrowLeft" || key === "ArrowUp") to = (index - 1 + buttons.length) % buttons.length;
          else if (key === "Home") to = 0;
          else if (key === "End") to = buttons.length - 1;
          if (to < 0) return;
          if (e.preventDefault) e.preventDefault();
          if (buttons[to] && buttons[to].focus) buttons[to].focus();
          if (role === "tabs") select(to, true);
        });
        buttons.push(btn);
        root.appendChild(btn);
      });
      function select(index, fire){
        buttons.forEach(function(b, i){
          var on = i === index;
          b.setAttribute("tabindex", on ? "0" : "-1");
          if (role === "tabs") b.setAttribute("aria-selected", on ? "true" : "false");
          else b.setAttribute("aria-pressed", on ? "true" : "false");
        });
        if (fire && typeof opts.onChange === "function") {
          var item = items[index];
          var value = item && typeof item === "object" ? item.value : item;
          opts.onChange(value, item);
        }
      }
      return root;
    }
    seg.variants = { size: ["sm", "md"], role: ["tabs", "toggle"] };
    seg.defaults = { size: "md", role: "toggle" };

    // ---- input ------------------------------------------------------------
    function input(opts){
      opts = opts || {};
      var v = variants("input", { kind: opts.kind });
      var kind = v["data-kind"] || "text";
      var tag = kind === "area" ? "textarea" : "input";
      var attrs = { class: cx("ui-input", opts.class) };
      Object.keys(v).forEach(function(k){ attrs[k] = v[k]; });
      if (tag === "input") attrs.type = kind === "search" ? "search" : "text";
      if (opts.value !== undefined) attrs.value = opts.value;
      if (opts.placeholder) attrs.placeholder = opts.placeholder;
      if (opts.ariaLabel) attrs["aria-label"] = opts.ariaLabel;
      if (typeof opts.onInput === "function") {
        attrs.oninput = function(e){ opts.onInput(e && e.target ? e.target.value : "", e); };
      }
      var el = h(tag, attrs);
      if (opts.value !== undefined) {
        try { el.value = opts.value; } catch (e) {}
      }
      return el;
    }
    input.variants = { kind: ["text", "search", "area"] };
    input.defaults = { kind: "text" };

    // ---- modal stack ------------------------------------------------------
    // One document keydown router. It leaves a focused terminal alone (the
    // ext_vt.js:1336 rule) and closes only the front layer.
    var ESC_KEY = "Escape";
    var modalStack = [];
    var modalKeysInstalled = false;
    var scrollLock = { active: false, previous: "" };

    function modalTop(){ return modalStack.length ? modalStack[modalStack.length - 1] : null; }

    function syncScrollLock(){
      var d = doc();
      if (!d || !d.body || !d.body.style) return;
      if (modalStack.length) {
        if (!scrollLock.active) {
          scrollLock.previous = d.body.style.overflow || "";
          scrollLock.active = true;
        }
        d.body.style.overflow = "hidden";
      } else if (scrollLock.active) {
        d.body.style.overflow = scrollLock.previous;
        scrollLock.active = false;
      }
    }

    function terminalHasFocus(){
      var d = doc();
      var active = d && d.activeElement;
      if (!active || !active.closest) return false;
      try { return !!active.closest(".xterm, .vttermwrap, [data-own-escape]"); } catch (e) { return false; }
    }

    function trapTab(e, layer){
      if (!layer || !layer.el || !layer.el.querySelectorAll) return;
      var nodes = [];
      try {
        nodes = Array.prototype.slice.call(layer.el.querySelectorAll(
          'a[href], button, input, textarea, select, [tabindex]:not([tabindex="-1"])'
        ));
      } catch (err) { nodes = []; }
      if (!nodes.length) {
        if (e.preventDefault) e.preventDefault();
        if (layer.el.focus) layer.el.focus();
        return;
      }
      var first = nodes[0], last = nodes[nodes.length - 1];
      var active = doc() && doc().activeElement;
      if (e.shiftKey && active === first) {
        if (e.preventDefault) e.preventDefault();
        if (last.focus) last.focus();
      } else if (!e.shiftKey && active === last) {
        if (e.preventDefault) e.preventDefault();
        if (first.focus) first.focus();
      }
    }

    function installModalKeys(){
      if (modalKeysInstalled) return;
      var d = doc();
      if (!d || !d.addEventListener) return;
      modalKeysInstalled = true;
      d.addEventListener("keydown", function(e){
        if (!e) return;
        var top = modalTop();
        if (!top) return;
        if (e.key === "Tab") { trapTab(e, top); return; }
        if (e.key !== ESC_KEY && e.keyCode !== 27) return;
        if (terminalHasFocus()) return;
        if (e.preventDefault) e.preventDefault();
        top.close();
      });
    }

    function restackModals(){
      modalStack.forEach(function(layer, index){
        var z = "calc(var(--z-modal) + " + (index + 1) + ")";
        if (layer.scrim && layer.scrim.style) layer.scrim.style.zIndex = z;
        if (layer.el && layer.el.style) layer.el.style.zIndex = z;
      });
    }

    function removeNode(node){
      if (node && node.parentNode && node.parentNode.removeChild) node.parentNode.removeChild(node);
    }

    function restoreFocus(layer){
      var target = layer && layer.previousFocus;
      if (target && target.focus) {
        try { target.focus(); } catch (e) {}
      }
    }

    function closeLayer(layer){
      var index = modalStack.indexOf(layer);
      if (index < 0) return;
      modalStack.splice(index, 1);
      if (layer.adopted) {
        if (layer.scrim && layer.scrim.classList && layer.scrim.classList.remove) layer.scrim.classList.remove("ui-scrim");
        if (layer.root) {
          if (layer.previousHidden !== undefined) layer.root.hidden = layer.previousHidden;
          if (layer.root.style && layer.previousDisplay !== undefined) layer.root.style.display = layer.previousDisplay;
        }
      } else {
        removeNode(layer.scrim);
        removeNode(layer.el);
      }
      restackModals();
      syncScrollLock();
      restoreFocus(layer);
      if (typeof layer.onClose === "function") {
        try { layer.onClose(); } catch (e) {}
      }
    }

    function raiseLayer(layer){
      var index = modalStack.indexOf(layer);
      if (index < 0) return;
      modalStack.splice(index, 1);
      modalStack.push(layer);
      restackModals();
      if (layer.el && layer.el.focus) {
        try { layer.el.focus(); } catch (e) {}
      }
    }

    function scrimClicked(layer){
      if (modalTop() === layer) layer.close();
      else layer.raise();
    }

    function openModal(opts){
      opts = opts || {};
      installModalKeys();
      var d = doc();
      var size = opts.size || "md";
      var layer = {
        onClose: opts.onClose,
        previousFocus: d && d.activeElement,
        adopted: false
      };
      if (opts.adopt) {
        var root = opts.adopt;
        var inner = null;
        try { inner = root.querySelector ? root.querySelector(".modal") : null; } catch (e) {}
        layer.adopted = true;
        layer.root = root;
        layer.scrim = root;
        layer.el = inner || root;
        layer.previousHidden = root.hidden;
        layer.previousDisplay = root.style ? root.style.display : undefined;
        if (root.classList && root.classList.add) root.classList.add("ui-scrim");
        setAttr(layer.el, "data-size", size);
        setAttr(layer.el, "role", "dialog");
        setAttr(layer.el, "aria-modal", "true");
        root.hidden = false;
        if (root.style) {
          var isOverlay = root.classList && root.classList.contains && root.classList.contains("overlay");
          root.style.display = isOverlay ? "flex" : "";
        }
        if (root.addEventListener) {
          root.addEventListener("click", function(e){ if (!e || e.target === root) scrimClicked(layer); });
        }
      } else {
        var scrim = h("div", { class: "ui-scrim" });
        var modal = h("div", {
          class: "ui-modal",
          "data-size": size,
          role: "dialog",
          "aria-modal": "true",
          tabindex: "-1"
        });
        if (opts.title) {
          modal.appendChild(h("div", { class: "ui-modal__head" },
            h("span", { class: "ui-modal__title" }, String(opts.title))));
        }
        var body = h("div", { class: "ui-modal__body" });
        if (opts.body !== undefined && opts.body !== null) appendKids(body, [opts.body]);
        modal.appendChild(body);
        if (opts.actions && opts.actions.length) {
          var foot = h("div", { class: "ui-modal__foot" });
          opts.actions.forEach(function(action){
            if (!action) return;
            if (action.nodeType) { foot.appendChild(action); return; }
            foot.appendChild(button(action.label || "", {
              kind: action.kind || "outline",
              size: "sm",
              onClick: function(){
                if (typeof action.onClick === "function") action.onClick(layer);
                if (action.close !== false) layer.close();
              }
            }));
          });
          modal.appendChild(foot);
        }
        if (d && d.body && d.body.appendChild) {
          d.body.appendChild(scrim);
          d.body.appendChild(modal);
        }
        layer.scrim = scrim;
        layer.el = modal;
        scrim.addEventListener("click", function(){ scrimClicked(layer); });
      }
      layer.close = function(){ closeLayer(layer); };
      layer.raise = function(){ raiseLayer(layer); };
      modalStack.push(layer);
      restackModals();
      syncScrollLock();
      if (layer.el && layer.el.focus) {
        try { layer.el.focus(); } catch (e2) {}
      }
      return layer;
    }

    var modals = {
      open: openModal,
      front: function(){ return modalTop(); },
      closeAll: function(){
        modalStack.slice().forEach(function(layer){ layer.close(); });
        modalStack.length = 0;
        syncScrollLock();
      }
    };

    // ---- popover ----------------------------------------------------------
    var openPopovers = [];
    var popoverListenerInstalled = false;

    function installPopoverKeys(){
      if (popoverListenerInstalled) return;
      var d = doc();
      if (!d || !d.addEventListener) return;
      popoverListenerInstalled = true;
      d.addEventListener("click", function(e){
        var target = e && e.target;
        openPopovers.slice().forEach(function(pop){
          var inside = false;
          try {
            inside = (pop.el && pop.el.contains && pop.el.contains(target)) ||
                     (pop.anchor && pop.anchor.contains && pop.anchor.contains(target));
          } catch (err) { inside = false; }
          if (!inside) pop.close();
        });
      });
    }

    function popover(anchor, content, opts){
      opts = opts || {};
      var placement = opts.placement || "bottom";
      var el = h("div", { class: cx("ui-popover", opts.class), "data-placement": placement });
      if (content !== undefined && content !== null) appendKids(el, [content]);
      var d = doc();
      if (d && d.body && d.body.appendChild) d.body.appendChild(el);
      var rect = null;
      try { rect = anchor && anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : null; } catch (e) {}
      el.style.left = ((rect ? rect.left : 0)) + "px";
      el.style.top = ((rect ? (placement === "top" ? rect.top - 6 : rect.bottom + 6) : 0)) + "px";
      var pop = {
        el: el,
        anchor: anchor,
        close: function(){
          var i = openPopovers.indexOf(pop);
          if (i >= 0) openPopovers.splice(i, 1);
          removeNode(el);
        }
      };
      openPopovers.push(pop);
      installPopoverKeys();
      return pop;
    }

    // ---- toast ------------------------------------------------------------
    var toastHost = null;
    function toasts(){
      var d = doc();
      var existing = null;
      try { existing = d && d.getElementById ? d.getElementById("toasts") : null; } catch (e) {}
      if (existing) {
        setAttr(existing, "aria-live", "polite");
        return existing;
      }
      if (toastHost) return toastHost;
      toastHost = h("div", { class: "ui-toasts", "aria-live": "polite" });
      if (d && d.body && d.body.appendChild) d.body.appendChild(toastHost);
      return toastHost;
    }

    function toast(msg, opts){
      opts = opts || {};
      var kind = opts.kind || "info";
      var host = toasts();
      var el = h("div", { class: "ui-toast", "data-kind": kind, "data-state": "open", role: "status" });
      var body = h("div", { class: "ui-toast__body" },
        h("div", { class: "ui-toast__msg" }, msg === undefined || msg === null ? "" : String(msg)));
      if (opts.sub) body.appendChild(h("div", { class: "ui-toast__sub" }, String(opts.sub)));
      el.appendChild(body);
      if (opts.action) {
        var action = typeof opts.action === "function" ? { label: "Action", onClick: opts.action } : opts.action;
        el.appendChild(h("span", { class: "ui-toast__action" },
          button(action.label || "Action", { kind: "ghost", size: "sm", onClick: action.onClick })));
      }
      if (host && host.appendChild) host.appendChild(el);
      var ms = opts.ms === undefined ? 4000 : opts.ms;
      var timer = null;
      function dismiss(){
        if (timer !== null) { clearTimeout(timer); timer = null; }
        removeNode(el);
      }
      function arm(){
        if (ms <= 0 || timer !== null) return;
        timer = setTimeout(function(){ timer = null; removeNode(el); }, ms);
      }
      function disarm(){
        if (timer !== null) { clearTimeout(timer); timer = null; }
      }
      if (ms > 0) {
        arm();
        // A toast with an action must not vanish under a hovering/focused
        // pointer; re-arm only while the document is visible.
        if (el.addEventListener) {
          el.addEventListener("mouseenter", disarm);
          el.addEventListener("focusin", disarm);
          el.addEventListener("mouseleave", function(){ var d = doc(); if (!d || !d.hidden) arm(); });
          el.addEventListener("focusout", function(){ var d = doc(); if (!d || !d.hidden) arm(); });
        }
      }
      return dismiss;
    }
    toast.variants = { kind: ["info", "success", "warn", "error"] };
    toast.defaults = { kind: "info" };

    // ---- banner -----------------------------------------------------------
    function banner(opts){
      opts = opts || {};
      var kind = opts.kind || "info";
      var root = h("div", {
        class: cx("ui-banner", opts.class),
        "data-kind": kind,
        role: kind === "error" ? "alert" : "status"
      });
      if (opts.text) root.appendChild(h("span", { class: "ui-banner__text" }, String(opts.text)));
      var actions = opts.actions || [];
      if (actions.length) {
        var row = h("span", { class: "ui-banner__actions" });
        actions.forEach(function(action){
          if (!action) return;
          if (action.nodeType) { row.appendChild(action); return; }
          row.appendChild(button(action.label || "", {
            kind: action.kind || "ghost",
            size: "sm",
            onClick: action.onClick
          }));
        });
        root.appendChild(row);
      }
      if (opts.dismissible) {
        root.appendChild(button("", {
          kind: "icon",
          size: "sm",
          icon: "close",
          title: "Dismiss",
          onClick: function(){ removeNode(root); }
        }));
      }
      return root;
    }
    banner.variants = { kind: ["info", "warn", "error", "recovery"] };
    banner.defaults = { kind: "info" };

    // ---- card -------------------------------------------------------------
    function card(opts){
      opts = opts || {};
      var v = variants("card", { kind: opts.kind, density: opts.density });
      var attrs = { class: cx("ui-card", opts.class) };
      Object.keys(v).forEach(function(k){ attrs[k] = v[k]; });
      var root = h("section", attrs);
      if (opts.title || opts.meta || (opts.actions && opts.actions.length)) {
        var head = h("div", { class: "ui-card__head" });
        if (opts.title) head.appendChild(h("span", { class: "ui-card__title" }, String(opts.title)));
        if (opts.meta) head.appendChild(h("span", { class: "ui-card__meta" }, String(opts.meta)));
        if (opts.actions && opts.actions.length) {
          var actions = h("span", { class: "ui-card__actions" });
          opts.actions.forEach(function(action){
            if (!action) return;
            if (action.nodeType) { actions.appendChild(action); return; }
            actions.appendChild(button(action.label || "", {
              kind: action.kind || "ghost",
              size: "sm",
              icon: action.icon,
              onClick: action.onClick
            }));
          });
          head.appendChild(actions);
        }
        root.appendChild(head);
      }
      var body = h("div", { class: "ui-card__body" });
      if (opts.body !== undefined && opts.body !== null) appendKids(body, [opts.body]);
      root.appendChild(body);
      if (opts.foot !== undefined && opts.foot !== null) {
        var foot = h("div", { class: "ui-card__foot" });
        appendKids(foot, [opts.foot]);
        root.appendChild(foot);
      }
      return root;
    }
    card.variants = {
      kind: ["panel", "tile", "floating", "section"],
      density: ["comfortable", "compact"]
    };
    card.defaults = { kind: "panel", density: "comfortable" };

    // ---- meter ------------------------------------------------------------
    function meter(value, opts){
      opts = opts || {};
      var kind = opts.kind || "bar";
      var max = opts.max === undefined ? 1 : opts.max;
      var state = opts.state || "working";
      var root = h("div", {
        class: cx("ui-meter", opts.class),
        "data-kind": kind,
        "data-state": state
      });
      var pct = max > 0 ? Math.max(0, Math.min(1, (Number(value) || 0) / max)) : 0;
      if (kind === "stack") {
        var parts = opts.parts || [];
        var total = opts.max !== undefined ? max : parts.reduce(function(sum, p){ return sum + (Number(p && p.value) || 0); }, 0);
        if (!(total > 0)) total = 1;
        parts.forEach(function(part){
          var partValue = Number(part && part.value) || 0;
          var node = h("span", {
            class: "ui-meter__part",
            "data-kind": part && part.kind === "cached" ? "cached" : "fresh"
          });
          node.style.width = (partValue / total * 100) + "%";
          if (part && part.label) setAttr(node, "title", part.label);
          root.appendChild(node);
        });
      } else if (kind === "ring") {
        root.appendChild(h("span", { class: "ui-meter__ring" }));
        if (root.style && root.style.setProperty) root.style.setProperty("--meter-pct", (pct * 100) + "%");
        setAttr(root, "data-value", value);
      } else {
        var fill = h("span", { class: "ui-meter__fill" });
        fill.style.width = (pct * 100) + "%";
        root.appendChild(fill);
      }
      return root;
    }
    meter.variants = { kind: ["bar", "ring", "stack"] };
    meter.defaults = { kind: "bar", state: "working" };

    // ---- sparkline --------------------------------------------------------
    function spark(series, opts){
      opts = opts || {};
      var kind = opts.kind || "line";
      series = series || [];
      var root = h("span", { class: cx("ui-spark", opts.class), "data-kind": kind });
      var max = 0;
      series.forEach(function(v){ max = Math.max(max, Number(v) || 0); });
      if (!(max > 0)) max = 1;
      if (kind === "bars") {
        series.forEach(function(v, index){
          var slot = index < 8 ? String(index + 1) : "other";
          var bar = h("span", { class: "ui-spark__bar", "data-series": slot });
          bar.style.height = ((Number(v) || 0) / max * 100) + "%";
          root.appendChild(bar);
        });
      } else {
        var d = doc();
        var svg = d && d.createElementNS ? d.createElementNS("http://www.w3.org/2000/svg", "svg") : h("svg", {});
        setAttr(svg, "class", "ui-spark__svg");
        setAttr(svg, "viewBox", "0 0 100 30");
        setAttr(svg, "preserveAspectRatio", "none");
        var points = series.map(function(v, index){
          var x = series.length > 1 ? (index / (series.length - 1)) * 100 : 0;
          var y = 30 - ((Number(v) || 0) / max) * 30;
          return x + "," + y;
        }).join(" ");
        var line = d && d.createElementNS ? d.createElementNS("http://www.w3.org/2000/svg", "polyline") : h("polyline", {});
        setAttr(line, "class", "ui-spark__line");
        setAttr(line, "points", points);
        setAttr(line, "fill", "none");
        svg.appendChild(line);
        root.appendChild(svg);
      }
      return root;
    }
    spark.variants = { kind: ["line", "bars"] };
    spark.defaults = { kind: "line" };

    // ---- copy -------------------------------------------------------------
    function copy(text, opts){
      opts = opts || {};
      var label = opts.label || "Copy";
      var btn = button(label, { kind: "icon", icon: "copy", title: label });
      function done(){
        btn.setAttribute("data-copied", "true");
        var labelNode = btn.querySelector ? btn.querySelector(".ui-btn__label") : null;
        if (labelNode) {
          labelNode.textContent = "copied";
          setTimeout(function(){ labelNode.textContent = label; }, 1200);
        }
      }
      function fallback(){
        try {
          if (typeof navigator !== "undefined" && navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(String(text)).then(done, function(){});
          }
        } catch (e) {}
      }
      btn.addEventListener("click", function(){
        try {
          if (opts.html && typeof navigator !== "undefined" && navigator.clipboard &&
              navigator.clipboard.write && typeof ClipboardItem !== "undefined" && typeof Blob !== "undefined") {
            var item = new ClipboardItem({
              "text/plain": new Blob([String(text)], { type: "text/plain" }),
              "text/html": new Blob([String(opts.html)], { type: "text/html" })
            });
            navigator.clipboard.write([item]).then(done, fallback);
            return;
          }
          if (typeof navigator !== "undefined" && navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(String(text)).then(done, fallback);
            return;
          }
        } catch (e2) {}
        fallback();
      });
      return btn;
    }

    // ---- navigation seam --------------------------------------------------
    var navHandlers = {};
    var nav = {
      on: function(target, fn){
        if (!target || typeof fn !== "function") return function(){};
        navHandlers[target] = fn;
        return function(){
          if (navHandlers[target] === fn) delete navHandlers[target];
        };
      },
      open: function(target, args){
        var fn = navHandlers[target];
        if (typeof fn === "function") return fn(args);
        try {
          var d = doc();
          if (d && d.dispatchEvent && typeof CustomEvent !== "undefined") {
            d.dispatchEvent(new CustomEvent("ui:navigate", { detail: { target: target, args: args } }));
          }
        } catch (e) {}
        return undefined;
      }
    };

    // ---- view switcher (S4) -----------------------------------------------
    // One cross-view switch. index.html marks the two views with
    // data-region="classic"|"cr"; host chrome (data-region="host") is never
    // touched. The stored values stay 'classic'|'next' so a returning user's
    // mode survives the rename; the public mode name is 'classic'|'cr'.
    var viewEntriesBound = false;
    function viewStored(){
      // The view is server-owned (config.UI_VIEW), baked into the page as
      // html[data-view] by the inline head script. localStorage['tracker.ui']
      // is no longer read in production (it was the per-browser override,
      // migrated to the server key). It is read ONLY as a harness fallback when
      // html carries no data-view (the standalone test harnesses seed
      // localStorage['tracker.ui'] and never set data-view; the production page
      // always has one).
      var d = doc();
      var attr = d && d.documentElement && d.documentElement.getAttribute
        ? d.documentElement.getAttribute("data-view") : null;
      if (attr === "cr" || attr === "classic") return attr;
      var value = null;
      try {
        if (window.localStorage && typeof window.localStorage.getItem === "function") {
          value = window.localStorage.getItem("tracker.ui");
        }
      } catch (e) {}
      if (value === "next" || value === "classic") return value === "next" ? "cr" : "classic";
      return "classic";
    }
    function viewBindEntries(){
      if (viewEntriesBound) return;
      viewEntriesBound = true;
      var d = doc();
      if (!d || !d.querySelectorAll) return;
      var els = d.querySelectorAll("[data-nav]");
      for (var i = 0; i < els.length; i++) {
        (function(el){
          var target = el.getAttribute ? el.getAttribute("data-nav") : null;
          if (!target || !el.addEventListener) return;
          el.addEventListener("click", function(){ nav.open(target); });
        })(els[i]);
      }
    }
    var view = {
      current: function(){
        viewBindEntries();
        return viewStored();
      },
      set: function(mode){
        mode = mode === "cr" ? "cr" : "classic";
        var d = doc();
        if (d && d.documentElement && d.documentElement.setAttribute) {
          d.documentElement.setAttribute("data-view", mode);
        }
        if (d && d.querySelectorAll) {
          var regions = d.querySelectorAll("[data-region]");
          for (var i = 0; i < regions.length; i++) {
            var el = regions[i];
            var region = el.getAttribute ? el.getAttribute("data-region") : null;
            if (region !== "classic" && region !== "cr") continue;
            el.hidden = region !== mode;
          }
        }
        // The view is server-owned (config.UI_VIEW); the per-browser
        // localStorage['tracker.ui'] write is gone. chooseView() (shared.js)
        // persists a switch to the server; a read-only refusal still applies
        // the switch to this tab only via this same set().
        try {
          if (d && d.dispatchEvent && typeof CustomEvent !== "undefined") {
            d.dispatchEvent(new CustomEvent("ui:view", { detail: { mode: mode } }));
          }
        } catch (e2) {}
      }
    };

  // Shared toggle (checkbox + label) used by note rows and any other
  // surface that needs a boolean switch. Lives here, not in a view module,
  // so both views get the same control.
  function uiToggle(opts){
    opts = opts || {};
    var d = doc();
    var label = d.createElement("label");
    label.className = "note-toggle";
    var input = d.createElement("input");
    input.type = "checkbox";
    input.checked = !!opts.checked;
    var text = d.createElement("span");
    text.className = "note-toggle__label";
    text.textContent = opts.label || "";
    input.addEventListener("change", function(){ if (typeof opts.onChange === "function") opts.onChange(!!input.checked); });
    label.appendChild(input); label.appendChild(text);
    return label;
  }

  var uiApi = {
      theme: themeApi,
      palette: paletteApi,
      palettes: paletteApi.palettes,
      h: h,
      esc: esc,
      cx: cx,
      variants: variants,
      chip: chip,
      dot: dot,
      loader: loader,
      button: button,
      icon: icon,
      tooltip: tooltip,
      seg: seg,
      input: input,
      toggle: uiToggle,
      modals: modals,
      popover: popover,
      toast: toast,
      banner: banner,
      card: card,
      meter: meter,
      spark: spark,
      copy: copy,
      nav: nav,
      view: view
    };
    return uiApi;
  })();

  window.UI = uiApi;
})();
