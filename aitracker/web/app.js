let cur="", timer=null, sideTimer=null, eventStreamOpen=false;
// Guarded like every other localStorage touch below (private browsing / blocked site data throws
// a SecurityError) -- this is the FIRST read in the file, before the store even exists, and the
// whole page is one <script> tag, so an unguarded throw here would kill every ext_cr_*.js that
// follows it.
try{ cur=localStorage.getItem("sid")||""; }catch(e){ cur=""; }
// ---- Shared UI-state store (window.uiState) ----
// The user's ruling: any UI state set in one view (classic dashboard / control room) must be
// shared across the whole app. Before this, the same concept had two variables -- app.js's
// `liveOnly` vs ext_cr_board.js's `railLiveOnly`, `searchResults`'s query vs `searchQuery`, etc.
// This is the ONE store both sides read/write. Deliberately small: a plain object + get/set/
// subscribe, not a framework. Standardised field names (used verbatim by both views):
//   'sid'         selected session id (string)
//   'liveOnly'    bool -- sidebar/rail "live only" filter
//   'query'       search string
//   'filter'      Board triage tab: 'awaiting'|'working'|'flagged'|'pinned'|null
//   'showAll'     bool -- Board lifts its tile cap for the active tab
//   'groupsOpen'  array of expanded agent-group ids
//   'scroll'      object keyed by view/pane name -> scrollTop number
// Persistence: ONE localStorage key, tracker.uiState, holding the whole object as JSON. Every
// localStorage touch is try/catch'd -- private browsing and blocked site data both throw, and the
// app must still render correctly with nothing stored. Cross-tab: a 'storage' event on that key
// converges other open tabs; _uiApplyingStorage guards against turning that into a write loop.
const UI_STATE_KEY="tracker.uiState";
let _uiState={};
try{ _uiState=JSON.parse(localStorage.getItem(UI_STATE_KEY)||"{}")||{}; }catch(e){ _uiState={}; }
// Change-detection snapshot, tracked SEPARATELY from _uiState itself. Comparing a new value
// against `_uiState[key]` directly breaks when a caller mutates an already-stored object/array in
// place and re-calls set() with that SAME reference: both sides of the compare are then literally
// the same object, so JSON.stringify equality can never see a difference and the write (and its
// notify) gets silently dropped. Keyed by the same JSON string set() persists, so the compare
// stays correct regardless of what happens to the live object afterward.
let _uiSnapshot={}; Object.keys(_uiState).forEach(k=>{ _uiSnapshot[k]=JSON.stringify(_uiState[k]); });
let _uiSubs=[], _uiApplyingStorage=false;
function _uiPersist(){ try{ localStorage.setItem(UI_STATE_KEY,JSON.stringify(_uiState)); }catch(e){} }
const uiState={
  get(key,fallback){ return Object.prototype.hasOwnProperty.call(_uiState,key)?_uiState[key]:fallback; },
  // No-op (no persist, no notify) when the value is unchanged -- compared by JSON.stringify so
  // object/array values work too -- so a 2s poll re-affirming the same value can't cause a
  // render storm in every subscriber.
  set(key,value){
    // JSON can't represent `undefined`/`NaN` -- persisting either would silently drop/null the key,
    // so a reload would read back `null` while the in-memory value was still `undefined`/`NaN`
    // until then. Normalise both to `null` up front so memory and a reload always agree.
    if(value===undefined || (typeof value==="number" && Number.isNaN(value))) value=null;
    const json=JSON.stringify(value);
    if(_uiSnapshot[key]===json) return;
    _uiSnapshot[key]=json;
    _uiState[key]=value;
    _uiPersist();
    _uiSubs.forEach(fn=>{ try{ fn(key,value); }catch(e){ console.error("uiState subscriber",e); } });
  },
  subscribe(fn){ _uiSubs.push(fn); return ()=>{ _uiSubs=_uiSubs.filter(f=>f!==fn); }; }
};
window.uiState=uiState;
try{
  window.addEventListener("storage",e=>{
    if(e.key!==UI_STATE_KEY||_uiApplyingStorage)return;
    let next={}; try{ next=JSON.parse(e.newValue||"{}")||{}; }catch(err){ next={}; }
    _uiApplyingStorage=true;
    try{
      const keys=new Set([...Object.keys(_uiState),...Object.keys(next)]);
      keys.forEach(k=>{
        // A key absent from the remote blob (e.g. it was never written there) reads back as
        // `undefined` from `next[k]` -- normalise it to `null` exactly like set() does, so this
        // path can't introduce a raw `undefined` into _uiState that set()'s own normalisation
        // never gets a chance to touch.
        let nv=next[k]; if(nv===undefined) nv=null;
        const nj=JSON.stringify(nv);
        if(_uiSnapshot[k]!==nj){
          _uiSnapshot[k]=nj;
          _uiState[k]=nv;
          _uiSubs.forEach(fn=>{ try{ fn(k,nv); }catch(err){ console.error("uiState subscriber",err); } });
        }
      });
    } finally { _uiApplyingStorage=false; }
  });
}catch(e){}
if(uiState.get('sid',null)===null && cur) uiState.set('sid',cur);   // seed once from the legacy key
// ponytail: one sprite + one helper; every emoji call site becomes ico(<name>).
// Icon STYLE is server policy (config ICON_STYLE): "icons" (the SVG sprite, default) | "emoji" |
// "text" (monochrome typographic glyphs). Both glyph maps cover every sprite id; a name missing
// from a map falls back to the SVG icon, so an unknown name degrades to an icon, never to blank.
const ICO_EMOJI={"agent":"🤖","alert":"⚠️","arrow-down":"⬇️","arrow-up":"⬆️","bell":"🔔","bell-off":"🔕","branch":"🔀","chat":"💬","check":"✅","chevron":"▶️","chevron-down":"🔽","chevron-left":"◀️","circle":"⚪","clock":"🕐","close":"❌","compass":"🧭","copy":"📋","desktop":"🖥️","diagram":"📊","diamond":"🔷","download":"⬇️","edit":"✏️","expand":"↔️","expand-vertical":"↕️","external":"🔗","eye":"👁️","file":"📄","flag":"🚩","folder":"📁","gear":"⚙️","hammer":"🔨","heart":"❤️","help":"❓","hourglass":"⏳","jump-top":"⏫","keyboard":"⌨️","layout":"▦","menu":"☰","moon":"🌙","mouse":"🖱️","note":"📝","panel":"▤","pin":"📌","play":"▶️","plus":"➕","puzzle":"🧩","redo":"🔄","return":"↩️","search":"🔍","send":"📤","spark":"✨","stop":"⏹️","sun":"☀️","unlock":"🔓","unfold-down":"🔽","unfold-up":"🔼","working":"🟡","x":"❌"};
const ICO_TEXT={"agent":"◉","alert":"⚠","arrow-down":"↓","arrow-up":"↑","bell":"♪","bell-off":"∅","branch":"⎇","chat":"❝","check":"✓","chevron":"▸","chevron-down":"▾","chevron-left":"‹","circle":"○","clock":"◷","close":"✕","compass":"⊕","copy":"⧉","desktop":"▭","diagram":"▦","diamond":"◆","download":"⬇","edit":"✎","expand":"⤢","expand-vertical":"⇕","external":"↗","eye":"◎","file":"▤","flag":"⚑","folder":"▣","gear":"⚙","hammer":"⚒","heart":"♥","help":"?","hourglass":"⧖","jump-top":"⤒","keyboard":"⌨","layout":"◧","menu":"☰","moon":"☾","mouse":"↖","note":"✐","panel":"▥","pin":"†","play":"▶","plus":"＋","puzzle":"❖","redo":"⟲","return":"↩","search":"⌕","send":"➤","spark":"✦","stop":"■","sun":"☀","unlock":"⇪","unfold-down":"⤓","unfold-up":"⤒","working":"◐","x":"✗"};
const ICO_STYLES=["icons","emoji","text"];
let _icoStyle="icons", _icoScale=100;
const _icoEsc=s=>String(s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
// One renderer for both call paths. `dat` adds data-ico (static, re-switchable page icons only) —
// ico() leaves it off so the default "icons" markup stays byte-identical to what it always was.
function _icoHTML(name,cls,style,dat){
  const g=style==="emoji"?ICO_EMOJI[name]:style==="text"?ICO_TEXT[name]:null, c=cls?" "+cls:"", d=dat?' data-ico="'+_icoEsc(name)+'"':"";
  return g?'<span class="ico ico-glyph'+c+'"'+d+' aria-hidden="true">'+_icoEsc(g)+'</span>'
          :'<svg class="ico'+c+'"'+d+' viewBox="0 0 24 24" aria-hidden="true" focusable="false"><use href="#i-'+name+'"/></svg>';
}
function ico(name, cls){ return _icoHTML(name,cls,_icoStyle,0) }
window.ico = ico;
window.icoStyle = ()=>_icoStyle;
window.icoScale = ()=>_icoScale;
// Raw glyph char for a name under the CURRENT style, or null in "icons" style — for generators
// elsewhere (ext_cr_boot.js, ext_vt.js) that build their own markup/DOM instead of calling ico().
window.icoChar = name=>_icoStyle==="emoji"?ICO_EMOJI[name]:_icoStyle==="text"?ICO_TEXT[name]:null;
// ---- split button: primary action + a joined WAI-ARIA menu button holding the secondary ones ----
// ONE helper for every Resume entry point (Control Room header, CR terminal overlay bar, classic pane,
// board hero tile). Callers pass only their button classes + handlers; this block owns the markup, the
// labels (by resumability), visibility, the "⌥-click = external" shortcut, keyboard and outside-close.
// Built with createElement only and every reference kept on `split._ts`, so nothing here runs a selector.
// Loopback test: the ONE copy.
// ponytail: deliberate, user-approved exception to the "never gate behaviour by host" rule in
// .claude/rules/conventions.md. Every other feature in this app works the same over a tunnel as on
// localhost; the external-terminal action launches an OS process on whatever machine runs the server,
// so it must never be OFFERED to a remote viewer. It is cosmetics only — curl ignores it, and the
// server is what actually refuses (term_launch._local_caller). Do not "fix" it to match the usual
// rule, and do not mistake it for the security boundary. In-browser Resume / Open terminal are NOT
// covered by this exception — they run over the tunnel like every other panel.
function trackerIsLocal(){ return location.hostname==="localhost"||location.hostname==="127.0.0.1"; }
// External-allowed: the server owns whether terminals exist (TRACKER_TERMINAL + TRACKER_AUTH). A POST
// with an empty session runs term_gate.guard() first: 403 = off, 400 = on; nothing is launched.
// One probe per page load; any later 403 calls termExtDeny().
const TERM_EXT={allowed:null,probe:null};
function termExtProbe(){
  if(!TERM_EXT.probe){
    TERM_EXT.probe=fetch("/api/term/open",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({session:""})})
      .then(r=>{TERM_EXT.allowed=r.status!==403;return TERM_EXT.allowed;},()=>{TERM_EXT.allowed=false;return false;});
  }
  return TERM_EXT.probe;
}
function termExtAllowed(){
  if(!trackerIsLocal())return false;
  if(TERM_EXT.allowed===null)termExtProbe();
  return TERM_EXT.allowed;
}
function termExtDeny(){
  TERM_EXT.allowed=false; TERM_EXT.probe=Promise.resolve(false);
  for(const k in TSPLITS){   // hide every live split's external item at once, whichever caller got the 403
    const sp=TSPLITS[k];
    if(sp&&sp._ts&&sp._ts.s&&sp.isConnected!==false)termSplitSet(sp,Object.assign({},sp._ts.s,{ext:false}));
  }
}
// Refresh the server policy after Config changes and update every live split.
function termExtReset(){
  TERM_EXT.allowed=null; TERM_EXT.probe=null;
  return termExtProbe().then(ok=>{ for(const k in TSPLITS){ const sp=TSPLITS[k];
    if(sp&&sp._ts&&sp._ts.s&&sp.isConnected!==false)termSplitSet(sp,Object.assign({},sp._ts.s,{ext:ok===true&&trackerIsLocal()})); } });
}
// Resumable: the server's list flag wins; the id rule (term_launch._is_claude) is only the fallback.
function termResumable(id){
  if(!id)return false;
  let rows=[];
  try{rows=sessions||[];}catch(e){}
  for(let i=0;i<rows.length;i++)if(rows[i]&&rows[i].id===id&&typeof rows[i].resumable==="boolean")return rows[i].resumable;
  return !/^(auggie|augment-vscode|augment-cursor):/.test(id);
}
const TSPLITS={};   // key -> latest split built for that key (so Close/Snapshot/Restore need no DOM query)
function _tsplitPrune(){ for(const k in TSPLITS)if(TSPLITS[k].isConnected===false)delete TSPLITS[k]; }   // drop splits whose node left the DOM
function _tsplitOwner(n){ while(n){ if(n._ts)return n; n=n.parentNode; } return null; }
function _tsplitIsOpen(sp){ return !!(sp&&sp._ts&&sp._ts.caret.getAttribute("aria-expanded")==="true"); }
function _tsplitShut(sp){
  const t=sp&&sp._ts; if(!t)return;
  t.list.hidden=true; t.caret.setAttribute("aria-expanded","false");
}
function _tsplitVisible(sp){ return sp._ts.items.filter(b=>!b.hidden); }
// Single alignment rule: the list is right-aligned to the caret; flip to left-aligned when that would
// cross the left edge of the nearest horizontally clipping ancestor (or the viewport). Call AFTER unhiding.
function _tsplitFit(split){
  const t=split._ts;
  split.classList.remove("tsplit-start");
  if(typeof t.list.getBoundingClientRect!=="function"||typeof getComputedStyle!=="function")return;
  let left=0;
  for(let n=split.parentNode;n;n=n.parentNode){
    if(n.nodeType!==undefined&&n.nodeType!==1)continue;
    let ox="";
    try{ox=(getComputedStyle(n)||{}).overflowX;}catch(e){}
    if(ox&&ox!=="visible"&&typeof n.getBoundingClientRect==="function"){left=n.getBoundingClientRect().left;break;}
  }
  if(t.list.getBoundingClientRect().left<left)split.classList.add("tsplit-start");
}
function termSplit(o){
  o=o||{};
  const key=String(o.key||"");
  const id="tsplit-"+key.replace(/[^\w-]/g,"_")+"-menu";
  const mk=(tag,cls)=>{const e=document.createElement(tag);if(cls)e.className=cls;return e;};
  const txt=(tag,cls,s,hide)=>{const e=mk(tag,cls);e.textContent=s;if(hide)e.setAttribute("aria-hidden","true");return e;};
  const btn=(cls,act,label,ico)=>{
    const b=mk("button",cls);b.setAttribute("type","button");b.setAttribute("data-tsplit-act",act);
    if(ico){const s=mk("span","tsplit-ico");if(typeof ico==="string")s.innerHTML=ico;else s.appendChild(ico);b.appendChild(s);}
    b.appendChild(txt("span","tsplit-txt",label));
    return b;
  };
  const ic=o.icons||{};
  const split=mk("span","tsplit");
  split.setAttribute("data-tsplit-key",key);
  const pc=(o.primaryCls||"")+" tsplit-primary";
  const res=btn(pc,"resume","Resume",ic.resume);
  const open=btn(pc,"open","Open terminal",ic.open);
  res.hidden=true;open.hidden=true;
  const caret=mk("button",(o.caretCls||"")+" tsplit-caret");
  caret.setAttribute("type","button");caret.setAttribute("aria-haspopup","menu");
  caret.setAttribute("aria-expanded","false");caret.setAttribute("aria-controls",id);
  caret.appendChild(txt("span","tsplit-solo-label","External"));
  caret.appendChild(txt("span","","▾",true));
  const list=mk("div","tsplit-list");
  list.setAttribute("role","menu");list.setAttribute("id",id);list.setAttribute("aria-label","Resume options");list.hidden=true;
  const item=(act,node)=>{
    const b=mk("button","tsplit-item");b.setAttribute("type","button");b.setAttribute("role","menuitem");
    b.setAttribute("tabindex","-1");b.setAttribute("data-tsplit-act",act);
    node.forEach(n=>b.appendChild(n));return b;
  };
  const iOpen=item("open",[txt("span","","Open terminal")]);
  const iResumeOn=item("resumeOn",[txt("span","","Resume on…")]);
  const label=txt("span","tsplit-label","Resume externally");
  const hint=txt("span","tsplit-hint","⌥-click",true);
  const iExt=item("external",[label,txt("span","tsplit-arrow"," ↗",true),hint]);
  iOpen.hidden=true;iResumeOn.hidden=true;iExt.hidden=true;
  list.appendChild(iOpen);list.appendChild(iResumeOn);list.appendChild(iExt);
  split.appendChild(res);split.appendChild(open);split.appendChild(caret);split.appendChild(list);
  split._ts={key:key,res:res,open:open,caret:caret,list:list,iOpen:iOpen,iResumeOn:iResumeOn,iExt:iExt,label:label,hint:hint,
    items:[iOpen,iResumeOn,iExt],titles:o.titles||{},on:false,h:null};
  caret.addEventListener("click",e=>{
    if(e&&e.preventDefault)e.preventDefault();
    if(_tsplitIsOpen(split))termSplitClose();else termSplitOpen(split,"first");
  });
  _tsplitPrune();
  TSPLITS[key]=split;
  termSplitSet(split,{resumable:!!o.resumable,ext:false});
  return split;
}
// The ONLY label/visibility API. s={resumable, here (default true), ext}.
function termSplitSet(split,s){
  const t=split&&split._ts; if(!t)return;
  s=s||{};
  const r=!!s.resumable,here=s.here!==false,ext=!!s.ext;
  t.s={resumable:r,here:here,ext:ext};   // last state, so termExtDeny can re-sync without caller wiring
  t.hint.hidden=!here;   // no primary to ⌥-click in solo mode
  t.res.hidden=!(here&&r);t.open.hidden=!(here&&!r);
  t.iOpen.hidden=!(here&&r);t.iResumeOn.hidden=!(here&&r);t.iExt.hidden=!ext;
  t.label.textContent=r?"Resume externally":"Open externally";
  t.iExt.title=(r?"Resume via claude --resume":"Open a shell")+" in an external Terminal/iTerm window — this machine only";
  const sfx=ext?" — ⌥-click: "+(r?"resume":"open")+" externally":"";
  t.res.title=(t.titles.resume||"Resume")+sfx;
  t.open.title=(t.titles.open||"Open terminal")+sfx;
  const anyItem=!t.iOpen.hidden||!t.iResumeOn.hidden||!t.iExt.hidden;
  const solo=!here;
  t.caret.hidden=!anyItem;
  const nm=solo?"External terminal options":"More "+(r?"Resume":"Open terminal")+" options";
  t.caret.setAttribute("aria-label",nm);t.caret.title=nm;
  t.list.setAttribute("aria-label",solo?"External terminal options":(r?"Resume":"Open terminal")+" options");
  split.classList.toggle("tsplit-solo",solo&&anyItem);
  split.classList.toggle("tsplit-nomenu",!anyItem);
  split.hidden=!here&&!ext;
  if(!anyItem)_tsplitShut(split);
}
// h={resume,open,external}(e). Binds once; later calls only swap the handlers.
function termSplitOn(split,h){
  const t=split&&split._ts; if(!t)return;
  t.h=h||{};
  if(t.on)return;
  t.on=true;
  const bind=(b,isItem)=>b.addEventListener("click",e=>{
    let act=b.getAttribute("data-tsplit-act");
    if(!isItem&&e&&e.altKey&&!t.iExt.hidden)act="external";   // ⌥-click on a primary = external
    termSplitClose();
    if(isItem&&t.caret.focus)t.caret.focus();                   // before the handler: a dialog it opens captures the caret as opener
    if(e&&e.preventDefault)e.preventDefault();
    if(t.h[act])t.h[act](e);
  });
  bind(t.res,false);bind(t.open,false);bind(t.iOpen,true);bind(t.iResumeOn,true);bind(t.iExt,true);
}
function termSplitOpen(split,where){
  const t=split&&split._ts; if(!t||t.caret.hidden)return;
  termSplitClose(split);
  t.list.hidden=false;
  _tsplitFit(split);
  t.caret.setAttribute("aria-expanded","true");
  if(where){
    const v=_tsplitVisible(split),it=where==="last"?v[v.length-1]:v[0];
    if(it&&it.focus)it.focus();
  }
}
function termSplitClose(except){
  for(const k in TSPLITS)if(TSPLITS[k]!==except)_tsplitShut(TSPLITS[k]);
}
function _tsplitFocusTag(t){
  const a=typeof document.activeElement!=="undefined"?document.activeElement:null;
  if(!a)return null;
  if(a===t.caret)return "caret";
  if(a===t.res)return "primary:resume";
  if(a===t.open)return "primary:open";
  if(a===t.iOpen)return "item:open";
  if(a===t.iExt)return "item:external";
  return null;
}
function termSplitSnapshot(prefix){
  for(const k in TSPLITS){
    if(k.indexOf(prefix||"")!==0)continue;
    const sp=TSPLITS[k];
    if(sp.isConnected===false)continue;
    const open=_tsplitIsOpen(sp),focus=_tsplitFocusTag(sp._ts);
    if(open||focus)return {key:k,open:open,focus:focus};
  }
  return null;
}
function termSplitRestore(snap){
  if(!snap)return;
  const sp=TSPLITS[snap.key];
  if(!sp||sp.isConnected===false)return;
  if(snap.open)termSplitOpen(sp,null);
  const t=sp._ts,f=snap.focus;
  const el=f==="caret"?t.caret:f==="primary:resume"?t.res:f==="primary:open"?t.open:f==="item:open"?t.iOpen:f==="item:external"?t.iExt:null;
  if(el&&!el.hidden&&el.focus)el.focus();
}
function _tsplitOutside(e){
  _tsplitPrune();
  if(!_tsplitIsOpen(_tsplitOwner(e&&e.target)))termSplitClose();   // outside press / another split: close, no focus move
}
function termSplitOnClick(e){ _tsplitOutside(e); }
function termSplitOnPointerDown(e){ _tsplitOutside(e); }   // iOS sends no document click for taps on inert areas
function termSplitOnFocusOut(e){
  const rt=e&&e.relatedTarget;
  if(!rt)return;   // null: Safari doesn't focus a clicked button / a node was removed in a rebuild; pointer events cover outside presses
  const sp=_tsplitOwner(e.target);
  if(_tsplitIsOpen(sp)&&_tsplitOwner(rt)!==sp)_tsplitShut(sp);
}
function termSplitOnKey(e){
  if(!e)return;
  const k=e.key,tg=e.target,sp=_tsplitOwner(tg),open=_tsplitIsOpen(sp),t=sp&&sp._ts;
  const stop=()=>{ if(e.preventDefault)e.preventDefault(); if(e.stopPropagation)e.stopPropagation(); };
  const inList=!!t&&(tg===t.list||t.items.indexOf(tg)>=0);
  if(k==="Escape"){
    if(open&&(tg===t.caret||inList)){_tsplitShut(sp);if(t.caret.focus)t.caret.focus();stop();return;}
    termSplitClose();   // Escape from elsewhere (xterm, a dialog): close stale menus silently, let the key through
    return;
  }
  if(!t)return;
  if(tg===t.caret&&!t.caret.hidden&&(k==="ArrowDown"||k==="ArrowUp")){
    termSplitOpen(sp,k==="ArrowDown"?"first":"last");stop();return;
  }
  if(!open||!inList)return;
  if(k==="Tab"){ if(t.caret.focus)t.caret.focus(); _tsplitShut(sp); return; }   // no preventDefault: native Tab moves on from the caret
  const v=_tsplitVisible(sp);
  if(!v.length)return;
  let i=v.indexOf(tg),to=null;
  if(k==="ArrowDown")to=v[(i+1)%v.length];
  else if(k==="ArrowUp")to=v[i<=0?v.length-1:i-1];
  else if(k==="Home")to=v[0];
  else if(k==="End")to=v[v.length-1];
  if(to){if(to.focus)to.focus();stop();}
}
document.addEventListener("click",termSplitOnClick,true);
document.addEventListener("pointerdown",termSplitOnPointerDown,true);
document.addEventListener("keydown",termSplitOnKey,true);
document.addEventListener("focusout",termSplitOnFocusOut,true);
Object.assign(window,{trackerIsLocal,termExtProbe,termExtAllowed,termExtDeny,termExtReset,termResumable,termSplit,termSplitSet,termSplitOn,
  termSplitOpen,termSplitClose,termSplitSnapshot,termSplitRestore});
// Apply a style + size, the way setTheme() applies a theme: set the root attribute/var, cache it,
// re-render what is already on the page, then announce it so other modules can redraw.
function applyIconStyle(style,scalePercent){
  const s=ICO_STYLES.indexOf(style)>=0?style:"icons";
  let k=parseFloat(scalePercent); if(!(k>0))k=100; k=Math.max(75,Math.min(200,k));
  _icoStyle=s; _icoScale=k;
  document.documentElement.setAttribute("data-icon-style",s);
  document.documentElement.style.setProperty("--ico-scale",k/100);
  try{localStorage.iconStyle=s;localStorage.iconScale=k/100}catch(e){}
  // Convert the icons baked into index.html. Never the sprite defs, never the product logo.
  document.querySelectorAll("svg.ico[data-ico],span.ico-glyph[data-ico]").forEach(el=>{
    const name=el.getAttribute("data-ico"); if(!name)return;
    if(el.closest&&el.closest("svg.brandsprite"))return;
    if(el.querySelector&&el.querySelector('use[href="#brandMark"]'))return;
    const cls=(el.getAttribute("class")||"").split(/\s+/).filter(c=>c&&c!=="ico"&&c!=="ico-glyph").join(" ");
    try{el.outerHTML=_icoHTML(name,cls,s,1)}catch(e){}
  });
  document.dispatchEvent(new CustomEvent("iconstylechange",{detail:{style:s,scale:k}}));
}
window.applyIconStyle=applyIconStyle;
// Terminal colours (config TERM_THEME, served pre-paint as <html data-term-theme>). Only the Config row calls this.
function applyTermTheme(v){const t=v==="app"?"app":"black";document.documentElement.setAttribute("data-term-theme",t);document.dispatchEvent(new CustomEvent("termthemechange",{detail:{termTheme:t}}));}
window.applyTermTheme=applyTermTheme;
// Sync with what the <head> pre-paint script already restored (it set the attribute/var but can't
// convert the static markup), then correct from server config — non-blocking, never throws.
try{applyIconStyle(localStorage.iconStyle,parseFloat(localStorage.iconScale)*100)}catch(e){}
function _icoBoot(){
  try{
    fetch("/api/config").then(r=>r.ok?r.json():null).then(c=>{
      if(!c||(!c.ICON_STYLE&&!c.ICON_SCALE))return;   // older config: keep the cached values
      applyIconStyle(c.ICON_STYLE?c.ICON_STYLE.value:_icoStyle, c.ICON_SCALE?c.ICON_SCALE.value:_icoScale);
    }).catch(()=>{});
  }catch(e){}
}
if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",_icoBoot); else _icoBoot();
// Dark (default) / Light theme — the class is set pre-paint by the <head> script; sync button + meta here.
function setTheme(t){document.documentElement.classList.toggle("light",t==="light");try{localStorage.theme=t}catch(e){}var b=document.getElementById("themebtn");if(b)b.innerHTML=t==="light"?ico("moon"):ico("sun");var m=document.getElementById("themecolor");if(m)m.content=t==="light"?"#f4efe3":"#0c0f15";document.dispatchEvent(new CustomEvent("themechange",{detail:{theme:t}}));}
function toggleTheme(){setTheme(document.documentElement.classList.contains("light")?"dark":"light");}
setTheme(document.documentElement.classList.contains("light")?"light":"dark");
const $=id=>document.getElementById(id);
const esc=s=>(s||"").replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));
// tiny inline markdown for narration/requests: escape first, then `code`,
// **bold**, *italic*, [text](url). No `_` italics — identifiers use underscores.
function md(s,safe){
  let h=esc(s).replace(/\u0000/g,"");                                  // NUL is the parking marker below; strip any in the input
  const cs=[]; h=h.replace(/`([^`]+)`/g,(m,c)=>"\u0000"+(cs.push(c)-1)+"\u0000");   // park code spans: **/* never run inside code
  h=h.replace(/\*\*([^*]+)\*\*/g,"<strong>$1</strong>");
  // `safe` (mdSafe below) drops single-asterisk italics only -- machine output (shell
  // stdout, agent last-message/task text) legitimately contains literal `*` in globs
  // (`*.py`) and separator lines (`*** 3 failed ***`), and this rule was matching those
  // and corrupting them (`*.py and *.js` -> `<em>.py and </em>.js`). `**bold**`, `code`,
  // and links above are unaffected -- they don't collide with real machine output.
  if(!safe)h=h.replace(/(^|[^*])\*(?!\s)([^*\n]+?)\*/g,"$1<em>$2</em>");
  h=h.replace(/\u0000(\d+)\u0000/g,(m,i)=>`<code>${cs[+i]}</code>`);   // restore; links inside code are still linked below
  // [text](url) AND bare http(s) URLs, in ONE pass so a link's own href is never re-linked.
  // `"` never enters a URL (it would break out of href="..."). Bare URLs stop at whitespace,
  // quotes and tags (`</code>`, `</strong>`) and shed trailing punctuation / an escaped `>`.
  // ponytail: a trailing `)` is always shed (wiki-style `Foo_(bar)` loses it); balance parens if that bites.
  h=h.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)"]+)\)|https?:\/\/[^\s"'<]+/g,(m,t,u)=>{
    // Claude Artifact links get a visible Copy chip; it copies its preceding anchor's href at click time (see lnkcopy handler).
    const chip=x=>/^https?:\/\/claude\.ai\/(?:code\/)?artifact\//.test(x)?'<button type=button class="codecopy lnkcopy" title="Copy link" aria-label="Copy link"></button>':"";
    if(t)return `<a href="${u}" target=_blank rel=noopener>${t}</a>${chip(u)}`;
    const tail=(m.match(/(?:&gt;|[.,;:!?)\]*])+$/)||[""])[0], url=m.slice(0,m.length-tail.length);
    return url.split("//")[1]?`<a href="${url}" target=_blank rel=noopener>${url}</a>${chip(url)}${tail}`:m;
  });
  return h;
}
// Machine-output-safe variant of md() -- escape first (same as md()), keep inline code/
// bold/links, drop single-asterisk italics. Use this (never plain md()) for any surface
// that renders raw command/tool output or a machine-authored label verbatim: background
// shell stdout, background agent last-message, agent task text -- NOT for prose surfaces
// (narration, notes, summary goal/now/sofar, ask questions), which keep full md()/mdHtml().
function mdSafe(s){ return md(s,true); }
window.mdSafe=mdSafe;
// A draft label is the nearest non-blank line above a quote: a **bold** lead or a # heading whose
// text says "draft". Requiring the quote itself is what keeps "**Draft plan:**" + a list a non-draft.
function draftLabel(line){
  const m=/^\s*(?:\*\*([^*\n]*)\*\*|#{1,6}\s+(.*))/.exec(line||"");
  return !!m&&/\bdraft\b/i.test(m[1]||m[2]||"");
}
function draftLabelBefore(L,start){
  let j=start-1; while(j>=0&&!L[j].trim()) j--;
  return j>=0&&!/^\s*>/.test(L[j])&&draftLabel(L[j]);
}
// Does this text need the block renderer? (ext_cr_detail.js's mdHtml routes to mdBlock when true.)
// Counts only markers mdBlock itself renders. A fence, a heading, a blockquote or a table is decisive.
// List items need >= 2 lines, so prose like "- that's it" or "1. first" stays inline.
function looksLikeBlockMd(s){
  s=(s||"").replace(/\r/g,"");
  if(s.indexOf("```")!==-1) return true;
  const L=s.split("\n"); let items=0;
  for(let i=0;i<L.length;i++){
    const l=L[i];
    if(/^#{1,6}\s+\S/.test(l)||/^\s*>/.test(l)) return true;
    if(l.includes("|")&&i+1<L.length&&/^[\s|:-]+$/.test(L[i+1])&&L[i+1].includes("-")&&L[i+1].includes("|")) return true;
    if(/^\s*(?:[-*+]|\d+\.)\s+/.test(l)&&++items>=2) return true;
  }
  return false;
}
window.looksLikeBlockMd=looksLikeBlockMd;
// block-level markdown for the full-text modal: headers, tables, lists, code fences
// indented list item (a sub-bullet) -> inline indent, no nested-list parser: 0.6em per leading space, capped at 8
function _liInd(l){ const n=l.match(/^\s*/)[0].length; return n?` style="margin-left:${Math.min(n,8)*0.6}em"`:""; }
function mdBlock(s,inQ,file){
  const L=(s||"").replace(/\r/g,"").split("\n"), out=[]; let i=0;
  const sep=l=>/^[\s|:-]+$/.test(l)&&l.includes("-")&&l.includes("|");
  const cells=l=>l.trim().replace(/^\|/,"").replace(/\|$/,"").split("|").map(c=>c.trim());
  while(i<L.length){
    const l=L[i];
    const fm=l.match(/^\s*(`{3,})\s*([A-Za-z0-9_+-]*)/);
    if(fm){ i++; const b=[], close=new RegExp("^\\s*`{"+fm[1].length+",}\\s*$"); while(i<L.length&&!close.test(L[i])){b.push(L[i]);i++;} i++;
      const src=b.join("\n");
      if(/^mermaid$/i.test(fm[2])){ const g=mermaidSvg(src);
        // Render the hand-rolled fallback SYNCHRONOUSLY first (so the page is correct
        // immediately, even offline, before the vendored asset loads) — g is the SVG when
        // this diagram's family is one of the 8 covered above, or null for a family only
        // real mermaid.js knows (gantt/mindmap/timeline/gitGraph/...). Either way it's
        // wrapped in a `.mmd-slot` carrying the raw source, so renderMermaid() (below)
        // can upgrade it in place once mermaid.js is available — see that function's own
        // comment for why the fallback stays rather than getting deleted.
        const b64=_mmdEncodeSrc(src);
        const fallback=g ? `<div class=mmd>${g}</div>`
          // unsupported diagram type — still readable, but LABEL it so the reader can see
          // it was an intended diagram (not a plain code fence) whose renderer isn't baked in yet
          : (()=>{ const t=(src.match(/^\s*(?:%%.*\n)*\s*([A-Za-z][A-Za-z0-9_-]*)/)||[,""])[1]||"unknown";
              return `<div class="cblock mmdfall"><div class=mmdftag>${ico("diagram")} mermaid: ${esc(t)}</div><button class=codecopy onclick="copyCode(this)" title="Copy this block">${ico('copy')} Copy</button><pre class=mdpre><code>${esc(src)}</code></pre></div>`; })();
        out.push(`<div class="mmd-slot" data-mmd-src="${b64}">${fallback}</div>`); continue; }
      out.push(`<div class=cblock><button class=codecopy onclick="copyCode(this)" title="Copy this block">${ico('copy')} Copy</button><pre class=mdpre><code>${esc(src)}</code></pre></div>`); continue; }
    const hm=l.match(/^(#{1,6})\s+(.*)$/);
    if(hm){ const lv=Math.min(hm[1].length,4)+1; out.push(`<h${lv} class=mdh>${md(hm[2])}</h${lv}>`); i++; continue; }
    if(l.includes("|")&&i+1<L.length&&sep(L[i+1])){
      const hd=cells(l); i+=2; const rs=[];
      while(i<L.length&&L[i].includes("|")&&L[i].trim()){ rs.push(cells(L[i])); i++; }
      out.push("<table class=mdt><thead><tr>"+hd.map(c=>`<th>${md(c)}</th>`).join("")+"</tr></thead><tbody>"+
        rs.map(r=>"<tr>"+r.map(c=>`<td>${md(c)}</td>`).join("")+"</tr>").join("")+"</tbody></table>"); continue; }
    if(/^\s*[-*+]\s+/.test(l)){ const it=[];
      while(i<L.length&&/^\s*[-*+]\s+/.test(L[i])){ it.push(`<li${_liInd(L[i])}>${md(L[i].replace(/^\s*[-*+]\s+/,""))}</li>`); i++; }
      out.push("<ul class=mdul>"+it.join("")+"</ul>"); continue; }
    if(/^\s*\d+\.\s+/.test(l)){ const it=[], n=parseInt(l,10)||1;
      while(i<L.length&&/^\s*\d+\.\s+/.test(L[i])){ it.push(`<li${_liInd(L[i])}>${md(L[i].replace(/^\s*\d+\.\s+/,""))}</li>`); i++; }
      out.push("<ol class=mdul"+(n>1?" start="+n:"")+">"+it.join("")+"</ol>"); continue; }
    if(/^\s*>/.test(l)){ const start=i, q=[], isDraft=draftLabelBefore(L,start);
      while(i<L.length){
        if(/^\s*>/.test(L[i])){ q.push(L[i].replace(/^\s*>\s?/,"")); i++; continue; }
        if(isDraft&&!L[i].trim()){   // a draft split by bare blank lines is still ONE draft: keep collecting
          let j=i; while(j<L.length&&!L[j].trim()) j++;
          if(j<L.length&&/^\s*>/.test(L[j])){ q.push(""); i=j; continue; }
        }
        break;
      }
      const raw=q.join("\n"), inner=mdBlock(raw,true,file);
      // every top-level quote gets the code-block copy button (its source, `> ` stripped, in .cpsrc). A "draft" label
      // only sets the title and lets blank-line-split `>` runs join into one quote (above). A nested plain quote stays bare.
      out.push(inQ&&!isDraft ? `<blockquote class=mdq>${inner}</blockquote>`
        : `<div class="cblock dq"><button class=codecopy onclick="copyCode(this)" title="${isDraft?"Copy this draft":"Copy this quote"}">${ico('copy')} Copy</button><textarea class=cpsrc hidden readonly>${esc(raw)}</textarea><blockquote class=mdq>${inner}</blockquote></div>`); continue; }
    if(!l.trim()){ i++; continue; }
    const p=[];
    while(i<L.length&&L[i].trim()&&!/^\s*>/.test(L[i])&&!/^#{1,6}\s/.test(L[i])&&!/^\s*[-*+]\s+/.test(L[i])&&!/^\s*\d+\.\s+/.test(L[i])&&!/^\s*```/.test(L[i])&&!(L[i].includes("|")&&i+1<L.length&&sep(L[i+1]))){ p.push(L[i]); i++; }
    out.push(`<p class=mdp>${file?md(p.join(" ")):md(p.join("\n")).replace(/\n/g,"<br>")}</p>`);
  }
  return out.join("");
}
// ---- Mermaid → inline SVG, hand-rolled. No mermaid.js, no CDN: the whole app is
// one zero-dependency file and `make bundle` inlines web/ verbatim, so a 3 MB vendored
// library is off the table. Covers the diagram families that actually show up in
// agent-generated markdown, so a `stateDiagram-v2` or `classDiagram` no longer lands
// as raw code beside a rendered `flowchart`:
//   • flowchart|graph           (node shapes, edge labels, classDef colours — _mermaidSvgFlow)
//   • sequenceDiagram           (participants, messages, notes, alt/opt/loop/par — _mermaidSeqSvg)
//   • stateDiagram(-v2)         (states, [*] pseudostates, labelled transitions   — _mermaidStateSvg)
//   • classDiagram              (classes with members, typed relationships        — _mermaidClassSvg)
//   • erDiagram                 (entities with attributes, cardinality on edges   — _mermaidErSvg)
//   • journey                   (sections with tasks + happiness scores           — _mermaidJourneySvg)
//   • pie                       (labelled slices with legend + percentages        — _mermaidPieSvg)
//   • quadrantChart             (2×2 axes with plotted points                     — _mermaidQuadrantSvg)
// mermaidSvg() dispatches by the first non-blank keyword; state/class/er/journey are
// translated to flowchart syntax and reuse _mermaidSvgFlow so their labelled edges and
// layered layout come for free. Anything else (gantt, mindmap, timeline, gitGraph, …)
// returns null and mdBlock renders the fence as code with an icon + "mermaid: <type>" tag —
// still readable, but visibly an intended diagram whose renderer isn't baked in yet.
// ponytail: layered layout, straight bezier edges — no crossing minimisation.
const MMDSH={"[[":"rect","((":"circle","([":"stadium","[":"rect","(":"round","{":"diamond",">":"rect"};
const MMDW=13, MMDCW=6.9, MMDLH=17, MMDPX=14, MMDPY=9, MMDGX=26, MMDGY=56, MMDMAX=44;
function _mmdLines(s){
  const out=[];
  (s||"").replace(/<br\s*\/?>/gi,"\n").replace(/<\/?[a-z][^>]*>/gi,"").replace(/^\s*["'`]|["'`]\s*$/g,"")
   .split("\n").forEach(raw=>{
     let t=raw.trim(); if(!t){return;}
     while(t.length>MMDMAX){                       // soft-wrap on a word boundary
       let c=t.lastIndexOf(" ",MMDMAX); if(c<MMDMAX*0.5)c=MMDMAX;
       out.push(t.slice(0,c).trim()); t=t.slice(c).trim();
     }
     out.push(t);
   });
  return out.length?out:[""];
}
function _mmdStyle(s){
  const o={};
  (s||"").split(",").forEach(kv=>{ const j=kv.indexOf(":"); if(j>0){ const v=kv.slice(j+1).trim(); if(/^[#\w(),.%\s-]+$/.test(v))o[kv.slice(0,j).trim().toLowerCase()]=v; } });
  return o;   // values are spliced into style="..." attributes: anything outside the safe charset is dropped
}
function _mmdNode(tok,nodes,order){
  tok=(tok||"").trim(); if(!tok)return null;
  let cls=null; const cm=tok.match(/:::([A-Za-z0-9_-]+)\s*$/);
  if(cm){ cls=cm[1]; tok=tok.slice(0,cm.index).trim(); }
  const m=tok.match(/^([A-Za-z0-9_.-]+)\s*(\[\[|\(\(|\(\[|\[|\(|\{|>)([\s\S]*)$/);
  let id=tok, shape="rect", label=null;
  if(m){ id=m[1]; shape=MMDSH[m[2]]||"rect"; label=m[3].replace(/(\]\]|\)\)|\]\)|\]|\)|\})\s*$/,""); }
  else { id=tok.split(/\s/)[0]; }
  if(!/^[A-Za-z0-9_.-]+$/.test(id))return null;
  let n=nodes[id];
  if(!n){ n=nodes[id]={id:id,shape:shape,lines:_mmdLines(label==null?id:label),cls:cls}; order.push(id); }
  else { if(label!=null){ n.lines=_mmdLines(label); n.shape=shape; } if(cls)n.cls=cls; }
  return n;
}
const MMDARR=/^([\s\S]*?)\s*(-\.->|-\.-|={2,}>|={2,}|-{2,}>|--[xo]|-{2,})\s*(?:\|([^|]*)\|\s*)?/;
// Dispatch by diagram type — the shared seam every markdown surface calls through mdBlock.
// The order matters only where prefixes could overlap; keyword tests are anchored so they don't.
function mermaidSvg(src){ try{
  const s=(src||"").replace(/^\s*(?:%%.*\n)*/,"").trimStart();
  if(/^sequenceDiagram\b/i.test(s))          return _mermaidSeqSvg(src);
  if(/^stateDiagram(?:-v2)?\b/i.test(s))     return _mermaidStateSvg(src);
  if(/^classDiagram(?:-v2)?\b/i.test(s))     return _mermaidClassSvg(src);
  if(/^erDiagram\b/i.test(s))                return _mermaidErSvg(src);
  if(/^(?:journey|userJourney)\b/i.test(s))  return _mermaidJourneySvg(src);
  if(/^pie\b/i.test(s))                      return _mermaidPieSvg(src);
  if(/^quadrantChart\b/i.test(s))            return _mermaidQuadrantSvg(src);
  return _mermaidSvgFlow(src);
}catch(e){ return null; } }
function _mermaidSvgFlow(src){
  const nodes={}, order=[], edges=[], classes={}, assign={};
  let dir="TD", started=false;
  for(const rawline of (src||"").replace(/\r/g,"").split("\n")){
    let l=rawline.replace(/%%.*$/,"").trim();
    if(!l)continue;
    if(!started){
      const h=l.match(/^(?:flowchart|graph)(?:\s+(TD|TB|LR|RL|BT))?\b/i);
      if(!h)return null;                                   // not a flowchart → caller falls back to code
      dir=(h[1]||"TD").toUpperCase(); started=true;
      l=l.slice(h[0].length).trim(); if(!l)continue;
    }
    if(/^(subgraph\b|end\b|direction\b|linkStyle\b|style\b|click\b|accTitle\b|accDescr\b)/i.test(l))continue;
    const cd=l.match(/^classDef\s+(\S+)\s+(.*)$/i);
    if(cd){ cd[1].split(",").forEach(n=>{classes[n.trim()]=_mmdStyle(cd[2])}); continue; }
    const ca=l.match(/^class\s+([A-Za-z0-9_.,\s-]+?)\s+(\S+)\s*$/i);
    if(ca){ ca[1].split(",").forEach(n=>{assign[n.trim()]=ca[2]}); continue; }
    l=l.replace(/\s-{2,}\s+([^>|]+?)\s+-{2,}>/g," -->|$1|").replace(/\s-\.\s*([^>|]+?)\s*\.->/g," -.->|$1|");
    const seg=[], lab=[], sty=[]; let rest=l, m, guard=0;
    while((m=rest.match(MMDARR))&&guard++<32){ seg.push(m[1]); sty.push(m[2]); lab.push(m[3]||""); rest=rest.slice(m[0].length); }
    if(!seg.length){ _mmdNode(l,nodes,order); continue; }   // a bare node declaration
    seg.push(rest);
    for(let k=0;k<seg.length-1;k++){
      const a=_mmdNode(seg[k],nodes,order), b=_mmdNode(seg[k+1],nodes,order);
      if(a&&b)edges.push({a:a.id,b:b.id,label:lab[k].trim(),dash:sty[k].includes("."),thick:sty[k].includes("="),head:/[>xo]$/.test(sty[k])});
    }
  }
  const ids=order.filter(id=>nodes[id]);
  if(!started||!ids.length)return null;
  Object.keys(assign).forEach(id=>{ if(nodes[id])nodes[id].cls=assign[id]; });

  ids.forEach(id=>{ const n=nodes[id];
    n.w=Math.max(56,Math.max.apply(null,n.lines.map(t=>t.length))*MMDCW+MMDPX*2);
    n.h=n.lines.length*MMDLH+MMDPY*2;
    if(n.shape==="diamond"){ n.w+=26; n.h+=12; }
    if(n.shape==="circle"){ n.w=n.h=Math.max(n.w,n.h); }
  });
  const rank={}; ids.forEach(id=>rank[id]=0);
  for(let pass=0;pass<=ids.length;pass++){ let ch=false;
    edges.forEach(e=>{ if(rank[e.b]<rank[e.a]+1&&rank[e.a]+1<=ids.length){ rank[e.b]=rank[e.a]+1; ch=true; } });
    if(!ch)break;
  }
  const rows={}; ids.forEach(id=>{ (rows[rank[id]]=rows[rank[id]]||[]).push(id); });
  const keys=Object.keys(rows).map(Number).sort((a,b)=>a-b);
  const vert=(dir==="TD"||dir==="TB"||dir==="BT");
  // the gap after a rank has to hold that rank's edge labels: stacked (TD) or side by side (LR)
  const lab={}; edges.forEach(e=>{ if(e.label)(lab[rank[e.a]]=lab[rank[e.a]]||[]).push(e); });
  const gapOf=k=>{ const n=(lab[k]||[]).length; if(!n)return MMDGY;
    return vert?Math.max(MMDGY,26+22*n):Math.max(MMDGY,Math.max.apply(null,lab[k].map(e=>e.label.length*6+10))+22); };
  const gapAt={};
  let W=0,H=0,at=0;
  keys.forEach(k=>{
    const row=rows[k], gap=gapOf(k);
    if(vert){
      const rh=Math.max.apply(null,row.map(id=>nodes[id].h));
      let x=0; row.forEach(id=>{ const n=nodes[id]; n.x=x; n.y=at+(rh-n.h)/2; x+=n.w+MMDGX; });
      W=Math.max(W,x-MMDGX); gapAt[k]=at+rh; at+=rh+gap;
    }else{
      const rw=Math.max.apply(null,row.map(id=>nodes[id].w));
      let y=0; row.forEach(id=>{ const n=nodes[id]; n.y=y; n.x=at+(rw-n.w)/2; y+=n.h+MMDGX; });
      H=Math.max(H,y-MMDGX); gapAt[k]=at+rw; at+=rw+gap;
    }
    if(k===keys[keys.length-1]){ if(vert)H=at-gap; else W=at-gap; }
  });
  keys.forEach(k=>{ const row=rows[k];                       // centre each rank on the long axis
    if(vert){ const rw=row.reduce((s,id)=>s+nodes[id].w,0)+MMDGX*(row.length-1); row.forEach(id=>nodes[id].x+=(W-rw)/2); }
    else { const rh=row.reduce((s,id)=>s+nodes[id].h,0)+MMDGX*(row.length-1); row.forEach(id=>nodes[id].y+=(H-rh)/2); }
  });
  const P=18, sw=W+P*2, sh=H+P*2, g=[], labels=[];
  const seen={};
  edges.forEach(e=>{
    const a=nodes[e.a], b=nodes[e.b]; if(!a||!b)return;
    let x1,y1,x2,y2,c1,c2;
    if(vert){ x1=a.x+a.w/2; y1=a.y+a.h; x2=b.x+b.w/2; y2=b.y; c1=`${x1},${y1+Math.abs(y2-y1)/2}`; c2=`${x2},${y2-Math.abs(y2-y1)/2}`; }
    else { x1=a.x+a.w; y1=a.y+a.h/2; x2=b.x; y2=b.y+b.h/2; c1=`${x1+Math.abs(x2-x1)/2},${y1}`; c2=`${x2-Math.abs(x2-x1)/2},${y2}`; }
    g.push(`<path class="mmde${e.dash?" dash":""}${e.thick?" thick":""}" d="M${x1},${y1} C${c1} ${c2} ${x2},${y2}"${e.head?' marker-end="url(#mmdarrow)"':""}/>`);
    if(!e.label)return;
    // park the label in its rank's gap — one slot per label, so a fan-out's labels
    // ladder down the gap instead of piling onto each other or onto the target node
    const k=rank[e.a], j=(seen[k]=(seen[k]||0)+1)-1;
    let x,y;
    if(vert){ y=gapAt[k]+13+22*j; const t=y2===y1?0.5:Math.max(0,Math.min(1,(y-y1)/(y2-y1))); x=x1+(x2-x1)*t; }
    else { x=gapAt[k]+(gapOf(k)-2)/2; const t=x2===x1?0.5:Math.max(0,Math.min(1,(x-x1)/(x2-x1))); y=y1+(y2-y1)*t; }
    labels.push({x:x, y:y, w:e.label.length*6+10, text:e.label});
  });
  ids.forEach(id=>{ const n=nodes[id], st=classes[n.cls]||{};
    // inline style, not a fill= attribute: the .mmdn stylesheet rule would win over a
    // presentation attribute and silently drop every classDef colour
    const box=(st.fill?"fill:"+esc(st.fill)+";":"")+(st.stroke?"stroke:"+esc(st.stroke)+";":"");
    const bs=box?` style="${box}"`:"", tf=st.color?` style="fill:${esc(st.color)}"`:"";
    if(n.shape==="diamond"){
      const cx=n.x+n.w/2, cy=n.y+n.h/2;
      g.push(`<polygon class=mmdn points="${cx},${n.y} ${n.x+n.w},${cy} ${cx},${n.y+n.h} ${n.x},${cy}"${bs}/>`);
    } else {
      const rx=n.shape==="stadium"||n.shape==="circle"?n.h/2:(n.shape==="round"?12:6);
      g.push(`<rect class=mmdn x="${n.x}" y="${n.y}" width="${n.w}" height="${n.h}" rx="${rx}"${bs}/>`);
    }
    const top=n.y+n.h/2-(n.lines.length-1)*MMDLH/2+4;
    n.lines.forEach((t,j)=>g.push(`<text class=mmdt x="${(n.x+n.w/2).toFixed(1)}" y="${(top+j*MMDLH).toFixed(1)}"${tf}>${esc(t)}</text>`));
  });
  labels.forEach((l,j)=>{                                     // edge labels last: on top of the nodes, and nudged apart where they collide
    for(let tries=0;tries<8;tries++){
      const hit=labels.slice(0,j).some(o=>Math.abs(o.x-l.x)<(o.w+l.w)/2&&Math.abs(o.y-l.y)<20);
      if(!hit)break;
      l.y+=vert?20:-20;
    }
    g.push(`<rect class=mmdlb x="${(l.x-l.w/2).toFixed(1)}" y="${(l.y-9).toFixed(1)}" width="${l.w}" height="18" rx="4"/>`+
           `<text class=mmdlt x="${l.x.toFixed(1)}" y="${(l.y+4).toFixed(1)}">${esc(l.text)}</text>`);
  });
  return `<svg class=mmdsvg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${sw.toFixed(0)} ${sh.toFixed(0)}" width="${sw.toFixed(0)}" height="${sh.toFixed(0)}" role=img aria-label="diagram">`+
    `<defs><marker id=mmdarrow markerWidth="9" markerHeight="7" refX="8.5" refY="3.5" orient=auto><path d="M0,0 L9,3.5 L0,7 z"/></marker></defs>`+
    `<g transform="translate(${P},${P})" font-size="${MMDW}">${g.join("")}</g></svg>`;
}
// ---- Sequence-diagram sibling of _mermaidSvgFlow. Same zero-dep principle. Covers
// participant/actor decls, →/⇒/dashed/x/) message arrows, self-loops, Note over/left of/
// right of, alt/else/opt/loop/par/critical/break/rect blocks (nested — inner blocks
// tighten to the columns their events touch). Unknown lines are ignored so a stray
// mermaid extension doesn't kill the whole diagram. Autonumber/activate/deactivate skipped.
const MMSCW=6.9,MMSFS=13,MMSPH=30,MMSLANE=36,MMSSELF=52,MMSNPAD=10,MMSPX=14,MMSGAP=28,MMSBLKPAD=10,MMSMARGIN=22,MMSHEADGAP=18;
function _mmsLabel(s){return (s||"").replace(/<br\s*\/?>/gi," ").replace(/<\/?[a-z][^>]*>/gi,"").replace(/^\s*["'`]|["'`]\s*$/g,"").trim();}
function _mmsPart(pmap,order,id,label){
  if(!pmap[id]){ pmap[id]={id:id,label:label||id}; order.push(id); }
  else if(label&&pmap[id].label===pmap[id].id){ pmap[id].label=label; }
}
function _mermaidSeqSvg(src){
  const pmap={},order=[],events=[],stack=[]; let started=false;
  for(const raw of (src||"").replace(/\r/g,"").split("\n")){
    let l=raw.replace(/%%.*$/,"").trim(); if(!l)continue;
    if(!started){ if(!/^sequenceDiagram\b/i.test(l))return null;
      started=true; l=l.replace(/^sequenceDiagram\b\s*/i,""); if(!l)continue; }
    if(/^(autonumber|activate|deactivate|title|accTitle|accDescr|links|link|properties|details|box|end box)\b/i.test(l))continue;
    let m;
    if((m=l.match(/^(participant|actor)\s+([A-Za-z0-9_.-]+)(?:\s+as\s+(.+))?$/i))){
      _mmsPart(pmap,order,m[2],_mmsLabel(m[3])); continue; }
    if((m=l.match(/^Note\s+(over|left of|right of)\s+([^:]+?)\s*:\s*(.*)$/i))){
      const scope=m[1].toLowerCase().replace(/\s+/g,"_");
      const ids=m[2].split(",").map(s=>s.trim()).filter(Boolean);
      if(!ids.length)continue;
      ids.forEach(id=>_mmsPart(pmap,order,id,null));
      events.push({type:"note",scope:scope,ids:ids,text:_mmsLabel(m[3])}); continue; }
    if((m=l.match(/^(alt|opt|loop|par|critical|break|rect)\b\s*(.*)$/i))){
      events.push({type:"bstart",kind:m[1].toLowerCase(),cond:_mmsLabel(m[2])}); continue; }
    if((m=l.match(/^(?:else|and|option)\b\s*(.*)$/i))){
      events.push({type:"belse",cond:_mmsLabel(m[1])}); continue; }
    if(/^end\b\s*$/i.test(l)){ events.push({type:"bend"}); continue; }
    // messages: A->B / A-->B / A->>B / A-->>B / A-xB / A--xB / A-)B / A--)B.
    // The id charset forbids a trailing `-` (segment must end in a non-hyphen), so `CP-->>G`
    // parses as CP + `--` + `>>` + G, not as `CP-` + `-` + `>>` + G — a subtle greedy-`-` trap
    // that would otherwise turn every dashed-reply into an extra participant and drop the dash class.
    if((m=l.match(/^([A-Za-z0-9_.]+(?:-[A-Za-z0-9_.]+)*)\s*(-{1,2})(>{1,2}|[x)])[+-]?\s*([A-Za-z0-9_.]+(?:-[A-Za-z0-9_.]+)*)\s*:\s*(.*)$/))){
      _mmsPart(pmap,order,m[1],null); _mmsPart(pmap,order,m[4],null);
      events.push({type:"msg",from:m[1],to:m[4],dash:m[2].length===2,head:m[3],text:_mmsLabel(m[5])}); continue; }
    // unknown line — swallow rather than crash; keeps rendering robust to mermaid extensions
  }
  if(!started||!order.length)return null;

  const cols=order.map(id=>{ const n=pmap[id]; const w=Math.max(80,n.label.length*MMSCW+MMSPX*2);
    return {id:id,label:n.label,w:w}; });
  let cx=0; cols.forEach(c=>{ c.x=cx; c.cx=cx+c.w/2; cx+=c.w+MMSGAP; });
  const totalW=cx-MMSGAP; const colIx={}; cols.forEach((c,i)=>colIx[c.id]=i);

  const headBottom=MMSMARGIN+MMSPH; let y=headBottom+MMSHEADGAP;
  const blkStack=[];                                   // {ev,startY,minCol,maxCol,depth,elses:[]}
  events.forEach(ev=>{
    if(ev.type==="msg"){
      ev.y=y; y+=ev.from===ev.to?MMSSELF:MMSLANE;
      const a=colIx[ev.from],b=colIx[ev.to];
      blkStack.forEach(bl=>{ bl.minCol=Math.min(bl.minCol,a,b); bl.maxCol=Math.max(bl.maxCol,a,b); });
    } else if(ev.type==="note"){
      ev.y=y; ev.h=MMSPH; y+=ev.h+MMSNPAD;
      const idxs=ev.ids.map(id=>colIx[id]);
      blkStack.forEach(bl=>{ bl.minCol=Math.min.apply(null,[bl.minCol].concat(idxs));
                             bl.maxCol=Math.max.apply(null,[bl.maxCol].concat(idxs)); });
    } else if(ev.type==="bstart"){
      const bl={ev:ev,startY:y,minCol:cols.length,maxCol:-1,depth:blkStack.length,elses:[]};
      blkStack.push(bl); y+=22;                        // room for the label tab
    } else if(ev.type==="belse"){
      const bl=blkStack[blkStack.length-1]; if(bl){ ev.y=y; bl.elses.push({y:y,cond:ev.cond}); y+=22; }
    } else if(ev.type==="bend"){
      const bl=blkStack.pop(); if(bl){ ev.b=bl; ev.endY=y; y+=MMSBLKPAD; }
    }
  });
  const footTop=y+6; const H=footTop+MMSPH+MMSMARGIN; const W=totalW+MMSMARGIN*2;

  const blkOut=[],staticOut=[],noteOut=[],msgOut=[];
  // lifelines first (dashed, behind everything)
  cols.forEach(c=>staticOut.push(`<line class=mmsll x1="${c.cx.toFixed(1)}" y1="${headBottom}" x2="${c.cx.toFixed(1)}" y2="${footTop.toFixed(1)}"/>`));
  // participant boxes — mirrored top and bottom
  const drawPBox=yTop=>cols.forEach(c=>{
    staticOut.push(`<rect class=mmsp x="${c.x.toFixed(1)}" y="${yTop}" width="${c.w.toFixed(1)}" height="${MMSPH}" rx="4"/>`);
    staticOut.push(`<text class=mmspt x="${c.cx.toFixed(1)}" y="${(yTop+MMSPH/2+4).toFixed(1)}">${esc(c.label)}</text>`);
  });
  drawPBox(MMSMARGIN); drawPBox(footTop);

  events.forEach(ev=>{
    if(ev.type==="bend"&&ev.b){
      const bl=ev.b;
      const minC=bl.maxCol<0?0:bl.minCol, maxC=bl.maxCol<0?cols.length-1:bl.maxCol;
      const bx=cols[minC].x-MMSBLKPAD, bw=(cols[maxC].x+cols[maxC].w)-cols[minC].x+MMSBLKPAD*2;
      const by=bl.startY, bh=ev.endY-by;
      blkOut.push(`<rect class="mmsblk d${bl.depth}" x="${bx.toFixed(1)}" y="${by.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="4"/>`);
      const ttl=bl.ev.kind.toUpperCase()+(bl.ev.cond?"  "+bl.ev.cond:"");
      const tw=ttl.length*MMSCW+14;
      blkOut.push(`<rect class=mmsblkb x="${bx.toFixed(1)}" y="${by.toFixed(1)}" width="${tw.toFixed(1)}" height="18" rx="4"/>`);
      blkOut.push(`<text class=mmsblkt x="${(bx+tw/2).toFixed(1)}" y="${(by+13).toFixed(1)}">${esc(ttl)}</text>`);
      bl.elses.forEach(el=>{
        blkOut.push(`<line class=mmsblkls x1="${bx.toFixed(1)}" y1="${el.y.toFixed(1)}" x2="${(bx+bw).toFixed(1)}" y2="${el.y.toFixed(1)}"/>`);
        if(el.cond){ const et="ELSE  "+el.cond, etw=et.length*MMSCW+10;
          blkOut.push(`<rect class=mmsblkb x="${bx.toFixed(1)}" y="${el.y.toFixed(1)}" width="${etw.toFixed(1)}" height="18" rx="4"/>`);
          blkOut.push(`<text class=mmsblkt x="${(bx+etw/2).toFixed(1)}" y="${(el.y+13).toFixed(1)}">${esc(et)}</text>`);
        }
      });
    } else if(ev.type==="note"){
      const ixs=ev.ids.map(id=>colIx[id]).sort((a,b)=>a-b);
      let nx,nw;
      if(ev.scope==="over"){
        nx=cols[ixs[0]].cx-30;
        nw=cols[ixs[ixs.length-1]].cx-cols[ixs[0]].cx+60;
        nw=Math.max(nw,ev.text.length*MMSCW+MMSPX*2);
      } else if(ev.scope==="left_of"){
        nw=Math.max(80,ev.text.length*MMSCW+MMSPX*2);
        nx=cols[ixs[0]].cx-20-nw;
      } else {                                          // right_of
        nw=Math.max(80,ev.text.length*MMSCW+MMSPX*2);
        nx=cols[ixs[0]].cx+20;
      }
      // Note width already scales to the text (see the width computation above), so no truncation.
      noteOut.push(`<rect class=mmsnote x="${nx.toFixed(1)}" y="${ev.y.toFixed(1)}" width="${nw.toFixed(1)}" height="${ev.h}" rx="3"/>`);
      noteOut.push(`<text class=mmsnt x="${(nx+nw/2).toFixed(1)}" y="${(ev.y+ev.h/2+4).toFixed(1)}">${esc(ev.text)}</text>`);
    } else if(ev.type==="msg"){
      const a=cols[colIx[ev.from]], b=cols[colIx[ev.to]];
      const marker=ev.head===">>"?"mmsarrow":ev.head===">"?"mmsarrowo":ev.head==="x"?"mmsarrowx":"mmsarrowc";
      const dashCls=ev.dash?" dash":"";
      // Message text is emitted in full — no truncation. Real mermaid also lets
      // labels overflow the gap; the outer .mmd container is overflow-x:auto so a wide
      // diagram scrolls, and truncating here would silently drop information a search
      // over the modal expects to find.
      if(ev.from===ev.to){
        const cxs=a.cx, halfW=30, yMid=ev.y+14, yBot=ev.y+34;
        msgOut.push(`<path class="mmsm${dashCls}" d="M${cxs.toFixed(1)},${yMid.toFixed(1)} L${(cxs+halfW).toFixed(1)},${yMid.toFixed(1)} L${(cxs+halfW).toFixed(1)},${yBot.toFixed(1)} L${cxs.toFixed(1)},${yBot.toFixed(1)}" fill="none" marker-end="url(#${marker})"/>`);
        msgOut.push(`<text class=mmsmt x="${(cxs+halfW+6).toFixed(1)}" y="${(yMid+4).toFixed(1)}" text-anchor="start">${esc(ev.text)}</text>`);
      } else {
        const x1=a.cx, x2=b.cx, yTop=ev.y+18;
        msgOut.push(`<line class="mmsm${dashCls}" x1="${x1.toFixed(1)}" y1="${yTop.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${yTop.toFixed(1)}" marker-end="url(#${marker})"/>`);
        msgOut.push(`<text class=mmsmt x="${((x1+x2)/2).toFixed(1)}" y="${(yTop-5).toFixed(1)}">${esc(ev.text)}</text>`);
      }
    }
  });

  const defs=`<defs>`+
    `<marker id=mmsarrow markerWidth="9" markerHeight="7" refX="8.5" refY="3.5" orient=auto><path d="M0,0 L9,3.5 L0,7 z"/></marker>`+
    `<marker id=mmsarrowo markerWidth="9" markerHeight="7" refX="8.5" refY="3.5" orient=auto><path d="M0,0 L9,3.5 L0,7" fill="none" stroke-width="1.4"/></marker>`+
    `<marker id=mmsarrowx markerWidth="10" markerHeight="10" refX="5" refY="5" orient=auto><path d="M1,1 L9,9 M9,1 L1,9" fill="none" stroke-width="1.4"/></marker>`+
    `<marker id=mmsarrowc markerWidth="9" markerHeight="9" refX="8" refY="4.5" orient=auto><path d="M0,1 A4 4 0 0 1 8,4.5 A4 4 0 0 1 0,8" fill="none" stroke-width="1.4"/></marker>`+
    `</defs>`;
  return `<svg class=mmdsvg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W.toFixed(0)} ${H.toFixed(0)}" width="${W.toFixed(0)}" height="${H.toFixed(0)}" role=img aria-label="sequence diagram">`+
    defs+`<g transform="translate(${MMSMARGIN},0)" font-size="${MMSFS}">`+
    blkOut.join("")+staticOut.join("")+noteOut.join("")+msgOut.join("")+`</g></svg>`;
}

// ---- stateDiagram / stateDiagram-v2 → translate to flowchart syntax, then hand off to
// _mermaidSvgFlow. States are nodes, transitions are directed edges — semantically identical
// to a flowchart — so we get labelled edges, layered layout and (via classDef) themed
// start/end pseudostates for free. `[*]` becomes a small filled circle; `state "Long" as X`
// becomes an aliased node; composite `state Foo { ... }` blocks are flattened (the nested
// members render alongside the parent) so the diagram at least appears, even if the
// composite border is dropped — beats the raw fence, which was the alternative.
function _mermaidStateSvg(src){
  const lines=(src||"").replace(/\r/g,"").split("\n");
  let started=false, dir="TD", spN=0; const outL=[], psps=[];
  const psp=()=>{ const id=`__sp${spN++}`; psps.push(id); return id; };
  const nodeIdRe=/^(\[\*\]|[A-Za-z0-9_.-]+)$/;
  for(let raw of lines){
    let l=raw.replace(/%%.*$/,"").trim(); if(!l)continue;
    if(!started){
      const h=l.match(/^stateDiagram(?:-v2)?\b\s*(?:(TD|TB|LR|RL|BT))?\s*$/i);
      if(!h)return null;
      dir=(h[1]||"TD").toUpperCase(); started=true; continue;
    }
    // ignore lines the flow renderer can't use and mermaid-state's own decoration
    if(/^(note\b|hide\s|scale\b|accTitle|accDescr|classDef\b|class\s|link\b|click\b|style\b)/i.test(l))continue;
    if(/^direction\s+(TD|TB|LR|RL|BT)\b/i.test(l)){ dir=RegExp.$1.toUpperCase(); continue; }
    if(/^--\s*$/.test(l))continue;                     // composite-state separator
    if(/^\}\s*$/.test(l))continue;                     // closing brace of composite — flatten
    let m;
    // `state "Long label" as ID` — aliased state → single-quoted flowchart label preserves punctuation
    if((m=l.match(/^state\s+"([^"]+)"\s+as\s+([A-Za-z0-9_.-]+)\s*$/i))){
      outL.push(`${m[2]}["${m[1].replace(/"/g,"'")}"]`); continue;
    }
    // `state Name` or `state Name {` — bare declaration (flatten the opening brace)
    if((m=l.match(/^state\s+([A-Za-z0-9_.-]+)\s*\{?\s*$/i))){
      outL.push(m[1]); continue;
    }
    // Transition: `A --> B` or `A --> B : label`   (with optional whitespace / dotted arrow)
    if((m=l.match(/^(\[\*\]|[A-Za-z0-9_.-]+)\s*(-{2,}>|-\.->)\s*(\[\*\]|[A-Za-z0-9_.-]+)\s*(?::\s*(.+))?$/))){
      let a=m[1], b=m[3], arrow=m[2], label=(m[4]||"").trim();
      if(a==="[*]") a=psp();
      if(b==="[*]") b=psp();
      const arr=arrow==="-.->"?"-.->":"-->";
      // Edge label lives between pipes for the flowchart parser — strip `|` from the payload
      // so the parser can't misread the delimiter, and don't wrap in quotes (they'd render literally).
      if(label){ outL.push(`${a} ${arr}|${label.replace(/\|/g,"/")}| ${b}`); }
      else     { outL.push(`${a} ${arr} ${b}`); }
      continue;
    }
    // Bare state id on its own line (auto-declares it as a node)
    if(nodeIdRe.test(l) && l!=="[*]"){ outL.push(l); continue; }
    // Unknown line — swallow rather than kill the diagram (mirrors _mermaidSeqSvg)
  }
  if(!started||!outL.length)return null;
  const flow=[`flowchart ${dir}`, ...outL];
  if(psps.length){                                     // dot-style pseudostates: dark filled circle
    flow.push(`classDef ssp fill:#5b6474,stroke:#2b323e,color:#fff`);
    flow.push(`class ${psps.join(",")} ssp`);
    psps.forEach(id=>flow.push(`${id}(("·"))`));       // circle shape, tiny centre-dot label
  }
  return _mermaidSvgFlow(flow.join("\n"));
}

// ---- classDiagram → flowchart. Each class becomes a multi-line rectangle carrying its
// members (attributes + methods), and every relationship — inheritance, composition,
// aggregation, association, dependency, realisation — becomes a directed edge whose
// arrowhead points at the *base* class (mermaid draws A<|--B as B extending A, so we
// emit B → A). Cardinality / role labels ride the edge as its label. Internal attribute
// details (visibility markers, types) are preserved verbatim in the box.
function _mermaidClassSvg(src){
  const lines=(src||"").replace(/\r/g,"").split("\n");
  let started=false, curCls=null;
  const members={}, edges=[], seen=new Set();
  const touch=id=>{ if(!members[id]){ members[id]=[]; seen.add(id); } };
  for(let raw of lines){
    let l=raw.replace(/%%.*$/,"").trim(); if(!l)continue;
    if(!started){ if(!/^classDiagram(?:-v2)?\b/i.test(l))return null;
      started=true; continue; }
    if(/^(direction\b|namespace\b|link\b|click\b|style\b|cssClass\b|note\b|accTitle|accDescr)/i.test(l))continue;
    if(curCls){                                                       // inside `class X { ... }` block
      if(/^\}\s*$/.test(l)){ curCls=null; continue; }
      members[curCls].push(l.replace(/^[+#\-~]?\s*/, m=>m)); continue;
    }
    let m;
    if((m=l.match(/^class\s+([A-Za-z0-9_.]+)(?:\s*<<[^>]+>>)?\s*(\{)?\s*$/i))){
      touch(m[1]); if(m[2]) curCls=m[1]; continue;
    }
    // `ClassName : member text`  — attribute or method line
    if((m=l.match(/^([A-Za-z0-9_.]+)\s*:\s*(.+)$/))){
      touch(m[1]); members[m[1]].push(m[2].trim()); continue;
    }
    // Relationship: A <op> B  [: label]. Cardinality ("1", "*", "0..1") may sit before/after
    // each side; strip and preserve as label context. Supported ops:
    //   <|-- --|>   (inheritance)     *-- --*   (composition)   o-- --o   (aggregation)
    //   <..  ..>    (dep. realise)    <|..  ..|>  (realisation) --   ..   (link, no arrow)
    const relRe=/^([A-Za-z0-9_.]+)(?:\s+"([^"]*)")?\s*(<\|--|--\|>|<\|\.\.|\.\.\|>|\*--|--\*|o--|--o|<--|-->|<\.\.|\.\.>|--|\.\.)\s*(?:"([^"]*)"\s+)?([A-Za-z0-9_.]+)(?:\s*:\s*(.+))?$/;
    if((m=l.match(relRe))){
      const a=m[1], cardA=m[2]||"", op=m[3], cardB=m[4]||"", b=m[5], lab=(m[6]||"").trim();
      const reverse=["<|--","<--","<|..","<.."].includes(op);        // arrow lands on left side
      const from=reverse?b:a, to=reverse?a:b;
      const parts=[]; if(cardA) parts.push(reverse?cardB:cardA);
      if(lab) parts.push(lab);
      if(cardB) parts.push(reverse?cardA:cardB);
      touch(a); touch(b);
      edges.push({from,to,label:parts.filter(Boolean).join(" ")});
      continue;
    }
  }
  if(!started||!seen.size)return null;
  const flow=[`flowchart TD`];
  seen.forEach(id=>{
    const mems=(members[id]||[]).filter(Boolean);
    const label=mems.length?`${id}<br/>${mems.join("<br/>")}`:id;
    flow.push(`${id}["${label.replace(/"/g,"'")}"]`);
  });
  edges.forEach(e=>{
    // Same rule as the state renderer: don't quote the edge label — quotes would render literally
    if(e.label) flow.push(`${e.from} -->|${e.label.replace(/\|/g,"/")}| ${e.to}`);
    else        flow.push(`${e.from} --> ${e.to}`);
  });
  return _mermaidSvgFlow(flow.join("\n"));
}

// ---- erDiagram → flowchart. Entities are boxes carrying their attributes; the cardinality
// shorthand (`||--o{`) rides the edge label alongside the verb so the reader still sees
// "one-to-many" (or its symbolic equivalent) without a dedicated marker library.
function _mermaidErSvg(src){
  const lines=(src||"").replace(/\r/g,"").split("\n");
  let started=false, curEnt=null;
  const attrs={}, edges=[], seen=new Set();
  const touch=id=>{ if(!attrs[id]){ attrs[id]=[]; seen.add(id); } };
  for(let raw of lines){
    let l=raw.replace(/%%.*$/,"").trim(); if(!l)continue;
    if(!started){ if(!/^erDiagram\b/i.test(l))return null;
      started=true; continue; }
    if(curEnt){
      if(/^\}\s*$/.test(l)){ curEnt=null; continue; }
      // an attribute line is: `type name [PK|FK|UK] [ "comment" ]` — keep the whole thing
      attrs[curEnt].push(l.replace(/\s+/g," ")); continue;
    }
    if(/^(accTitle|accDescr)/i.test(l))continue;
    let m;
    if((m=l.match(/^([A-Za-z0-9_-]+)\s*\{\s*$/))){ touch(m[1]); curEnt=m[1]; continue; }
    // Relationship: NAME  <card><arrow><card>  NAME  [: verb]
    //   valid cardinality bookends: |o  o|  ||  }o  o{  }|  |{
    if((m=l.match(/^([A-Za-z0-9_-]+)\s+([|o}]{1,2})(--|\.\.)([|o{]{1,2})\s+([A-Za-z0-9_-]+)\s*(?::\s*(.+))?$/))){
      const a=m[1], cardA=m[2], line=m[3], cardB=m[4], b=m[5], verb=(m[6]||"").trim();
      touch(a); touch(b);
      const readable={"||":"one","|o":"zero-or-one","o|":"zero-or-one","}o":"zero-or-more","o{":"zero-or-more","}|":"one-or-more","|{":"one-or-more"};
      const card=`${readable[cardA]||cardA} → ${readable[cardB]||cardB}`;
      const label=verb?`${verb} · ${card}`:card;
      edges.push({from:a,to:b,label,dash:line==="."});
      continue;
    }
  }
  if(!started||!seen.size)return null;
  const flow=[`flowchart LR`];
  seen.forEach(id=>{
    const at=(attrs[id]||[]).filter(Boolean);
    const label=at.length?`${id}<br/>${at.join("<br/>")}`:id;
    flow.push(`${id}["${label.replace(/"/g,"'")}"]`);
  });
  edges.forEach(e=>{
    // Same rule as the other translators: no quote-wrap on edge labels — they'd render literally.
    const arr=e.dash?"-.->":"-->";
    if(e.label) flow.push(`${e.from} ${arr}|${e.label.replace(/\|/g,"/")}| ${e.to}`);
    else        flow.push(`${e.from} ${arr} ${e.to}`);
  });
  return _mermaidSvgFlow(flow.join("\n"));
}

// ---- journey → flowchart. Each `section` becomes a header node, and every task under it
// becomes a chained node carrying its happiness score (1-5) as a face emoji. Sections
// render as separate horizontal chains so the reader sees each phase as its own row.
function _mermaidJourneySvg(src){
  const lines=(src||"").replace(/\r/g,"").split("\n");
  let started=false, secN=0, taskN=0, curSec=null;
  const outL=[], secIds=[];
  // ponytail: a 5-dot meter, not emoji faces. This string is interpolated into
  // mermaid's own ["..."] label syntax, so ico()'s double-quoted SVG would end
  // the label early and corrupt the DSL -- plain ●/○ carry the score safely.
  const face=s=>(s>=1&&s<=5)?"●".repeat(s)+"○".repeat(5-s):"·";
  for(let raw of lines){
    let l=raw.replace(/%%.*$/,"").trim(); if(!l)continue;
    if(!started){ if(!/^(journey|userJourney)\b/i.test(l))return null;
      started=true; continue; }
    if(/^title\s/i.test(l))continue;
    let m;
    if((m=l.match(/^section\s+(.+)$/i))){
      const sid=`__sec${secN++}`; secIds.push(sid); curSec={id:sid,prev:sid};
      outL.push(`${sid}["${m[1].replace(/"/g,"'")}"]`); continue;
    }
    // task line: `TaskName : score : actor1, actor2`
    if((m=l.match(/^(.+?)\s*:\s*(\d+)\s*:\s*(.+)$/))){
      if(!curSec)continue;
      const name=m[1].trim(), score=parseInt(m[2],10), actors=m[3].trim();
      const tid=`__tk${taskN++}`;
      const label=`${name.replace(/"/g,"'")}<br/>${face(score)} ${score}<br/>${actors.replace(/"/g,"'")}`;
      outL.push(`${tid}["${label}"]`);
      outL.push(`${curSec.prev} --> ${tid}`);
      curSec.prev=tid; continue;
    }
  }
  if(!started||!outL.length)return null;
  const flow=[`flowchart LR`, ...outL];
  if(secIds.length){
    flow.push(`classDef jsec fill:#334155,stroke:#334155,color:#f8fafc`);
    flow.push(`class ${secIds.join(",")} jsec`);
  }
  return _mermaidSvgFlow(flow.join("\n"));
}

// ---- pie → dedicated small SVG (no flowchart reuse — a proportional slice with a percent
// legend is nothing the flow layout would give). Colours cycle a fixed palette so a
// repeated diagram stays visually stable; slice text goes to the legend, not the arc, so
// long labels don't overflow the wedge.
const MPIE_C=["#5b8def","#f59e0b","#22c55e","#a78bfa","#ec4899","#14b8a6","#ef4444","#eab308","#0ea5e9","#f97316"];
function _mermaidPieSvg(src){
  const lines=(src||"").replace(/\r/g,"").split("\n");
  let started=false, title="", slices=[];
  for(let raw of lines){
    let l=raw.replace(/%%.*$/,"").trim(); if(!l)continue;
    if(!started){
      const h=l.match(/^pie(?:\s+showData)?\s*(?:title\s+(.+))?$/i);
      if(!h)return null;
      if(h[1]) title=h[1].trim(); started=true; continue;
    }
    let m;
    if((m=l.match(/^title\s+(.+)$/i))){ title=m[1].trim(); continue; }
    if((m=l.match(/^"([^"]*)"\s*:\s*([0-9.]+)\s*$/))){
      slices.push({label:m[1], value:parseFloat(m[2])}); continue;
    }
  }
  if(!started||!slices.length)return null;
  const total=slices.reduce((s,x)=>s+x.value,0); if(total<=0)return null;
  const R=90, cx=110, cy=118;
  const arcs=[]; let angle=-Math.PI/2;
  slices.forEach((s,i)=>{
    const sweep=(s.value/total)*Math.PI*2;
    const x1=cx+R*Math.cos(angle), y1=cy+R*Math.sin(angle);
    const x2=cx+R*Math.cos(angle+sweep), y2=cy+R*Math.sin(angle+sweep);
    const large=sweep>Math.PI?1:0, fill=MPIE_C[i%MPIE_C.length];
    // Guard: a single-slice pie can't be drawn as an arc — render the full circle instead
    if(slices.length===1){ arcs.push(`<circle class=mmdn cx="${cx}" cy="${cy}" r="${R}" fill="${fill}"/>`); }
    else { arcs.push(`<path class=mmdn d="M${cx},${cy} L${x1.toFixed(1)},${y1.toFixed(1)} A${R},${R} 0 ${large} 1 ${x2.toFixed(1)},${y2.toFixed(1)} Z" fill="${fill}" stroke-width="1.5"/>`); }
    angle+=sweep;
  });
  const legX=225; let legY=32;
  const legend=slices.map((s,i)=>{
    const pct=(s.value/total*100).toFixed(1), fill=MPIE_C[i%MPIE_C.length];
    const row=`<rect x="${legX}" y="${legY-11}" width="14" height="14" fill="${fill}" rx="3"/>`+
              `<text class=mmdt x="${legX+20}" y="${legY+0}" text-anchor="start">${esc(s.label)} — ${pct}%</text>`;
    legY+=22; return row;
  }).join("");
  const W=Math.max(430, legX + 40 + Math.max.apply(null, slices.map(s=>s.label.length*7+70)));
  const H=Math.max(240, legY+16);
  const t=title?`<text class=mmdt x="${(W/2).toFixed(1)}" y="22" font-weight="700" font-size="14">${esc(title)}</text>`:"";
  return `<svg class=mmdsvg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role=img aria-label="pie chart">`+
    t + arcs.join("") + legend + `</svg>`;
}

// ---- quadrantChart → dedicated small SVG. Axes carry their labels, each quadrant its
// title, points drop as labelled dots at their [x,y] in the [0,1]² space (0,0 is bottom-left).
function _mermaidQuadrantSvg(src){
  const lines=(src||"").replace(/\r/g,"").split("\n");
  let started=false, title="", xAxis="", yAxis="", quads=["","","",""], points=[];
  for(let raw of lines){
    let l=raw.replace(/%%.*$/,"").trim(); if(!l)continue;
    if(!started){ if(!/^quadrantChart\b/i.test(l))return null;
      started=true; continue; }
    let m;
    if((m=l.match(/^title\s+(.+)$/i))){ title=m[1].trim(); continue; }
    if((m=l.match(/^x-axis\s+(.+)$/i))){ xAxis=m[1].trim(); continue; }
    if((m=l.match(/^y-axis\s+(.+)$/i))){ yAxis=m[1].trim(); continue; }
    if((m=l.match(/^quadrant-([1-4])\s+(.+)$/i))){ quads[parseInt(m[1],10)-1]=m[2].trim(); continue; }
    // point: `Label: [0.3, 0.7]`  (label may be quoted; values accept a leading `-` so a
    // rogue out-of-range coordinate still parses — the render pass clamps to the axes).
    if((m=l.match(/^"?([^":]+?)"?\s*:\s*\[\s*(-?[0-9.]+)\s*,\s*(-?[0-9.]+)\s*\]\s*$/))){
      points.push({label:m[1].trim(), x:parseFloat(m[2]), y:parseFloat(m[3])}); continue;
    }
  }
  if(!started)return null;
  const P=44, W=520, H=380, ix=P, iy=32+P, iw=W-P*2, ih=H-P*2-32;
  const cx=ix+iw/2, cy=iy+ih/2;
  const parts=[];
  if(title) parts.push(`<text class=mmdt x="${(W/2).toFixed(1)}" y="22" font-weight="700" font-size="14">${esc(title)}</text>`);
  // outer box + quadrant divider lines
  parts.push(`<rect class=mmdn x="${ix}" y="${iy}" width="${iw}" height="${ih}" fill="none"/>`);
  parts.push(`<line class=mmde x1="${cx.toFixed(1)}" y1="${iy}" x2="${cx.toFixed(1)}" y2="${(iy+ih).toFixed(1)}"/>`);
  parts.push(`<line class=mmde x1="${ix}" y1="${cy.toFixed(1)}" x2="${(ix+iw).toFixed(1)}" y2="${cy.toFixed(1)}"/>`);
  // quadrant labels (top-right=1, top-left=2, bottom-left=3, bottom-right=4 per mermaid docs)
  const qc=[{x:cx+iw/4,y:iy+ih/4},{x:cx-iw/4,y:iy+ih/4},{x:cx-iw/4,y:cy+ih/4},{x:cx+iw/4,y:cy+ih/4}];
  quads.forEach((q,i)=>{ if(q) parts.push(`<text class=mmdt x="${qc[i].x.toFixed(1)}" y="${qc[i].y.toFixed(1)}" font-size="12">${esc(q)}</text>`); });
  // axis labels
  if(xAxis) parts.push(`<text class=mmdt x="${cx.toFixed(1)}" y="${(iy+ih+26).toFixed(1)}" font-size="12">${esc(xAxis)}</text>`);
  if(yAxis){
    const ty=(cy).toFixed(1), tx=(ix-18).toFixed(1);
    parts.push(`<text class=mmdt x="${tx}" y="${ty}" font-size="12" transform="rotate(-90 ${tx} ${ty})">${esc(yAxis)}</text>`);
  }
  // points — y is inverted (mermaid's 0 is at bottom, SVG's is at top)
  points.forEach(pt=>{
    const px=ix+Math.max(0,Math.min(1,pt.x))*iw;
    const py=iy+ih-Math.max(0,Math.min(1,pt.y))*ih;
    parts.push(`<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="5" fill="#5b8def"/>`);
    parts.push(`<text class=mmdt x="${(px+9).toFixed(1)}" y="${(py+4).toFixed(1)}" text-anchor="start" font-size="11">${esc(pt.label)}</text>`);
  });
  return `<svg class=mmdsvg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role=img aria-label="quadrant chart">`+
    parts.join("") + `</svg>`;
}

// ---- Mermaid → REAL rendering, lazily vendored (product owner approved this one
// dependency; conventions rule 2: committed vendor file, loaded lazily, never at page
// load). The hand-rolled SVG renderers above (mermaidSvg() and its _mermaid*Svg()
// helpers) are NOT dead code — mdBlock() still renders every mermaid fence with them
// FIRST, synchronously, so the page is correct immediately: offline, before the
// ~3.4MB vendored asset loads, or if mermaid.js throws on syntax it doesn't recognise.
// renderMermaid() below then upgrades that fallback IN PLACE once the real library is
// available — mermaid wins whenever it loads and succeeds; the hand-rolled SVG (or, in
// the Control Room's inline diagram card, the node-pill row) wins otherwise, forever,
// on that one render. ONE renderer for BOTH UIs: app.js and every web/ext_*.js file
// are concatenated into a single <script> tag by page.py's build_page() (verified —
// index.html:186 is exactly one script tag holding the page's JS placeholder, which
// build_page() fills with read("app.js") + read_ext(".js"), sorted), so a plain
// top-level function declared here is a global
// both this file's mdBlock()/renderMdView()/openText() AND ext_cr_detail.js's
// entryHtml()/renderTimelineEntries() can call directly by name — no second
// implementation, per conventions rule 4.
let _mermaidAssetPromise=null;
function _loadMermaidAssets(){
  if(_mermaidAssetPromise) return _mermaidAssetPromise;
  _mermaidAssetPromise=new Promise((resolve,reject)=>{
    if(window.mermaid){ resolve(); return; }   // already loaded (2nd diagram)
    const s=document.createElement("script");
    s.src="/vendor/mermaid.min.js";
    s.onload=()=>resolve();
    s.onerror=()=>reject(new Error("failed to load /vendor/mermaid.min.js"));
    document.head.appendChild(s);
  });
  return _mermaidAssetPromise;
}
// UTF-8-safe base64 — used to smuggle a diagram's raw source through a data-* attribute
// (mdBlock/entryHtml build plain HTML strings, not DOM nodes with closures, so the
// source can't just be held in memory). Plain btoa()/atob() are Latin1-only, hence the
// encodeURIComponent/decodeURIComponent round-trip.
function _mmdEncodeSrc(s){ try{ return btoa(unescape(encodeURIComponent(s||""))); }catch(e){ return ""; } }
function _mmdDecodeSrc(b){ try{ return decodeURIComponent(escape(atob(b||""))); }catch(e){ return ""; } }
// Theme derived from the app's OWN CSS custom properties — never a hardcoded palette
// (conventions rule 5, "server owns policy, client renders it", applied to theme: read
// the ONE existing source of truth for whichever scope `el` sits in, don't invent a
// second palette). Two token vocabularies exist side by side in this app: the classic
// UI's --app/--text/--card/--line3/--muted/... (app.css :root / html.light, this
// file's own mermaidSvg() CSS already keys off these) and the Control Room's
// --surface-*/--text-*/--line-* (ext_cr.css .tracker-next / .tracker-next.is-dark).
// getComputedStyle(el) already resolves through whichever ancestor set those
// variables for the CURRENT theme (light/dark, or Control Room's own toggle on
// #nextRoot) — this only needs to pick the right variable NAMES for the scope `el`
// sits in, mirroring ext_vt.js's _xtermTheme(el).
function _mermaidThemeVars(el){
  const node=el||document.documentElement;
  const isNext=!!(node.closest && node.closest(".tracker-next"));
  const cs=getComputedStyle(node);
  const v=(name,fallback)=>{ const val=cs.getPropertyValue(name); return val?val.trim():fallback; };
  if(isNext){
    return {
      background: v("--surface-raised","#FFFFFF"),
      primaryColor: v("--surface-top","#FBFAF7"),
      primaryTextColor: v("--text-primary","#1E1B17"),
      primaryBorderColor: v("--line-default","#CFC7B7"),
      lineColor: v("--line-strong","#A89C8B"),
      secondaryColor: v("--surface-sunken","#F4F1E8"),
      tertiaryColor: v("--surface-note","#F7F4EA"),
      textColor: v("--text-primary","#1E1B17"),
    };
  }
  return {
    background: v("--app","#0c0f15"),
    primaryColor: v("--card","#0e121a"),
    primaryTextColor: v("--text","#e6edf3"),
    primaryBorderColor: v("--line3","#2c333f"),
    lineColor: v("--muted","#8b98a8"),
    secondaryColor: v("--side","#0a0d12"),
    tertiaryColor: v("--raised","#131a24"),
    textColor: v("--text","#e6edf3"),
  };
}
let _mermaidRenderSeq=0;
let _mermaidQueue=Promise.resolve();  // serialises mermaid.initialize()+render() pairs:
                                       // mermaid's config is process-global, so two
                                       // renders in flight at once (e.g. classic +
                                       // Control Room diagrams upgrading together) could
                                       // otherwise theme-clobber each other mid-render.
// THE shared renderer both UIs call: async function renderMermaid(code, el). Lazy-loads
// the vendored bundle on first use (memoized above, exactly like ext_vt.js's own
// _loadXtermAssets()), (re-)initialises mermaid with the CURRENT caller's theme, renders
// `code`, and injects the resulting SVG into `el` wrapped in the SAME `.mmd` card class
// the hand-rolled renderer already uses (app.css's `.mmd{background:var(--side);...}` —
// reused, not duplicated). Resolves `false` — touching `el` NOT AT ALL — if the asset
// fails to load or mermaid.js throws on this source, so whatever fallback markup was
// already sitting in `el` (hand-rolled SVG, unsupported-fence code block, or the
// Control Room's node-pill row) is exactly what stays visible.
async function renderMermaid(code, el){
  if(!el || !code) return false;
  const run=()=>_loadMermaidAssets().then(()=>{
    if(!window.mermaid) return false;
    window.mermaid.initialize({startOnLoad:false, securityLevel:"strict", theme:"base", themeVariables:_mermaidThemeVars(el)});
    const id="mmd-live-"+(_mermaidRenderSeq++);
    return window.mermaid.render(id, code).then(res=>{
      el.innerHTML=`<div class=mmd>${res.svg}</div>`;
      el.classList.add("mmd-live");
      return true;
    });
  }).catch(()=>false);
  const p=_mermaidQueue.then(run, run);
  _mermaidQueue=p.catch(()=>{});
  return p;
}
// Scans `root` (defaults to the whole document) for every diagram slot mdBlock()/
// ext_cr_detail.js's entryHtml() emitted — `.mmd-slot[data-mmd-src]`, holding the
// base64'd raw mermaid source — and upgrades each to the real render. Called once right
// after the HTML carrying them is injected (renderMdView/openText below, and
// ext_cr_detail.js's renderTimelineEntries), and again on every `themechange` so an
// already-live diagram repaints in the new palette instead of staying stuck in the old
// one (renderMermaid() is idempotent to call again — it just re-renders and replaces).
function upgradeMermaidIn(root){
  (root||document).querySelectorAll(".mmd-slot[data-mmd-src]").forEach(slot=>{
    const src=_mmdDecodeSrc(slot.getAttribute("data-mmd-src"));
    if(src) renderMermaid(src, slot);
  });
}
document.addEventListener("themechange", ()=>upgradeMermaidIn(document));

function ago(sec){sec=Math.max(0,sec|0);if(sec<60)return sec+"s ago";if(sec<3600)return(sec/60|0)+"m ago";if(sec<86400)return(sec/3600|0)+"h ago";return(sec/86400|0)+"d ago"}
function base(p){return (p||"").split("/").pop()}
// One plain-TEXT source-of-truth for the words (no markup, ever) -- SRC (the HTML label used by
// renderSide()'s tiles/rows) is built FROM this, so the two can never drift. Any consumer that
// needs the word ALONE (no icon glyph) -- e.g. ext_cr_board.js's toolLabel() -- calls srcText(),
// never regex-strips SRC's HTML (that was the bug: stripping `<svg ...>`/`<span ...>` markup with
// a `^\S+\s*` regex leaves the tag's OWN attributes behind as literal text whenever the icon is
// more than one whitespace-free token, e.g. `class="ico ico-glyph" aria-hidden="true">CLI`).
const SRC_ICON={"claude-desktop":"desktop","cli":"keyboard","sdk-cli":"gear","claude-vscode":"copy","auggie":"diamond","augment-vscode":"diamond","augment-cursor":"diamond"};
const SRC_TEXT={"claude-desktop":"Desktop","cli":"CLI","sdk-cli":"SDK","claude-vscode":"VS Code","auggie":"Auggie","augment-vscode":"Augment (VS Code)","augment-cursor":"Augment (Cursor)"};
const srcText=v=>SRC_TEXT[v]||v||"";
const SRC={}; for(const k in SRC_TEXT) SRC[k]=ico(SRC_ICON[k])+" "+SRC_TEXT[k];
const srcLabel=v=>SRC[v]||v||"";
const CIRC=2*Math.PI*51; // progress-ring circumference

let sessions=[], searchResults=null, searchTruncated=false;
let liveOnly=uiState.get('liveOnly',false);   // thin accessor over uiState -- see the store above
// The sidebar's clock: set from /api/list's X-Server-Now header on every poll, so
// live/done here is computed from the SAME clock the detail pane uses (its `now`
// field, server-stamped too) -- never the browser's own Date.now(), which drifts on
// a phone/tablet over a tunnel or on any desktop with clock skew (conventions rule 5:
// server owns policy, client renders it -- one clock for liveness, not two).
let listNow=Date.now()/1000;   // seeded before the first poll lands; overwritten immediately after
const LIVE=300/*__LIVE_WINDOW__*/; // seconds a session stays "live"; page.py serves config.LIVE_WINDOW here on every page load (300 = default, and the bundle's value)
// SHARED SEAM (parity requirement: "the session markers/pinned and other pieces of
// information must be same in both the UIs"): the ONE place "is this session still
// working" is decided. A session is working when its own foreground turn hasn't
// closed (`!s.ended`) OR it has background agents active right now (`s.bg`) — either
// half true means WORKING, live-gated so a long-stale session doesn't count. Classic's
// sessionRow() status badge AND the control room's ext_cr_board.js `isWorking()` (which
// feeds sessionState/triageCounts/railRow) both call this — defining it twice is exactly
// how the two views disagreed before (ext_cr_board.js got the bg-aware fix, app.js didn't).
function isSessionWorking(s,live){ return !!live && (!s.ended || !!s.bg || !!s.shells_running); }
window.isSessionWorking=isSessionWorking;
const EXT=[];   // feature modules (web/ext_*.js) push a fn(d); called at the end of every render
// Live terminal count for the sidebar's "Manage terminals" badge, read off /api/list's
// X-Term-Count response header (same header-not-body trick as X-Server-Now above -- see
// aitracker/server.py's _term_count() for why). null = the server omitted the header (terminal
// feature off, or gated off without TRACKER_AUTH) -- a feature module renders that as NO badge,
// never as "0". Server owns the policy; this file only carries the number, never re-derives it.
let termCount=null;
// Read-only tunnel view, read off /api/list's X-Read-Only response header (server owns the policy and
// enforces it with 403s; this flag only hides controls that would be refused anyway).
let trackerReadOnly=false;
const SIDE_EXT=[];   // feature modules push a fn(); called after every SIDEBAR poll (loadSide),
                      // unlike EXT above which only fires while a session is selected (render(d))
function hl(text,q){
  const e=esc(text); if(!q)return e;
  const re=new RegExp("("+q.replace(/[.*+?^${}()|[\]\\]/g,"\\$&")+")","ig");
  return e.replace(re,"<b>$1</b>");
}
let selEntry=null;   // last list row seen for the selected session — pin it so a poll can't drop it
// Sidebar scroll, mirrored into uiState's 'scroll' field (keyed by pane name) so it survives not
// just a same-render poll (the live DOM scrollTop already does that) but classic being hidden and
// re-shown, or a page reload. Prefer the live DOM value when the pane is mounted and scrolled;
// fall back to what was last persisted otherwise.
function _sidebarScroll(){
  const sl=$("slist");
  // A mounted element's scrollTop of 0 is a real, current value -- `sl.scrollTop` is FALSY at 0,
  // so checking truthiness (the old bug) falls through to whatever was last persisted and a
  // genuine scroll-to-top can never stick. Check for the element's EXISTENCE instead, and always
  // prefer it: this also means a remote (storage-event) scroll value can never fight a tab whose
  // list is actually mounted -- the local DOM wins unconditionally whenever it's there.
  if(sl) return sl.scrollTop;
  return (uiState.get('scroll',{})||{}).slist??0;
}
function _saveSidebarScroll(v){
  const st=uiState.get('scroll',{})||{};
  if(st.slist===v) return;
  uiState.set('scroll',Object.assign({},st,{slist:v}));
}
let _renderingSide=false;   // re-entrancy guard: see the 'groupsOpen' uiState notify below and the
                              // prune-triggered _persistGroups() further down in this function --
                              // either can synchronously re-enter renderSide() mid-pass, whose nested
                              // DOM write would just be overwritten when the outer pass finishes.
function renderSide(){
  if(_renderingSide) return;
  _renderingSide=true;
  try{
  const now=listNow;   // server clock (see listNow above) -- every live/done check below flows from this one value
  const sl=$("slist"), sc=_sidebarScroll();   // preserve scroll: a background poll (or a hide/show) must not yank the list to the top
  if(searchResults!==null){       // search mode: show matches instead of the full list
    const q=$("q").value.trim();
    const byId=new Map(sessions.map(x=>[x.id,x]));
    $("livecount").textContent=`${searchResults.length} match${searchResults.length==1?"":"es"}`;
    $("slist").innerHTML=searchResults.length?searchResults.map(s=>{
      const live=now-s.mtime<LIVE;
      return `<div class="sitem ${s.id===cur?'active':''}" data-sid="${esc(s.id)}" onclick="pick('${s.id}')" title="${esc(s.title||'')}">`+
        `<div class=srow1><span class="dot ${live?'live':''}"></span><span class=nm>${s.agent?ico('agent')+' ':''}${esc(s.title||s.project||s.id.slice(0,8))}</span>`+
        `${(byId.get(s.id)||{}).unread?'<span class="unread-mark" title="Unread" aria-label="Unread"></span>':''}`+
        `<button type="button" class="ren unread-action" onclick="markSessionUnread(event,'${s.id}')" title="Mark unread" aria-label="Mark unread">${ico('note')}</button>`+
        `<span class=ren onclick="renameSession(event,'${s.id}')" title="Rename">${ico('edit')}</span></div>`+
        `<div class=smeta><span class=proj>${esc(s.project)}</span>${s.inQuery?' · <span class=smatch>your query</span>':''} · <span>${s.matches}×</span>${wrapperChipHtml((byId.get(s.id)||{}).wrapper)}</div>`+
        (s.snippet?`<div class=ssnip>${hl(s.snippet,q)}</div>`:"")+
        `</div>`;
    }).join(""):`<div class=empty>no sessions match “${esc(q)}”</div>`;
    if(searchTruncated) $("slist").innerHTML += '<div class=empty>More results — refine your search.</div>';
    if(sl){ sl.scrollTop=sc; _saveSidebarScroll(sc); }
    return;
  }
  const liveN=sessions.filter(s=>now-s.mtime<LIVE).length;
  const lc=$("livecount");
  lc.innerHTML=liveOnly?`${liveN} live ${ico('close')}`:`${liveN} live`;
  lc.title=liveOnly?"Showing live only — click to show all":"Click to show live sessions only";
  lc.classList.toggle("on",liveOnly);
  const found=sessions.find(s=>s.id===cur); if(found)selEntry=found;
  let shown=liveOnly?sessions.filter(s=>now-s.mtime<LIVE):sessions;
  // never let the selected session fall off (top-N cap or live filter) — pin it so the selection persists
  if(cur && !shown.some(s=>s.id===cur) && selEntry && selEntry.id===cur) shown=[selEntry,...shown];
  // Nest each background-agent (SDK) session under its originating session (server attributes it
  // by worktree + who was live when it spawned). Orphans — no such parent in view — fall into a
  // per-repo/sandbox bucket so nothing is hidden. Both parent rows and buckets collapse by default.
  const shownIds=new Set(shown.map(s=>s.id));
  const kids={}, buckets={}, items=[];
  shown.forEach(s=>{
    // a pinned agent floats to the top like any pinned session — don't bury it in nesting/buckets
    if(!s.pinned && s.agent && s.parentId && shownIds.has(s.parentId)){ (kids[s.parentId]||(kids[s.parentId]=[])).push(s); return; }
    if(!s.pinned && s.agent && s.group){ (buckets[s.group]||(buckets[s.group]={key:s.group,label:s.groupLabel||s.group,kids:[]})).kids.push(s); return; }
    items.push({t:"s",mtime:s.mtime,s,pinned:s.pinned});
  });
  // parents carry their children; a live agent bubbles its parent up the recency sort. Collapse re-runs
  // of the same agent (same task) so the count isn't inflated — one row per task, ×N runs, newest opens.
  items.forEach(it=>{ if(it.t==="s" && kids[it.s.id]){ it.kids=collapseAgents(kids[it.s.id]);
    it.mtime=Math.max(it.mtime,...it.kids.map(k=>k.mtime)); }});
  Object.values(buckets).forEach(b=>{
    b.kids=collapseAgents(b.kids);
    b.mtime=Math.max(...b.kids.map(k=>k.mtime));
    b.live=b.kids.filter(k=>now-k.mtime<LIVE).length;
    items.push({t:"g",mtime:b.mtime,b,pinned:false});
  });
  items.sort((a,b)=>(b.pinned?1:0)-(a.pinned?1:0) || b.mtime-a.mtime);   // pinned first, then newest (matches the server)
  // Auto-expand the selected agent's container ONCE per selection change — covers page-load restore,
  // not just click, and uses the same `shown`-derived nesting the render does (so the live filter can't
  // point it at the wrong container). Fires once (guarded by autoExpandedFor) so the chevron stays
  // collapsible and this never persists — no localStorage growth from rendering.
  if(cur && cur!==autoExpandedFor){
    const cs=shown.find(x=>x.id===cur);
    if(cs && cs.agent){ const k=(cs.parentId&&shownIds.has(cs.parentId))?"sess:"+cs.parentId:cs.group; if(k)expandedGroups.add(k); }
    autoExpandedFor=cur;
  }
  // prune persisted keys for sessions/groups that no longer exist, so agrpOpen can't grow without bound
  const liveGroups=new Set(sessions.filter(s=>s.agent&&s.group).map(s=>s.group)), liveIds=new Set(sessions.map(s=>s.id));
  let pruned=false;
  for(const k of [...expandedGroups]){ if(!(k.startsWith("sess:")?liveIds.has(k.slice(5)):liveGroups.has(k))){ expandedGroups.delete(k); pruned=true; } }
  if(pruned) _persistGroups();
  const kidsBlock=ks=>`<div class=agrpkids>${ks.slice().sort((x,y)=>y.mtime-x.mtime).map(k=>sessionRow(k,now)).join("")}</div>`;
  const hasPin=items.some(x=>x.pinned); let _sec=null;   // Pinned / Recent section labels (only when there are pins)
  const secDiv=it=>{ if(!hasPin)return ""; const s=it.pinned?"pin":"recent"; if(s===_sec)return ""; _sec=s; return `<div class=secband>${s==="pin"?ico('pin')+" Pinned":"Recent"}</div>`; };
  $("slist").innerHTML=items.length?items.map(it=>{
    const _d=secDiv(it);
    if(it.t==="s"){
      if(!it.kids) return _d+sessionRow(it.s,now);
      const gk="sess:"+it.s.id, open=expandedGroups.has(gk);
      const liveK=it.kids.filter(k=>now-k.mtime<LIVE).length;
      return _d+sessionRow(it.s,now,{gk,open,n:it.kids.length,live:liveK})+(open?kidsBlock(it.kids):"");
    }
    const b=it.b, open=expandedGroups.has(b.key);
    return _d+`<div class="agrp ${open?'open':''}">`+
      `<div class=agrphdr onclick="toggleGroup('${encodeURIComponent(b.key)}')" title="${esc(b.key)}">`+
        `<span class=agrpchev>${open?ico('chevron-down'):ico('chevron')}</span><span class=agrpname>${ico('agent')} Agents · ${esc(b.label)}</span>`+
        `<span class=agrpn>${b.live?b.live+" live / ":""}${b.kids.length}</span></div>`+
      (open?kidsBlock(b.kids):"")+
      `</div>`;
  }).join(""):`<div class=empty>${liveOnly?"no live sessions":"no sessions"}</div>`;
  if(sl){ sl.scrollTop=sc; _saveSidebarScroll(sc); }
  } finally { _renderingSide=false; }
}
// one session row — shared by the flat list, agent-group children, and expandable parents.
// ex (optional) = {gk,open,n,live}: this session originated N agents; render an expander + count.
// Model marker (classic sidebar row + session header): the server's model_label as the same
// .cr-model-chip the control room uses; raw id in the tooltip.
const modelChipHtml=(label,id)=>`<span class=cr-model-chip title="${esc(id||"").replace(/"/g,"&quot;")}">${esc(label)}</span>`;
// The server owns the wrapper label; an absent label stays absent on every surface.
function wrapperChipParts(w){
  if(!w)return null;
  return {text:w.name||"wrapper?",title:[w.path,w.note,w.error].filter(Boolean).join(" · "),
    cls:"wrapchip conf-"+(w.confidence||"guess")+(w.error?" err":"")};
}
function wrapperChipHtml(w){
  const p=wrapperChipParts(w);
  return p?`<span class="${esc(p.cls).replace(/"/g,"&quot;")} wrapchip-mini" title="${esc(p.title).replace(/"/g,"&quot;")}">${esc(p.text)}</span>`:"";
}
function wrapperChipEl(w){
  const p=wrapperChipParts(w); if(!p)return null;
  const e=document.createElement("span"); e.className=p.cls+" wrapchip-mini"; e.title=p.title; e.textContent=p.text; return e;
}
function paintWrapperChip(el,w,sid,silent){
  if(!el)return;
  const p=wrapperChipParts(w); el.hidden=!p; el.textContent=p?p.text:""; el.title=p?p.title:""; el.className=p?p.cls:"wrapchip";
  if(p){el.dataset.sessionId=sid||"";el.dataset.wrapperPath=w.path||"";el.dataset.silentGateway=silent?"1":"";}
  else{delete el.dataset.sessionId;delete el.dataset.wrapperPath;delete el.dataset.silentGateway;}
}
window.wrapperChipHtml=wrapperChipHtml; window.wrapperChipEl=wrapperChipEl; window.paintWrapperChip=paintWrapperChip;
function sessionRow(s,now,ex){
  const live=now-s.mtime<LIVE;
  const label=s.title||s.project||s.id.slice(0,8);
  const bits=[`<span class=proj>${s.title?esc(s.project):s.id.slice(0,8)}</span>`];
  if(s.source)bits.push(srcLabel(s.source));
  bits.push(ago(now-s.mtime));
  if(s.model_label)bits.push(modelChipHtml(s.model_label,s.model));
  if(s.wrapper)bits.push(wrapperChipHtml(s.wrapper));
  const chev=ex?`<span class="agtoggle${ex.open?' open':''}" onclick="toggleGroup('${encodeURIComponent(ex.gk)}');event.stopPropagation()" title="${ex.open?'Collapse':'Expand'} agent sessions">${ico('agent')}</span>`:"";
  const kidchip=ex?` · <span class=agentbadge title="agent sessions this one spawned">${ico('agent')} ${ex.live?ex.live+" live / ":""}${ex.n} agent${ex.n==1?"":"s"}</span>`:"";
  // in-transcript background agents (Task/Workflow) running now — they spawn no separate session, so this is their only sidebar cue
  const bgchip=s.bg?` · <span class="agentbadge live" title="${s.bg} background agent${s.bg==1?'':'s'} running now">${ico('agent')} ${s.bg} running</span>`:"";
  // background SHELLS running now — same treatment as bgchip just above (owner ruling: shells
  // must surface "in the similar fashion like the agents", not just fix isSessionWorking).
  // `ico('keyboard')` is the SAME glyph the detail drawer already uses for shells (see the
  // bgchip('...shells'...) chip built in render()), so this doesn't invent a new icon.
  const shchip=s.shells_running?` · <span class="agentbadge live" title="${s.shells_running} background shell${s.shells_running==1?'':'s'} running now">${ico('keyboard')} ${s.shells_running} running</span>`:"";
  // a parent row: clicking the title toggles its agents too (not just the agent-toggle button) while still opening it
  const onclick=ex?`pickToggle('${s.id}','${encodeURIComponent(ex.gk)}')`:`pick('${s.id}')`;
  const noteTotal=s.note_total == null ? (s.note_count||0) : s.note_total;
  const noteBadge=noteTotal?`<span class=notebadge title="${noteTotal} note${noteTotal==1?'':'s'}">${ico('note')}${noteTotal}</span>`:"";
  // open flag count (server-owned, from flags.json) — without it a flag on a session you aren't
  // looking at is invisible, which is how two of them sat unnoticed.
  const flagBadge=s.open_flags?`<span class=flagbadge title="${s.open_flags} open flag${s.open_flags==1?'':'s'}">${ico('flag')}${s.open_flags}</span>`:"";
  // compact todo progress ("N/M"), mirroring the control room's railTodoLabel (ext_cr_board.js)
  // so the SAME shared todo_done/todo_total fields (already on the session-list dict for both
  // providers — providers/claude.py, providers/auggie.py — via registry.py's shared seam) also
  // surface on classic's row, not just the detail-pane progress ring. No todos (absent or 0) ->
  // render nothing, never "0/0"/"undefined".
  const todoBadge=(typeof s.todo_total==="number"&&s.todo_total>0)?`<span class=todobadge title="${s.todo_done||0} of ${s.todo_total} todos done">${s.todo_done||0}/${s.todo_total}</span>`:"";
  // GAP CLOSE (cross-view uniformity): `fail_cmd` rides the SHARED list dict for
  // every provider — registry.py sets it on every session — and the control room
  // has rendered it as a "failing" state since it landed. The classic sidebar read
  // it ZERO times, so a session whose last command failed was simply invisible in
  // one of the two UIs. Same badge idiom as the flag/note counts beside it, and the
  // same 'x' glyph the control room's own failing tiles use.
  const failBadge=s.fail_cmd?`<span class=failbadge title="last command failed: ${esc(s.fail_cmd)}">${ico('x')} fail</span>`:"";
  // end-state: waiting on your answer (wins, even while still live) > completed its last run.
  // "done" is gated to the live window (a session that JUST finished) — not every stale idle
  // session — so the checkmark marks fresh completions instead of flooding the list green.
  // Gated with `!isSessionWorking(s,live)` (the SAME shared predicate the control room's
  // isWorking() calls) so a session with background agents still running never shows
  // "✓ done" / the green `.sitem.done` row here while the board calls it "working" —
  // that cross-view disagreement is the parity bug this closes.
  const status=s.waiting?"waiting":((s.ended&&live&&!isSessionWorking(s,live))?"done":"");
  const statusBadge=status==="waiting"
    ?`<span class="statusbadge waiting" title="waiting for your answer — respond in the session">${ico('hourglass')} answer</span>`
    :status==="done"?`<span class="statusbadge done" title="completed its last run">${ico('check')} done</span>`:"";
  return `<div class="sitem ${s.id===cur?'active':''}${s.pinned?' pinned':''}${s.agent?' agentrow':''}${ex?' hasagents':''}${status?' '+status:''}${s.open_flags?' flagged':''}" data-sid="${esc(s.id)}" onclick="${onclick}" title="${esc((s.prompt||s.title||'(no prompt)')+'\n'+(s.cwd||''))}">`+
    `<div class=srow1>${chev}<span class="dot ${live?'live':''}"></span><span class=nm>${s.agent?ico('agent')+' ':''}${esc(label)}</span>`+
    `${s.unread?'<span class="unread-mark" title="Unread" aria-label="Unread"></span>':''}${statusBadge}${failBadge}${flagBadge}${noteBadge}${todoBadge}`+
    (s._runs>1?`<span class="agentbadge runs" title="ran ${s._runs}× — collapsed; opens the latest">×${s._runs}</span>`:"")+
    `<span class="pin${s.pinned?' on':''}" onclick="togglePin(event,'${s.id}')" title="${s.pinned?'Unpin':'Pin to top'}">${ico('pin')}</span>`+
    `<button type="button" class="ren unread-action" onclick="markSessionUnread(event,'${s.id}')" title="Mark unread" aria-label="Mark unread">${ico('note')}</button>`+
    `<span class=ren onclick="renameSession(event,'${s.id}')" title="Rename this session">${ico('edit')}</span></div>`+
    `${s.headline?'<div class=shline>'+hlHtml(s.headline,true)+'</div>':''}`+
    `<div class=smeta>${s.agent?'<span class=agentbadge>'+ico('agent')+' Agent</span> · ':''}${bits.join(" · ")}${kidchip}${bgchip}${shchip}</div></div>`;
}
// collapse agent sessions that are re-runs of the same task (first prompt) into one row, newest as
// representative, with _runs=N — so a finding re-executed 12× shows once, not twelve times.
function collapseAgents(arr){
  const by=new Map();
  for(const s of arr){
    const key=s.prompt||s.title||s.id, g=by.get(key);
    if(!g){ by.set(key,Object.assign({},s,{_runs:1})); }
    else { const r=g._runs+1; if(s.mtime>=g.mtime)Object.assign(g,s); g._runs=r; }
  }
  return [...by.values()];
}
// One-time migration onto the shared store: if groupsOpen was never set there but the old
// per-view localStorage["agrpOpen"] key has a value from before this store existed, seed
// groupsOpen from it so nobody loses their expanded agent groups.
if(uiState.get('groupsOpen',null)===null){
  let legacy=null;
  try{ legacy=JSON.parse(localStorage.getItem("agrpOpen")||"null"); }catch(e){ legacy=null; }
  uiState.set('groupsOpen',Array.isArray(legacy)?legacy:[]);
}
function _persistGroups(){ uiState.set('groupsOpen',[...expandedGroups]); }
let expandedGroups=new Set(uiState.get('groupsOpen',[]));
let autoExpandedFor=null;   // last selection we auto-expanded a container for (fires once per change)
function toggleGroup(k){
  k=decodeURIComponent(k);
  if(expandedGroups.has(k))expandedGroups.delete(k); else expandedGroups.add(k);
  _persistGroups();   // uiState.set('groupsOpen',...) notifies the subscriber below SYNCHRONOUSLY,
                       // which already re-renders on this exact change -- an explicit renderSide()
                       // here would just double-render (and, mid-render elsewhere, be a re-entrant
                       // call caught by _renderingSide instead).
}
// clicking an originating session's title both opens it and toggles its agent list
function pickToggle(id,encGk){
  const k=decodeURIComponent(encGk);
  if(expandedGroups.has(k))expandedGroups.delete(k); else expandedGroups.add(k);
  _persistGroups();
  pick(id);   // pick() re-renders
}
function toggleLiveOnly(){uiState.set('liveOnly',!liveOnly);}   // subscriber below flips liveOnly + re-renders
// Reflect a uiState change made elsewhere (another tab via the 'storage' event today; the
// control room once it migrates onto this store) into classic's own render, even while classic
// is hidden behind the other view -- so switching back to it shows the up-to-date state instead
// of what classic itself last wrote.
uiState.subscribe(function(key,value){
  if(key==='liveOnly'){ liveOnly=!!value; renderSide(); }
  else if(key==='groupsOpen'){ expandedGroups=new Set(Array.isArray(value)?value:[]); renderSide(); }
  else if(key==='query'){
    const qEl=$("q"), v=value||"";
    if(qEl && qEl.value!==v) qEl.value=v;
    // Keep what's ON SCREEN consistent with what's in the box. The old code stopped at syncing the
    // input, so a remote query change left the STALE searchResults array (and its "N matches" count)
    // on screen while hl() highlighted the NEW term over the OLD hits. Lower-blast-radius fix: drop
    // the stale results rather than re-running the search from here -- re-running would mean firing
    // a network request from a passive subscriber, and would need its own argument that doSearch()'s
    // own uiState.set('query',q) call can't loop back into this same subscriber (it can't: q is
    // already equal, so set() no-ops -- but that's exactly the kind of reasoning this path avoids
    // needing at all by simply not calling doSearch() here).
    if(searchResults!==null){ searchResults=null; renderSide(); }
  }
  else if(key==='sid'){
    const v=value||"";
    // Guard doubles as the anti-reentrancy check: track() (below) mirrors its OWN selection into
    // uiState via `uiState.set('sid',cur)` AFTER already updating `cur` -- so that local-origin
    // notify always arrives here with value===cur already, and returns immediately without calling
    // track() again. Only a genuinely remote change (value differs from this tab's `cur`) proceeds.
    if(v===cur) return;
    const sidEl=$("sid");
    if(sidEl){
      sidEl.value=v;
      track();   // updates cur, mirrors the legacy localStorage["sid"] key (ext_cr_board.js reads
                 // it directly) and restarts polling for the newly-selected session
      renderSide();
    }
  }
});
// In-flight guard: /api/list can be slow (cold cache, load). Without this, setInterval keeps
// firing every 5s regardless of whether the previous call finished, and slow calls stack up
// unboundedly, eating the browser's 6-socket-per-host budget until nothing else on the page can
// load (see the bug this guards against, described where the poller is registered). A single
// boolean caps loadSide() at 1 in-flight request — no backoff needed, since 1 is already small
// relative to the 6-socket budget and a plain guard recovers immediately once a call returns,
// slow or not. sideBusy is cleared in `finally` so a rejected/erroring fetch can't wedge it stuck.
// Keep response bodies only in page memory; HTTP caches still receive no-store.
// Return a response-shaped object so pollers continue consuming fresh headers and errors.
const _jsonCache=new Map(), _jsonLatest=new Map();
let _jsonSerial=0;
async function cachedJSON(url,options={}){
  const previous=_jsonCache.get(url), serial=++_jsonSerial;
  _jsonLatest.set(url,serial);
  const headers=new Headers(options.headers||{});
  if(previous)headers.set('If-None-Match',previous.etag);
  try {
    const res=await fetch(url,Object.assign({},options,{headers}));
    if(res.status===304){
      if(!previous)throw new Error('304 without cached body');
      const data=JSON.parse(previous.body), now=res.headers.get('X-Server-Now');
      if(data&&typeof data==='object'&&!Array.isArray(data)&&Object.prototype.hasOwnProperty.call(data,'now')&&now!==null) data.now=Number(now);
      return {ok:true,status:200,headers:res.headers,json:async()=>data};
    }
    let data;
    try { data=await res.json(); }
    catch(e) { return {ok:res.ok,status:res.status,headers:res.headers,json:async()=>{throw e}}; }
    const tag=res.headers.get('ETag');
    if(res.ok&&tag&&_jsonLatest.get(url)===serial){
      _jsonCache.delete(url); _jsonCache.set(url,{etag:tag,body:JSON.stringify(data)});
      while(_jsonCache.size>50)_jsonCache.delete(_jsonCache.keys().next().value);
    }
    return {ok:res.ok,status:res.status,headers:res.headers,json:async()=>data};
  } finally { if(_jsonLatest.get(url)===serial)_jsonLatest.delete(url); }
}
window.cachedJSON=cachedJSON;
const LIST_POLL_MS=5000/*__LIST_POLL_MS__*/, LIST_GAP_MS=15000/*__LIST_GAP_MS__*/, LIST_STREAM_POLL_MS=15000/*__LIST_STREAM_POLL_MS__*/;
const HIDDEN_RECOVERY_MS=60000/*__HIDDEN_RECOVERY_MS__*/, LIST_FAILURE_COUNT=2/*__LIST_FAILURE_COUNT__*/;
const LIST_SLOW_START_MS=20000/*__LIST_SLOW_START_MS__*/;
// Navigation timing captures the original page hash before the first list poll, including
// a restart between the HTML response and that poll. Older browsers fall back to first list.
function initialPageHash(){
  try { const nav=performance.getEntriesByType("navigation")[0], entry=nav&&nav.serverTiming&&nav.serverTiming.find(x=>x.name==="pagehash"); return entry&&entry.description||null; } catch(e){return null;}
}
let listFailures=0, failureSince=0, pageHash=initialPageHash(), pageChanged=false, slept=false;
let lastListTick=Date.now(), hiddenAt=null, lastRecovery=0;
function recoveryBanner(message, reload){
  const box=$("recovery-banner"), text=$("recovery-message"), button=$("recovery-reload");
  if(!box||box.id!=="recovery-banner"||!text||!button)return;
  text.textContent=message; button.hidden=!reload; box.hidden=!message;
}
function listFailed(error){
  if(!listFailures)failureSince=Date.now();
  listFailures++;
  if(listFailures>=LIST_FAILURE_COUNT){
    const slow=Date.now()-failureSince>=LIST_SLOW_START_MS;
    recoveryBanner(slow?"Slow start… "+String(error&&error.message||error):"Server not answering — restarting?",false);
  }
}
function listRecovered(res){
  const h=res.headers.get("X-Page-Hash"), ss=res.headers.get("X-Server-Started");
  if(h){ if(pageHash===null)pageHash=h; else if(h!==pageHash)pageChanged=true; }
  if(ss && (h || serverStarted===null || ss===serverStarted)){
    if(serverStarted!==null&&ss!==serverStarted && !pageChanged && typeof toast==="function")toast("Server restarted","");
    serverStarted=ss;
  }
  listFailures=0; failureSince=0;
  if(pageChanged)recoveryBanner("A new version is available.",true);
  else if(slept){slept=false; recoveryBanner("",false);}
  else recoveryBanner("",false);
}
function recoverAfterPause(){
  lastListTick=Date.now(); lastRecovery=lastListTick; slept=true;
  recoveryBanner("Connection recovered after a pause.",true);
  if(window.CR&&typeof window.CR.recoverStreams==="function")window.CR.recoverStreams();
  if(typeof poll==="function")poll();
  loadSide();
}
function sideTick(){
  const now=Date.now(), gap=now-lastListTick; lastListTick=now;
  // The stream slows the timer from 5s to 15s; allow the same extra delay before
  // treating that longer interval as sleep, rather than flagging every normal tick.
  if(document.visibilityState!=="hidden" && gap>LIST_GAP_MS+(eventStreamOpen?LIST_STREAM_POLL_MS-LIST_POLL_MS:0))recoverAfterPause(); else loadSide();
}
document.addEventListener("visibilitychange",()=>{
  if(document.visibilityState==="hidden")hiddenAt=Date.now();
  else { const gap=hiddenAt===null?0:Date.now()-Math.max(hiddenAt,lastRecovery); hiddenAt=null; if(gap>HIDDEN_RECOVERY_MS)recoverAfterPause(); }
});
let sideBusy=false;
let agentJobSeen=null;
// /api/list's X-Agent-Job header ("<id>:<action>" while a background agent job runs, and for 60 s after): an alias
// proxy_cycle this page did not start is surfaced once per job id (the server's own job.step toast, then its summary).
function noteAgentJob(h){
  const m=/^(\d+):(.+)$/.exec(h||"");
  if(!m||m[2]!=="proxy_cycle"||agentJobSeen===m[1])return;
  agentJobSeen=m[1];
  try {if(window.agentAnnounceJob)window.agentAnnounceJob(+m[1])}catch(e){}   // (space before the brace: the in-flight-guard test measures from the first unspaced try-brace)
}
// server-decided read-only view; defensive so a bare response can't break the poller. NB: the try below keeps
// a space before its brace on purpose -- the in-flight-guard test measures from the first unspaced try-brace after sideBusy.
function applyReadOnly(res){
  try {trackerReadOnly=res.headers.get("X-Read-Only")==="1";document.documentElement.classList.toggle("tracker-readonly",trackerReadOnly);}catch(e){}
  noteAgentJob(res.headers.get("X-Agent-Job"));   // same response, read beside X-Read-Only (kept out of loadSide's guarded try)
}
function applyListHeaders(res){
  const t=res.headers.get("X-Server-Now"); if(t)listNow=+t;
  const st=res.headers.get("X-Snapshot-TTL"); if(st!==null)snapTtlMin=+st;
  applyReadOnly(res);
  return !res.headers.get("X-Page-Hash") && serverRestarted(res);
}
async function loadSide(){
  if(sideBusy)return;
  sideBusy=true;
  try{
    const res=await cachedJSON("/api/list");
    if(res.ok===false)throw new Error("HTTP "+res.status);
    const tc=res.headers.get("X-Term-Count"); termCount=tc!==null?+tc:null;
    if(applyListHeaders(res))return;
    sessions=await res.json();
    if(typeof listRecovered==="function")listRecovered(res);
  }catch(e){if(typeof listFailed==="function")listFailed(e);return}
  finally{sideBusy=false;}
  renderSide();
  SIDE_EXT.forEach(f=>{try{f()}catch(e){console.error("side ext render",e)}});
  loadFlags();   // flags were only fetched by poll(), i.e. never until a session was selected
  try{loadPending();}catch(e){}   // fire-and-forget: never delays or fails the 5s poll
}
let serverStarted=null;
// every open tab reloads after a server restart, not just the one that pressed Update
function serverRestarted(res){
  const ss=res.headers.get("X-Server-Started");
  if(!ss)return false;
  if(serverStarted===null){serverStarted=ss;return false}
  if(ss===serverStarted)return false;
  if(_typing())return false;   // keep serverStarted stale: the next poll with nothing being typed reloads
  serverStarted=ss; location.reload(); return true;
}
// a focused text field, or any textarea holding unsent text, defers the reload-after-restart (no banner)
function _typing(){
  const a=document.activeElement;
  if(a&&(a.tagName==="INPUT"||a.tagName==="TEXTAREA"||a.isContentEditable))return true;
  return Array.from(document.querySelectorAll("textarea")).some(t=>t.value&&t.value.trim());
}
// Fast path: when the picked row is already in the DOM, move the active mark instead of rebuilding the
// whole sidebar (~200ms at 1000 sessions). Returns false when the row is absent (collapsed agent group,
// top-N cap, live filter) so pick() falls back to renderSide(), whose auto-expand then fires.
function sideMarkActive(id){
  const l=$("slist"), q=typeof CSS!=="undefined"&&CSS.escape?CSS.escape(id):id, row=l&&l.querySelector('.sitem[data-sid="'+q+'"]');
  if(!row) return false;
  l.querySelectorAll(".sitem.active").forEach(e=>e.classList.remove("active"));
  row.classList.add("active");
  // the two pieces of renderSide's bookkeeping a skipped render would otherwise leave behind
  const found=sessions.find(s=>s.id===id); if(found) selEntry=found;
  // the row is visible, so its container is already open. Not in search mode: renderSide returns
  // before auto-expand there, so the expand must still run when the search is cleared.
  if(searchResults===null) autoExpandedFor=id;
  return true;
}
let seenTimer=null, seenTarget=null;
function scheduleSeen(id, eligible){
  seenTarget=id?{id,eligible}:null;
  if(seenTimer!==null)clearTimeout(seenTimer);
  seenTimer=null;
  if(!id||trackerReadOnly||document.visibilityState!=="visible")return;
  seenTimer=setTimeout(async()=>{
    seenTimer=null;
    if(trackerReadOnly||document.visibilityState!=="visible"||!eligible())return;
    try{const res=await fetch("/api/seen",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({session:id,read:true})});if(res.ok)loadSide();}catch(e){}
  },2000);
}
async function markSessionUnread(e,id){
  if(e)e.stopPropagation();
  if(trackerReadOnly)return;
  if(seenTimer!==null){clearTimeout(seenTimer);seenTimer=null;}
  try{const res=await fetch("/api/seen",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({session:id,read:false})});if(res.ok)loadSide();}catch(e){}
}
window.scheduleSeen=scheduleSeen; window.markSessionUnread=markSessionUnread;
document.addEventListener("visibilitychange",()=>{if(document.visibilityState==="visible"&&seenTarget&&seenTarget.eligible())scheduleSeen(seenTarget.id,seenTarget.eligible);});
function pick(id){$("sid").value=id;track();sideMarkActive(id)||renderSide();closeDrawer();
  const classic=document.querySelector(".app");
  if(classic&&!classic.hidden&&typeof window.scheduleSeen==="function")window.scheduleSeen(id,()=>cur===id&&!classic.hidden);
}   // renderSide auto-expands the selected agent's container; closeDrawer no-ops off-phone
// mobile Sessions drawer (phones only; CSS gates the affordances to ≤600px)
function toggleDrawer(){document.querySelector(".app").classList.toggle("draweropen");}
function closeDrawer(){document.querySelector(".app").classList.remove("draweropen");}
// ---- Background-work drawer (agents + shells, relocated off the main column) ----
let bgTab="agents";
function openBgDrawer(tab){ bgTab=tab||bgTab; const d=$("bgdrawer"); if(!d)return; d.setAttribute("data-tab",bgTab); d.classList.add("open"); const sc=$("bgscrim"); if(sc)sc.classList.add("show"); setBgTabUI(); }
function setBgTab(tab){ bgTab=tab; const d=$("bgdrawer"); if(d)d.setAttribute("data-tab",tab); setBgTabUI(); }
function setBgTabUI(){ const a=$("bgtab_agents"),s=$("bgtab_shells"); if(a)a.classList.toggle("on",bgTab==="agents"); if(s)s.classList.toggle("on",bgTab==="shells"); }
function closeBgDrawer(){ const d=$("bgdrawer"); if(d)d.classList.remove("open"); const sc=$("bgscrim"); if(sc)sc.classList.remove("show"); }
async function doSearch(){
  const q=$("q").value.trim();
  if(!q){clearSearch();return}
  uiState.set('query',q);   // shared with the control room's own search state
  $("qclear").style.display="";
  $("slist").innerHTML="<div class=empty>searching…</div>";
  try{
    const response=await fetch("/api/search?q="+encodeURIComponent(q));
    const hits=await response.json();
    if($("q").value.trim()!==q) return;
    searchResults=hits;
    searchTruncated=!!(response.headers && response.headers.get('X-Search-Truncated')==='1');
  }
  catch(e){if($("q").value.trim()!==q) return;searchResults=[];searchTruncated=false}
  renderSide();
}
function clearSearch(){searchResults=null;searchTruncated=false;$("q").value="";$("qclear").style.display="none";uiState.set('query','');renderSide();}

// in-session search — find text across THIS session's narration/prompts/files/commands/todos.
// Server searches the full parsed detail (both providers, one endpoint); each hit carries full
// text so a click opens the existing modal (diff/output for files/commands, text otherwise).
let dHits=null, dSid=null, dTimer=null;
const DKIND={narration:ico('chat')+" narration",prompt:ico('keyboard')+" prompt",file:ico('file')+" file",command:"$ command",todo:ico('circle')+" todo"};
function doDetailSearch(){ clearTimeout(dTimer); dTimer=setTimeout(runDetailSearch,180); }
async function runDetailSearch(){
  const q=$("dq").value.trim();
  $("dqclear").style.display=q?"":"none";
  if(!q||!cur){ dHits=null; $("dsc").textContent=""; $("dresults").style.display="none"; return; }
  $("dresults").style.display="";
  $("dresults").innerHTML="<div class=empty>searching…</div>";
  try{ const r=await sessJSON(`/api/session_search?id=${encodeURIComponent(cur)}&q=${encodeURIComponent(q)}`); if(r===STALE)return; dHits=r.hits||[]; }
  catch(e){ dHits=[]; }
  renderDetailSearch(q);
}
function renderDetailSearch(q){
  if(dHits===null){ $("dsc").textContent=""; $("dresults").style.display="none"; return; }
  $("dresults").style.display="";
  $("dsc").textContent=dHits.length?`${dHits.length} match${dHits.length==1?"":"es"}`:"";
  if(!dHits.length){ $("dresults").innerHTML=`<div class=empty>no matches for “${esc(q)}” in this session</div>`; return; }
  $("dresults").innerHTML=dHits.map((h,i)=>
      `<div class="item dsr clk" onclick="openHit(${i})"><span class=dsrk>${DKIND[h.kind]||h.kind}</span>`+
      `<span class=dsrt>${h.t?ago(Math.floor(listNow)-Date.parse(h.t)/1000):""}</span>`+
      `<div class=dsrsnip>${dhl(h.snippet,q)}</div><span class=chev>›</span></div>`).join("");
}
function openHit(i){
  const h=dHits[i]; if(!h)return;
  if(h.kind==="file"){ const j=curFiles.findIndex(f=>f.path===h.text); if(j>=0)return openDiff(j); }
  if(h.kind==="command"){ const j=curCmds.findIndex(c=>c.cmd===h.text); if(j>=0)return openCmd(j); }
  openText(DKIND[h.kind]?DKIND[h.kind].replace(/^(?:<svg[\s\S]*?<\/svg>|\S+)\s*/,""):h.kind, h.t?tago(h.t):"", h.text);
}
function clearDetailSearch(){ $("dq").value=""; dHits=null; $("dqclear").style.display="none"; $("dsc").textContent=""; $("dresults").style.display="none"; }
function toggleDetailSearch(){   // header 🔍 reveals/hides the full-width search card, like the flag card
  const c=$("dsearchcard"); if(!c)return;
  const show=c.style.display==="none";
  c.style.display=show?"":"none";
  const b=$("dsearchbtn"); if(b)b.classList.toggle("on",show);
  if(show){ c.scrollIntoView({behavior:"smooth",block:"nearest"}); $("dq").focus(); }
  else clearDetailSearch();
}
function dhl(s,q){   // highlight matched terms inside an escaped snippet
  let out=esc(s);
  q.trim().split(/\s+/).forEach(t=>{ if(t){ const re=new RegExp("("+t.replace(/[.*+?^${}()|[\]\\]/g,"\\$&")+")","ig"); out=out.replace(re,"<mark>$1</mark>"); } });
  return out;
}
async function renameSession(e,id){
  e.stopPropagation();
  const s=sessions.find(x=>x.id===id)||{};
  const t=prompt("Rename session (leave blank for the auto title):", s.title||"");
  if(t===null)return;
  const r=await fetch("/api/title",{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({session:id,title:t})});
  // title-local-only nudge: `synced` (server-owned) says whether /rename was typed
  // into the attached Claude CLI. When it wasn't, paintTitleNote()'s note already
  // says so on the next poll — the toast here is just the positive confirmation.
  let synced=false;
  try{synced=(await r.json()).synced===true;}catch(e2){}
  if(synced)toast("Renamed in Claude too","");
  await loadSide();
  if(id===cur)poll();  // refresh the main header title too
}
async function togglePin(e,id){
  e.stopPropagation();
  const s=sessions.find(x=>x.id===id)||{};
  await fetch("/api/pin",{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({session:id,pinned:!s.pinned})});
  await loadSide();   // server re-sorts pinned-first; scroll is preserved by renderSide
}
async function start(){
  const _hl=$("hostlbl");if(_hl)_hl.textContent=location.host;   // real host, not the baked "localhost:8790" (matters on phone/tunnel)
  await loadSide();
  // fall back to the newest session if nothing is stored or the stored id is stale
  if((!cur||!sessions.some(s=>s.id===cur))&&sessions[0])cur=sessions[0].id;
  if(cur){$("sid").value=cur;track();renderSide(); if(!document.querySelector(".app").hidden)scheduleSeen(cur,()=>cur=== $("sid").value&&!document.querySelector(".app").hidden);}
  const savedQ=uiState.get('query','');   // resume a search started from the other view
  if(savedQ){ $("q").value=savedQ; doSearch(); }
  lastListTick=Date.now();
  sideTimer=setInterval(sideTick,eventStreamOpen?LIST_STREAM_POLL_MS:LIST_POLL_MS);
}
function track(){
  const prev=cur;
  cur=$("sid").value.trim();localStorage.setItem("sid",cur);
  uiState.set('sid',cur);   // mirror into the shared store -- the legacy "sid" key above stays authoritative here
  if(timer)clearInterval(timer);
  if(cur!==prev){
    resetSession(cur, prev);                         // synchronous: nothing of prev survives this line
    document.querySelector("main").dataset.sess=cur?"loading":"";
    if(cur&&sessCacheGet(cur)){                      // B's OWN snapshot, labelled, scrubbed of live fields -- only if fresh data is slower than the grace
      const t=sessToken();
      sessSnapTimer=setTimeout(function(){ sessSnapTimer=null; sessPaintSnapshot(t); },SNAP_GRACE_MS);
    }
  }
  if(!cur)return;
  poll();timer=setInterval(poll,2000);               // fires NOW -- pollBusy was cleared by resetSession
}
let lastData=null;
// ---- Session isolation seam: ONE teardown both views use (classic + control room) ----
let sessEpoch=0;                         // bumped on every selection change
let sessAbort=new AbortController();     // aborts every in-flight session-scoped READ on a switch
let sessRefreshing=false;                // true while the shown data is not known to be current: a snapshot, or fresh data whose latest poll failed (drives the label only)
const SESSION_RESET=[];                  // fn(next, prev) -- per-session state MUST register here
const SESS_CACHE=new Map(), SESS_CACHE_MAX=8;   // sid -> {d, at}: d.id===sid, at = Date.now() at landing; in-memory LRU
let snapTtlMin=0;                        // server-owned (config.SNAPSHOT_TTL_MIN), set from the X-Snapshot-TTL header by loadSide; 0 = not heard yet
function sessSnapMaxAge(){ return snapTtlMin*60; }   // seconds; the ONLY reader of snapTtlMin
let sessSnapLabel="";                    // label text; read by ext_cr_boot.js at render time
const SNAP_GRACE_MS=50;                  // a snapshot paints only if fresh data has not landed within this
let sessSnapTimer=null;                  // the pending grace timer, or null
function sessSnapCancel(){ if(sessSnapTimer!==null){ clearTimeout(sessSnapTimer); sessSnapTimer=null; } }
const STALE=Object.freeze({stale:true}); // identity sentinel: the selection moved mid-request
function onSessionReset(fn){ SESSION_RESET.push(fn); }
function sessToken(){ return {sid:cur, epoch:sessEpoch}; }
function sessCurrent(t){ return !!t && t.sid===cur && t.epoch===sessEpoch; }
// The ONE guarded fetch: captures (sid, epoch) at request time; resolves to the parsed JSON, or
// STALE if either moved. GETs ride sessAbort (cancelled on switch); writes are never aborted --
// they carry their session explicitly in the body, only their RESPONSE is dropped.
async function sessJSON(url, opts){
  const t=sessToken(), o=Object.assign({}, opts||{});
  if(!o.method||o.method==="GET") o.signal=sessAbort.signal;
  let r, j;
  try{ r=await fetch(url,o); j=await r.json().catch(()=>({})); }
  catch(e){ if(!sessCurrent(t)) return STALE; throw e; }
  if(!sessCurrent(t)) return STALE;
  if(!r.ok && j && j.error==null) j.error="http "+r.status;
  return j;
}
function sessCachePut(sid,d){
  if(!sid||!d||d.error||d.id!==sid) return;
  SESS_CACHE.delete(sid); SESS_CACHE.set(sid,{d:d,at:Date.now()});
  while(SESS_CACHE.size>SESS_CACHE_MAX) SESS_CACHE.delete(SESS_CACHE.keys().next().value);
}
function sessExpired(age){ return snapTtlMin<=0 || !(age<=sessSnapMaxAge()); }   // ttl not heard yet counts as expired
// The age limit lives here, so no caller can bypass it: null when absent, mismatched, or too old.
function sessCacheGet(sid){
  const e=SESS_CACHE.get(sid);
  if(!e||!e.d||e.d.id!==sid) return null;
  if(sessExpired(sessCacheAge(sid))){ if(snapTtlMin>0) SESS_CACHE.delete(sid); return null; }
  return e.d;
}
function sessCacheAge(sid){ const e=SESS_CACHE.get(sid); return e?Math.max(0,Math.floor((Date.now()-e.at)/1000)):Infinity; }
// A COPY for painting while fresh data loads: the cached entry is never edited. Live-terminal and
// "working now" fields are scrubbed so no control or status claims more than the snapshot knows.
function sessSnapshot(d,age){
  return Object.assign({},d,{now:d.now+age, term_tty:null, term_attached:false, waiting:false,
    overview:Object.assign({},d.overview,{now:"",now_kind:""}), snapshot_age:age});
}
function sessShown(id){ return !!(lastData && lastData.id===id); }   // something of id (fresh or snapshot) is painted
function sessAgeText(age){ return age<60?Math.floor(age)+"s ago":age<3600?Math.floor(age/60)+"m ago":Math.floor(age/3600)+"h ago"; }
function sessSnapText(age,failed){ return failed?("data from "+sessAgeText(age)+" \u00b7 can't refresh"):("snapshot from "+sessAgeText(age)+" \u00b7 updating\u2026"); }
function sessSetLabel(text){
  sessSnapLabel=text||"";
  const h=$("hmeta"); if(!h||!h.dataset) return;
  if(sessSnapLabel) h.dataset.snap=sessSnapLabel; else delete h.dataset.snap;
  if(sessRefreshing&&typeof CR!=="undefined"&&CR.detail&&typeof CR.detail.stale==="function") CR.detail.stale(cur,sessSnapLabel);
}
function sessPaintSnapshot(t){            // returns bool
  if(!sessCurrent(t)) return false;
  const d=sessCacheGet(cur); if(!d) return false;
  const age=sessCacheAge(cur), m=document.querySelector("main");
  // flag, label and mark BEFORE the paint: the board reads them synchronously inside render()
  sessRefreshing=true; sessSetLabel(sessSnapText(age,false)); m.dataset.sess="refreshing";
  if(renderFor(cur, sessSnapshot(d,age))) return true;
  sessRefreshing=false; sessSetLabel(""); m.dataset.sess="loading";   // refused: undo
  return false;
}
// One place for every failed poll. kind: "gone" (404), "auth" (401), "other" (500, 502, network).
function sessFailed(id,kind,msg){
  const m=document.querySelector("main"); if(id!==cur) return;
  const pending=sessSnapTimer!==null; sessSnapCancel();
  if(pending && kind==="other" && !sessShown(id)) sessPaintSnapshot(sessToken());   // flush the grace so the branch below sees the final state
  if(kind==="gone") SESS_CACHE.delete(id);
  else if(kind==="auth") SESS_CACHE.clear();
  else if(sessShown(id)){
    const age=sessCacheAge(id);          // from the entry's landing time, so an outage keeps counting
    if(!sessExpired(age)){
      sessRefreshing=true; sessSetLabel(sessSnapText(age,true));
      if(m){ m.dataset.sess="refreshing"; delete m.dataset.err; }
      document.dispatchEvent(new CustomEvent("tracker:session-error",{detail:{id:id,error:String(msg||"error"),cached:true,snapLabel:sessSnapLabel}}));
      return;
    }
  }
  sessRefreshing=false; sessSetLabel("");
  if(m){ m.dataset.sess="error"; m.dataset.err=String(msg||"error"); }
  $("hmeta").innerHTML=`<span class=dot></span> ${esc(msg||"error")}: ${esc(id)}`;
  document.dispatchEvent(new CustomEvent("tracker:session-error",{detail:{id:id,error:String(msg||"error"),cached:false,snapLabel:""}}));
}
// The ONLY way a detail dict reaches render(): refuses a payload for any other session.
function renderFor(sid,d){
  if(!sid||sid!==cur||!d||d.id!==sid) return false;
  lastData=d; render(d); return true;
}
// poll()'s landing step: cache, clear the loading/refreshing mark, render through renderFor.
function sessLanded(id,d){
  const m=document.querySelector("main");
  if(d&&d.error){
    if(id===cur) sessFailed(id, d.gone?"gone":d.authfail?"auth":"other", d.error);
    return false;
  }
  sessCachePut(id,d);
  if(!(id===cur&&d&&d.id===id)) return false;
  sessSnapCancel();
  sessRefreshing=false; sessSetLabel(""); if(m){ delete m.dataset.sess; delete m.dataset.err; }
  return renderFor(id,d);
}
function resetSession(next, prev){
  sessEpoch++;
  try{ sessAbort.abort(); }catch(e){}
  sessAbort=new AbortController();
  pollBusy=false;          // the aborted poll must not block the new session's first fetch
  lastData=null;
  sessSnapCancel();
  sessRefreshing=false; sessSetLabel("");
  SESSION_RESET.forEach(f=>{ try{ f(next, prev); }catch(e){ console.error("session reset hook",e); } });
}
// ---- completion notifications: agent/shell running -> done ----
// Same DEFECT-5 hazard as the `cur` read at the top of this file: a top-level (module-scope)
// localStorage read, evaluated synchronously while the single <script> tag is still parsing --
// guarded for the same reason.
let soundOn=true;
try{ soundOn=localStorage.getItem("soundOff")!=="1"; }catch(e){ soundOn=true; }
let notifSession=null, notifRunning=null, audioCtx=null;
function setBell(){const b=$("bell");if(b){b.innerHTML=soundOn?ico("bell"):ico("bell-off");b.title="Completion sound: "+(soundOn?"on":"muted");}}
function toggleSound(){soundOn=!soundOn;localStorage.setItem("soundOff",soundOn?"0":"1");setBell();if(soundOn){beep();primeNotify();}}
function beep(){
  try{
    audioCtx=audioCtx||new (window.AudioContext||window.webkitAudioContext)();
    if(audioCtx.state==="suspended")audioCtx.resume();
    const t=audioCtx.currentTime;
    [784,1175].forEach((f,i)=>{                     // two-tone "ding"
      const o=audioCtx.createOscillator(),g=audioCtx.createGain();
      o.type="sine";o.frequency.value=f;o.connect(g);g.connect(audioCtx.destination);
      const s=t+i*0.13;
      g.gain.setValueAtTime(0,s);g.gain.linearRampToValueAtTime(0.16,s+0.02);
      g.gain.exponentialRampToValueAtTime(0.001,s+0.22);
      o.start(s);o.stop(s+0.24);
    });
  }catch(e){}
}
// Browsers only allow Notification.requestPermission() and audio to start from a real
// user gesture — prime both on the first interaction so a completion can alert you even
// when this tab is backgrounded (where the WebAudio beep is suspended).
function primeNotify(){
  try{audioCtx=audioCtx||new (window.AudioContext||window.webkitAudioContext)();if(audioCtx.state==="suspended")audioCtx.resume();}catch(e){}
  if(soundOn && "Notification" in window && Notification.permission==="default"){try{Notification.requestPermission();}catch(e){}}
}
addEventListener("pointerdown",primeNotify,{once:true});
function toast(msg,sub){
  const el=document.createElement("div");
  el.className="toast";
  el.innerHTML=`<span class=tk>${ico('check')}</span><div><div class=tt>${esc(msg)}</div>${sub?`<div class=tsub>${esc(sub)}</div>`:""}</div>`;
  el.onclick=()=>el.remove();
  $("toasts").appendChild(el);
  requestAnimationFrame(()=>el.classList.add("show"));
  setTimeout(()=>{el.classList.remove("show");setTimeout(()=>el.remove(),300);},7000);
}
function notifyDone(title,sub){
  toast(title,sub);                                   // in-page banner (seen when you're on the tab)
  if(soundOn)beep();                                  // WebAudio — reliable only while the tab is focused
  // an OS notification reaches you in another tab or app, where the beep + toast can't
  if(document.hidden && soundOn && "Notification" in window && Notification.permission==="granted"){
    try{const n=new Notification(title,{body:sub||""});n.onclick=()=>{window.focus();n.close();};}catch(e){}
  }
}
function checkCompletions(d){
  const items=[...(d.agents_bg||[]).map(a=>({id:"a:"+a.id,name:a.task||a.id,kind:"agent",run:a.running})),
               ...(d.shells||[]).map(s=>({id:"s:"+s.id,name:s.desc||s.cmd,kind:"shell",run:s.running}))];
  const running=new Set(items.filter(x=>x.run).map(x=>x.id));
  // reset baseline (no notify) on session switch or first poll
  if(notifSession!==cur||notifRunning===null){notifSession=cur;notifRunning=running;return;}
  for(const x of items){
    if(!x.run && notifRunning.has(x.id)){
      notifyDone(x.kind==="shell"?"Background shell finished":"Background agent finished", (x.name||"").slice(0,90));
    }
  }
  notifRunning=running;
}
// Same in-flight guard as loadSide's sideBusy, kept as a separate flag: poll() (session detail,
// every 2s) and loadSide() (session list, every 5s) hit different endpoints and must not block
// each other — a slow /api/list must not stall /api/session refreshes, or vice versa. Cleared in
// `finally` so a rejected fetch can't leave poll() permanently unable to start again.
// pollBusy only limits how many fetches are in flight at once — it does NOT prove the fetch that
// eventually resolves is still the one we want to paint. Selecting a new session (pick->track->
// poll) while a previous poll's fetch is still in flight can't be stopped, so instead every call
// is tagged with the session id it was issued for + a monotonic sequence number; the response is
// applied only if BOTH still match when it lands (id: are we still on that session; seq: is this
// the latest request issued, so an out-of-order reply for an older request on the SAME id can't
// clobber a newer one either). Anything else is a stale reply and is silently dropped.
let pollBusy=false, pollSeq=0;
async function poll(){
  // A fetch that never answers keeps pollBusy set, so sessFailed would never run: re-age (and finally
  // expire) a view already marked not-current from here. Fresh data with a slow poll is left alone.
  if(cur&&pollBusy&&sessShown(cur)&&(sessRefreshing||(snapTtlMin>0&&sessExpired(sessCacheAge(cur))))){   // fresh data only expires against a TTL actually heard
    const age=sessCacheAge(cur);
    if(sessExpired(age)) sessFailed(cur,"other","can't refresh");
    else sessSetLabel(sessSnapText(age,false));
  }
  if(!cur||pollBusy)return;
  pollBusy=true;
  const seq=++pollSeq, id=cur;
  let d;
  try{
    const r=await cachedJSON("/api/session?id="+encodeURIComponent(id),{signal:sessAbort.signal});
    d=await r.json().catch(()=>({error:"http "+r.status}));
    if(!r.ok&&!d.error) d.error="http "+r.status;
    if(r.status===404) d.gone=true; else if(r.status===401) d.authfail=true;
  }
  catch(e){ if(seq!==pollSeq||id!==cur)return; d={error:"network error"}; }   // the guard first: a switch's AbortError is not a failure
  finally{ if(seq===pollSeq) pollBusy=false; }
  if(seq!==pollSeq||id!==cur)return;   // superseded by a newer poll, or the selection moved on — discard
  if(d.error){sessLanded(id,d);return}
  if(!sessLanded(id,d))return;
  loadFlags();checkCompletions(d);
}
const KICON={commit:ico('branch'),test:ico('check'),install:ico('download'),build:ico('hammer'),git:ico('branch'),cmd:"$"};
// Refresh button (CR top bar + classic sidebar): re-run the SAME two polls now. No new fetch path;
// sideBusy/pollBusy still cap each at one in-flight request, refreshBusy collapses repeat clicks.
// If a timer tick already has a request in flight, loadSide()/poll() no-op: wait (<=15s) for it to
// land, then re-run so a request issued AFTER the click always goes out.
let refreshBusy=false;
async function refreshNow(){
  if(refreshBusy)return;
  refreshBusy=true;
  const btns=document.querySelectorAll("[data-refresh]");
  document.documentElement.classList.add("tracker-refreshing");
  btns.forEach(b=>b.setAttribute("aria-busy","true"));
  const sb=sideBusy, pb=pollBusy;
  pendingDirty=true;  // force the pending-work card to re-read now (loadPending's 60s cadence)
  try{
    await Promise.allSettled([loadSide(),poll(),new Promise(r=>setTimeout(r,400))]);  // 400ms: min visible spin
    for(let i=0;((sb&&sideBusy)||(pb&&pollBusy))&&i<300;i++) await new Promise(r=>setTimeout(r,50));
    if(sb||pb) await Promise.allSettled([sb?loadSide():0, pb?poll():0]);
  }
  finally{
    refreshBusy=false;
    document.documentElement.classList.remove("tracker-refreshing");
    btns.forEach(b=>b.removeAttribute("aria-busy"));
  }
}
// Fork lineage banners (registry.py: d.continued_as/d.continued_from, on every provider's
// detail dict). index.html has no static slot for this — it's an optional, provider-
// agnostic feature — so the two banner elements are created once here and reused on every
// render, inserted right after #srcnote (near the top of the detail view, same spot as the
// other session-level notices). #forkas: this session was forked — the live work moved to
// a new session, click to follow it (reuses `pick()`, the same nav the sidebar uses — no
// second navigation path). #forkfrom: this session IS a fork of another one — a quieter
// line with a link back. The server ships ids only (not titles, see registry.parse_any's
// comment); the label falls back to the id's short form when the target isn't in the
// already-polled `sessions` list yet.
// Resolve a session id to its display title from the top-level `sessions` list,
// falling back to the id's short form when the target isn't in it yet. Shared with
// Control Room, which used to keep its own copy of this lookup.
function sessionLabel(id){const hit=sessions.find(s=>s.id===id);return hit?(hit.title||hit.project||id.slice(0,8)):id.slice(0,8);}

// ---- Links panel derivation — THE shared seam for both dashboards ----
// Moved here (verbatim) from ext_cr_detail.js, which used to keep its own copy.
// app.js loads before every ext_cr_*.js file (see aitracker/page.py's read_ext(),
// sorted glob), so this is the one place both renderers can reach: the classic
// sidebar's renderLinksPanel() below, and ext_cr_detail.js's renderLinks(), which
// now calls this same global function instead of defining its own. Keep this in
// lockstep with the shared detail-dict shape (files[]/prs[]/narrative[]/requests[]/
// commands[]) — do NOT fork a second implementation in either file.
//
// Derives the Links panel's two groups from data that DOES exist (prs[], files[])
// plus a generic URL scan of narration/prompt/command text.
//
// REQUIRED ADDITION (unchanged from the control-room original): this is a
// best-effort approximation, not a real parser feature. The parser never
// records WebFetch calls or a generic "links this session touched" list —
// only PR urls (util.py:collect_prs, PR-shaped urls only) and local file
// writes. A `session.links[]` field emitted at the shared seam (mirroring how
// `prs` is built) would replace this regex scan with something that actually
// counts WebFetch reads.
function _dlParseT(iso){ if(!iso)return null; const ms=Date.parse(iso); return isNaN(ms)?null:ms; }
const _dlURL_RE=/https?:\/\/[^\s<>"'()\[\]]+/g;
function _dlHostOf(url){ const m=/^https?:\/\/([^\/?#]+)/i.exec(url); return m?m[1].toLowerCase():""; }
function _dlIsLocalHost(h){ return /^(localhost|127\.0\.0\.1|0\.0\.0\.0)(:\d+)?$/.test(h); }
function _dlKind(url, fromPr){
  const host=_dlHostOf(url);
  if(fromPr) return "pr";
  if(!host) return "file";
  const path=url.replace(/^https?:\/\/[^\/?#]+/i, "").split(/[?#]/)[0];
  if(/\/(pull|pull-requests|merge_requests)\/\d+/.test(path)) return "pr";
  if(/(^|\.)atlassian\.net(?::\d+)?$/.test(host) && /\/(browse|jira)\//i.test(url)) return "jira";
  if((/(^|\.)atlassian\.net(?::\d+)?$/.test(host) && /\/wiki(?:\/|$|[?#])/i.test(url)) || /confluence/i.test(host)) return "confluence";
  if(/(^|\.)slack\.com(?::\d+)?$/.test(host)) return "slack";
  if(/^github\.com(?::\d+)?$/.test(host)) return "github";
  if(_dlIsLocalHost(host)) return "local";
  return "web";
}
function deriveLinks(session){
  const map=Object.create(null);
  function add(url,group,verb,agent,t,label,fromPr){
    if(typeof url!=="string")return;
    url=url.replace(/[)\].,;'"]+$/,"");
    if(!url)return;
    const e=map[url];
    const host=_dlHostOf(url), kind=_dlKind(url,fromPr);
    if(!e){ map[url]={url,group,verb,agent:!!agent,count:1,t:t||0,kind,host,
      label:label || (host ? url.replace(/^https?:\/\//i,"").replace(/^www\./i,"").replace(/\/$/,"") : url)}; return; }
    e.count++;
    if(fromPr)e.kind="pr";
    if(label)e.label=label;
    if(group==="generated")e.group="generated"; // generated beats worked-on
    if(agent)e.agent=true;
    if(t&&t>e.t)e.t=t;
  }
  (session.prs||[]).forEach(p=>{
    const t=_dlParseT(p.t);
    if(p.created) add(p.url,"generated",p.state==="merged"?"merged":(p.state==="closed"?"closed":"created"),p.agent,t,null,true);
    else add(p.url,"worked","cited",p.agent,t,null,true);
  });
  (session.files||[]).forEach(f=>{
    // f.alive is set by registry.parse_any()'s annotate_liveness() (util.py) --
    // false means the local path no longer exists on disk. `files` itself still
    // carries the entry (the Files panel needs the honest full history), but a
    // dead link is exactly the noise this panel should not surface. `alive` is
    // undefined for detail dicts built before this field existed -- treated as
    // alive so nothing regresses there.
    if(f.created&&f.alive!==false) add(f.path,"generated","wrote",f.agent,_dlParseT(f.last),f.rel);
  });
  const texts=[];
  (session.narrative||[]).forEach(n=>texts.push([n.text,_dlParseT(n.t)]));
  (session.requests||[]).forEach(r=>texts.push([r.text,_dlParseT(r.t)]));
  (session.commands||[]).forEach(c=>texts.push([c.cmd,_dlParseT(c.t)]));
  texts.forEach(([text,t])=>{
    if(!text)return;
    _dlURL_RE.lastIndex=0;
    let m;
    while((m=_dlURL_RE.exec(text))){
      const url=m[0].replace(/[)\].,;'"]+$/,"");
      if(/\/(pull|pull-requests|merge_requests)\/\d+/.test(url))continue; // handled via prs[] above
      const h=_dlHostOf(url);
      if(_dlIsLocalHost(h)) add(url,"generated","endpoint",false,t);
      else add(url,"worked","cited",false,t);
    }
  });
  const all=Object.keys(map).map(k=>map[k]);
  all.forEach(e=>{ if(e.group==="worked"&&e.count>1)e.verb="read ×"+e.count; });
  const generated=all.filter(e=>e.group==="generated").sort((a,b)=>b.t-a.t);
  const worked=all.filter(e=>e.group==="worked").sort((a,b)=>b.t-a.t);
  return {generated,worked,total:all.length};
}
window.deriveLinks=deriveLinks;

// ---- Links panel — classic sidebar rendering of deriveLinks() above ----
// Built the same way renderForkLinks() builds its banner: the container isn't
// in index.html (file ownership keeps this change inside app.js/app.css), so
// it's created once and appended into the activity column, then repainted on
// every render() pass. Reuses the existing PR-row visual language (.prlink/
// .prurl/.prtime/.kind/.agenttag/.chev from the Pull requests panel) rather
// than inventing a new one.
function renderLinksPanel(d){
  let panel=$("linkspanel");
  if(!panel){
    panel=document.createElement("div");
    panel.className="card"; panel.id="linkspanel";
    panel.innerHTML='<h2><span>Links</span><span class=cnt id=linkc></span></h2><div class=cbody id=links></div>';
    const col=document.querySelector(".actcol");
    if(col)col.appendChild(panel);
  }
  const links=deriveLinks(d);
  const cnt=$("linkc"); if(cnt)cnt.textContent=links.total||"";
  // Only an http(s) URL is clickable -- and only http:/https: schemes ever
  // reach an href. Local file paths (and anything else, e.g. a hostile
  // "javascript:" value smuggled in as a fake path) render as inert text,
  // matching the fact that a browser can't usefully open a local path anyway.
  const row=e=>{
    const isHttp=/^https?:\/\//i.test(e.url);
    const verbCls=e.group==="generated"?"kind new":"kind";
    const agentTag=e.agent?`<span class=agenttag>${ico('agent')} agent</span>`:"";
    const timeTag=e.t?`<span class=prtime>${ago(d.now-e.t/1000)}</span>`:"";
    const body=`<span class="${verbCls}">${esc(e.verb)}</span>${agentTag}<span class=prurl title="${esc(e.url)}">${esc(e.url)}</span>${timeTag}`;
    return isHttp
      ? `<a class=prlink href="${esc(e.url).replace(/"/g,"&quot;")}" target=_blank rel=noopener>${body}<span class=chev>open ›</span></a>`
      : `<div class=prlink>${body}</div>`;
  };
  let html="";
  if(links.generated.length) html+=`<div class=linkgrp><span>Generated here</span><span>${links.generated.length}</span></div>`+links.generated.map(row).join("");
  if(links.worked.length) html+=`<div class=linkgrp><span>Worked on</span><span>${links.worked.length}</span></div>`+links.worked.map(row).join("");
  const box=$("links"); if(box)box.innerHTML=html||"<div class=empty>no links yet</div>";
}

function renderForkLinks(d){
  let as=$("forkas"), from=$("forkfrom");
  if(!as){
    as=document.createElement("div");
    as.id="forkas"; as.className="forkbanner"; as.style.display="none";
    $("srcnote").insertAdjacentElement("afterend",as);
  }
  if(!from){
    from=document.createElement("div");
    from.id="forkfrom"; from.className="forkbanner quiet"; from.style.display="none";
    as.insertAdjacentElement("afterend",from);
  }
  const label=sessionLabel;
  if(d.continued_as){
    const cid=d.continued_as;
    as.style.display="flex";
    as.onclick=()=>pick(cid);
    as.innerHTML='<span class=dot></span><div style="min-width:0;flex:1"><div class=lbl>Continued in a new session</div>'+
      `<div class=txt>Resumed as a fork — the live work is in <b>${esc(label(cid))}</b>.</div></div><span class=chev>open ›</span>`;
  }else{
    as.style.display="none"; as.onclick=null;
  }
  if(d.continued_from){
    const pid=d.continued_from;
    from.style.display="flex";
    from.onclick=null;
    from.innerHTML=`<span class=txt>${ico('return')} Forked from <span class="link blue" onclick="pick('${pid}')">${esc(label(pid))}</span></span>`;
  }else{
    from.style.display="none";
  }
}

// title-local-only nudge (model-update-nudge sibling gap-close): server owns the
// policy (meta.title_local_only/meta.title_claude) -- this only renders it. A
// rename made in the tracker while no Claude CLI was attached (or on a tool with
// no rename channel at all, e.g. Auggie) never reaches the tool's own session
// name; this says so and how to fix it. Same localStorage key prefix as Control
// Room's ext_cr_detail.js paintTitleNote(), so dismissing in one view dismisses
// in the other; keyed by session id + current title so a NEW rename shows it
// again. Wrapped in try/catch: localStorage can throw (private mode, blocked
// site data) and the note must still render correctly without it.
const titleNoteKey=(sid,title)=>`cr.titleNote.${sid}.${title||""}`;
function paintTitleNote(m,sid){
  const el=$("titlenote");
  if(!el)return;
  if(!m.title_local_only){el.style.display="none";el.innerHTML="";return;}
  const title=m.title||m.customTitle||m.aiTitle||"";
  const key=titleNoteKey(sid,title);
  let dismissed=false;
  try{dismissed=localStorage.getItem(key)==="1";}catch(e){}
  if(dismissed){el.style.display="none";el.innerHTML="";return;}
  const claudeTitle=m.title_claude||"";
  const text=claudeTitle?
    `Renamed in the tracker only — Claude still calls this session "${esc(claudeTitle)}". Rename again while its Claude terminal is open to sync.`:
    "Renamed in the tracker only — this session's own name wasn't changed.";
  el.style.display="flex";
  el.innerHTML=`<span class=titlenote-text>${text}</span><button type=button class=titlenote-x aria-label=Dismiss>&times;</button>`;
  el.querySelector(".titlenote-x").onclick=()=>{
    try{localStorage.setItem(key,"1");}catch(e){}
    el.style.display="none";el.innerHTML="";
  };
}
// One safe, copyable presentation for job recovery in both detail views.
function paintJobGateway(slot, job){
  if(!slot)return;
  slot.replaceChildren();
  slot.hidden=!job;
  if(!job)return;
  const note=document.createElement("div");
  note.textContent=job.note||(job.wrapper?"Background job on "+job.wrapper+".":"");
  slot.appendChild(note);
  (job.commands||[]).forEach(command=>{
    const block=document.createElement("div"); block.className="cblock";
    const button=document.createElement("button"); button.type="button"; button.className="codecopy"; button.textContent="Copy";
    button.onclick=()=>copyCode(button);
    const pre=document.createElement("pre"), code=document.createElement("code");
    code.textContent=command; pre.appendChild(code); block.appendChild(button); block.appendChild(pre); slot.appendChild(block);
  });
}
// One gallery renderer for both detail views; the server supplies the refs and media.
function renderImageGallery(container, sid, images){
  if(!container)return;
  images=Array.isArray(images)?images:[];
  container.hidden=!images.length;
  if(!images.length){container._imageSignature=null;container.replaceChildren();return;}
  const signature=JSON.stringify([sid,images]);
  if(container._imageSignature===signature)return;
  const expanded=container._imageSid===sid && container._imageExpanded===true;
  container._imageSid=sid; container._imageExpanded=expanded; container._imageSignature=signature;
  container.replaceChildren();
  const toggle=document.createElement('button');
  toggle.type='button'; toggle.className='image-gallery-toggle';
  toggle.textContent='Images ('+images.length+')';
  toggle.setAttribute('aria-expanded',String(expanded));
  const grid=document.createElement('div');grid.className='image-gallery-grid';grid.hidden=!expanded;
  toggle.onclick=()=>{grid.hidden=!grid.hidden;container._imageExpanded=!grid.hidden;toggle.setAttribute('aria-expanded',String(!grid.hidden));};
  images.forEach((image,i)=>{
    const url='/api/image?id='+encodeURIComponent(sid)+'&ref='+encodeURIComponent(image.ref);
    const button=document.createElement('button');button.type='button';button.className='image-gallery-item';
    button.setAttribute('aria-label','Open image '+(i+1));
    const thumb=document.createElement('img');thumb.loading='lazy';thumb.src=url;thumb.alt='Image '+(i+1);
    button.appendChild(thumb);button.onclick=()=>openImageLightbox(url,i+1);grid.appendChild(button);
  });
  container.append(toggle,grid);
}
function openImageLightbox(url,index){
  const overlay=document.createElement('div');overlay.className='image-lightbox';
  overlay.setAttribute('role','dialog');overlay.setAttribute('aria-modal','true');overlay.setAttribute('aria-label','Image '+index);
  const close=document.createElement('button');close.type='button';close.textContent='Close';
  const image=document.createElement('img');image.src=url;image.alt='Image '+index;
  function dismiss(){document.removeEventListener('keydown',key);overlay.remove();}
  function key(event){if(event.key==='Escape')dismiss();}
  close.onclick=dismiss;overlay.onclick=event=>{if(event.target===overlay)dismiss();};
  overlay.append(close,image);document.body.appendChild(overlay);document.addEventListener('keydown',key);close.focus();
}

function render(d){
  if(dSid!==cur){   // switching sessions closes the search card and drops stale results
    clearDetailSearch();
    const c=$("dsearchcard"); if(c)c.style.display="none";
    const sb=$("dsearchbtn"); if(sb)sb.classList.remove("on");
    dSid=cur;
  }
  let imagePanel=$("image-gallery");
  if(!imagePanel){imagePanel=document.createElement("section");imagePanel.id="image-gallery";imagePanel.className="card image-gallery";const anchor=$("card_narr");if(anchor&&anchor.parentNode)anchor.parentNode.insertBefore(imagePanel,anchor);}
  renderImageGallery(imagePanel,d.id||cur,d.images);
  const idle=d.now-d.mtime, live=idle<LIVE;
  const m=d.meta||{}, c=d.counts||{};
  const title=m.title||m.customTitle||m.aiTitle||cur.slice(0,8);
  const src=srcLabel(m.entrypoint);
  if(title)document.title=title+" · tracker";

  // progress ring
  const pct=c.todos?Math.round(c.done/c.todos*100):0;
  const ring=$("ring");
  ring.setAttribute("stroke-dasharray",CIRC.toFixed(1));
  ring.setAttribute("stroke-dashoffset",(CIRC*(1-pct/100)).toFixed(1));
  $("ringpct").textContent=pct;
  $("ringsub").textContent=`${c.done||0} of ${c.todos||0} tasks`;

  // title + active badge. Server-owned `waiting` (an unanswered question) wins over both
  // live and idle — the same precedence the sidebar hourglass icon uses. A session blocked on the user
  // isn't idle, and calling it "idle 26m ago" is what hid that it needed an answer.
  $("htitle").textContent=title;
  paintWrapperChip($("hwrap"),m.wrapper,d.id||cur,m.wrapper_silent_gateway);
  $("activebadge").style.display="inline-flex";
  if(d.snapshot_age!=null){
    $("activebadge").innerHTML='<span class=dot></span>snapshot';
    $("activebadge").style.color="var(--muted)";$("activebadge").style.background="var(--chipbg)";$("activebadge").style.borderColor="var(--line3)";
  }else if(d.waiting){
    $("activebadge").innerHTML='<span class="dot amber"></span>'+ico("hourglass")+' waiting on you · '+ago(idle).replace(" ago","");
    $("activebadge").style.color="var(--amber)";$("activebadge").style.background="var(--amber-deep)";$("activebadge").style.borderColor="var(--amber-line)";
  }else if(!live){
    $("activebadge").innerHTML='<span class=dot></span>idle '+ago(idle);
    $("activebadge").style.color="var(--muted)";$("activebadge").style.background="var(--chipbg)";$("activebadge").style.borderColor="var(--line3)";
  }else{
    $("activebadge").innerHTML='<span class="dot live"></span>active';
    $("activebadge").style.color="var(--green)";$("activebadge").style.background="var(--green-deep)";$("activebadge").style.borderColor="var(--green-line)";
  }

  // meta line
  const meta=[];
  if(m.cwd)meta.push(ico('folder')+" "+esc(base(m.cwd)));
  if(m.gitBranch)meta.push(ico('branch')+" "+esc(m.gitBranch));
  if(src)meta.push(ico('keyboard')+" "+src);
  meta.push(`${(d.tokens.in/1000|0)}k in / ${(d.tokens.out/1000|0)}k out`);
  if(m.version)meta.push("v"+esc(m.version));
  if(m.model_label)meta.push(modelChipHtml(m.model_label,m.model));
  if(m.mix)meta.push("Models: "+esc(m.mix.name||m.mix.wrapper)+Object.keys(m.mix.roles||{}).map(k=>" · "+esc((m.mix.labels||{})[k]||k)+"="+esc(m.mix.roles[k])).join(""));
  const ctxDataOpen=contextSeriesOpen($("hmeta"));
  $("hmeta").innerHTML=meta.map(x=>`<span>${x}</span>`).join("")+contextSeriesHtml(d.context_series);
  contextSeriesSetOpen($("hmeta"),ctxDataOpen);
  let jobSlot=$("job-gateway");
  if(!jobSlot){jobSlot=document.createElement("div");jobSlot.id="job-gateway";$("hmeta").insertAdjacentElement("afterend",jobSlot);}
  paintJobGateway(jobSlot,m.job_gateway);
  paintTitleNote(m,cur);

  const chip=(n,v,cls,tgt)=>v?`<span class="chip ${cls||''} ${tgt?'clk':''}"${tgt?` onclick="flashTo('${tgt}')"`:''}><span class=lbl>${n}</span><b>${v}</b></span>`:"";
  // agents & shells → open the right-side Background-work drawer (both already on the shared shape)
  const bgchip=(n,v,tab,run)=>v?`<span class="chip bgchip clk" onclick="openBgDrawer('${tab}')" title="Open background ${tab}"><span class=lbl>${n}</span><b>${run?run+" / ":""}${v}</b></span>`:"";
  const nAgents=(d.agents_bg||[]).length+(d.agent_sessions||[]).length, nAgentsRun=(d.agents_bg||[]).filter(a=>a.running).length+(d.agent_sessions||[]).filter(a=>a.running).length;
  const nShells=(d.shells||[]).length, nShellsRun=(d.shells||[]).filter(s=>s.running).length;
  $("chips").innerHTML=
    chip(ico('check')+" done",`${c.done}/${c.todos}`,"good","card_todos")+chip(ico('plus')+" created",c.created,"blue","card_files")+chip(ico('edit')+" edited",c.edited,"","card_files")+
    chip(ico('eye')+" read",c.read,"","card_files")+chip(ico('branch')+" commits",c.commits,"","card_cmds")+chip("tests",c.tests,"","card_cmds")+
    chip(ico('x')+" failed",c.tests_failed,"bad","card_cmds")+chip(ico('alert')+" errors",c.errors,"bad","card_cmds")+
    bgchip(ico('agent')+" agents",nAgents,"agents",nAgentsRun)+bgchip(ico('keyboard')+" shells",nShells,"shells",nShellsRun)+chip("searches",c.searches)+
    (costChipText(d.cost)?`<span class="chip clk" onclick="openCostModal(lastData.cost,lastData.usage_mix)" title="Cost breakdown"><span class=lbl>cost</span><b>${esc(costChipText(d.cost))}</b></span>`:"")+
    ((d.artifacts||[]).length?`<span class="chip artchip clk" onclick="openArtifacts(lastData.artifacts)" title="Open published artifacts"><span class=lbl>artifacts</span><b>${d.artifacts.length}</b></span>`:"");

  // background agents (click to read full narration)
  // background agents — running shown; finished tucked behind a disclosure
  const bg=d.agents_bg||[];
  const asx=d.agent_sessions||[];   // spawned SDK/worktree agent SESSIONS — open one in the main view
  curAgents=bg;
  $("bgpanel").style.display=(bg.length||asx.length)?"flex":"none";
  if(bg.length||asx.length){
    const runN=bg.filter(a=>a.running).length+asx.filter(a=>a.running).length;
    $("bgc").textContent=runN?`${runN} running`:"all finished";
    let html="";
    if(asx.length){
      // live agent sessions shown; finished ones tucked behind a disclosure (they can number in the dozens)
      const asCard=a=>
        `<div class="agent clk agentrow" onclick="pick('${a.id}')" title="Open this agent session${a.runs>1?' ('+a.runs+' runs — opens the latest)':''}">`+
        `<div class=top><span class="dot ${a.running?'live':''}"></span><span class=nm>${ico('agent')} ${esc(a.title||a.wt||a.id.slice(0,8))}</span>`+
        (a.runs>1?` <span class=tag title="ran ${a.runs}× — collapsed">×${a.runs}</span>`:"")+
        (a.wt?` <span class=tag>${esc(a.wt.slice(0,16))}</span>`:"")+`<span class=chev>open ›</span></div>`+
        `<div class=ft><span>agent session</span><span>·</span><span style=color:${a.running?'var(--green2)':'var(--dim)'}>${a.running?'running':'done'}</span>`+
        `${a.mtime?"<span>·</span><span>"+ago(d.now-a.mtime)+"</span>":""}</div></div>`;
      const asRun=asx.filter(a=>a.running), asDone=asx.filter(a=>!a.running);
      html+=asRun.map(asCard).join("");
      if(asDone.length){
        html+=`<div class=disclosure onclick=toggleAgentSessDone()>${showAgentSessDone?ico('chevron-down')+" Hide":ico('chevron')+" Show"} ${asDone.length} finished agent session${asDone.length==1?"":"s"}</div>`;
        if(showAgentSessDone)html+=asDone.map(asCard).join("");
      }
    }
    const card=(a,i)=>
      `<div class="agent clk" onclick="openAgent(${i})"><div class=top><span class="dot ${a.running?'amber':''}"></span><span class=nm>${esc(a.task||a.id)}</span>`+
      (a.wf?` <span class=tag>${esc(a.wf.slice(0,12))}</span>`:"")+`<span class=chev>›</span></div>`+
      // a.last is the agent's own free-text last message -- machine output (can
      // legitimately contain literal `*.py` globs / `*** ... ***` separator lines),
      // so it goes through mdSafe() (inline: `code`/**bold**/links, NO single-asterisk
      // italics -- see mdSafe()'s comment), not plain md() and not plain esc().
      `<div class=last>${mdSafe((a.running&&a.doing&&a.doing.label)||a.last||"")}</div>`+
      `<div class=ft><span>${a.tools} tools</span><span>·</span><span style=color:${a.running?'var(--amber)':'var(--dim)'}>${a.running?'running':'done'}</span>`+
      `${a.ts?"<span>·</span><span>"+ago(d.now-Date.parse(a.ts)/1000)+"</span>":""}${contextPeakHtml(a)}</div></div>`;
    const run=[],done=[];
    bg.forEach((a,i)=>(a.running?run:done).push(card(a,i)));
    if(bg.length) html+=run.length?run.join(""):(asx.length?"":"<div class=empty>No agents running right now.</div>");
    if(done.length){
      html+=`<div class=disclosure onclick=toggleAgentsDone()>${showAgentsDone?ico('chevron-down')+" Hide":ico('chevron')+" Show"} ${done.length} finished</div>`;
      if(showAgentsDone)html+=done.join("");
    }
    $("bg").innerHTML=html;
  }

  // background shells — same pattern (click a card to read full output)
  const shl=d.shells||[];
  curShells=shl;
  $("shpanel").style.display=shl.length?"flex":"none";
  if(shl.length){
    const shRun=shl.filter(s=>s.running).length;
    $("shc").textContent=shRun?`${shRun} running`:"all finished";
    const card=(s,i)=>
      `<div class="agent clk" onclick="openShell(${i})"><div class=top><span class="dot ${s.running?'amber':''}"></span><span class=nm>${esc(s.desc||s.cmd)}</span><span class=chev>›</span></div>`+
      // s.last is raw shell stdout -- the most exposed machine-output surface (a mono
      // font showing literal command output), so it renders via mdSafe() like a.last
      // above, never plain md() (which was corrupting globs like `*.py` and separator
      // lines like `*** 3 failed, 2 passed ***`). The s.cmd FALLBACK (no output captured
      // yet) is a shell command, not free text -- `*`/`_`/backticks are shell
      // metacharacters there, so it stays on plain esc(), never md()/mdSafe().
      `<div class="last mono" style=font-size:11px>${s.last?mdSafe(s.last):esc(s.cmd||"")}</div>`+
      `<div class=ft><span>${esc(s.id)}</span><span>·</span><span style=color:${s.running?'var(--amber)':'var(--dim)'}>${s.running?'running':'done'}</span>`+
      `${s.ts?"<span>·</span><span>"+ago(d.now-Date.parse(s.ts)/1000)+"</span>":""}</div></div>`;
    const run=[],done=[];
    shl.forEach((s,i)=>(s.running?run:done).push(card(s,i)));
    let html=run.length?run.join(""):"<div class=empty>No shells running right now.</div>";
    if(done.length){
      html+=`<div class=disclosure onclick=toggleShellsDone()>${showShellsDone?ico('chevron-down')+" Hide":ico('chevron')+" Show"} ${done.length} finished</div>`;
      if(showShellsDone)html+=done.join("");
    }
    $("sh").innerHTML=html;
  }

  $("srcnote").style.display=d.note?"block":"none";
  $("srcnote").textContent=d.note||"";

  renderForkLinks(d);   // fork lineage banner(s) — see function def for why
  renderLinksPanel(d);  // Links panel — shared deriveLinks(), see function def for why

  // per-session notes stack (plan-ahead notes the user wrote, newest-first display)
  renderNotes(d.notes||[]);

  // summary (markdown + click to read full)
  const ov=d.overview||{};
  curOv=ov;
  paintHeadline(d);
  renderMcpChip($("ov_mcpchip"),d);
  $("ov_goal").innerHTML=md(ov.goal||"—");
  $("ov_now").innerHTML=ico('play')+" "+md(ov.now||(live?"working…":"idle"));
  $("ov_sofar").innerHTML=md(ov.sofar||"—");
  const ocm=ov.commits||[];
  $("ov_crow").style.display=ocm.length?"flex":"none";
  $("ov_commits").textContent=ocm.join("  ·  ");

  // now banner: live → what it's working on (blue, blinking cursor); idle → the last thing
  // it completed (green, no cursor); waiting → it stopped ON a question, so neither label
  // fits ("Completed last task" reads as finished when it's actually blocked on you).
  $("nowbanner").style.display=ov.now?"flex":"none";
  $("nowbanner").classList.toggle("done",!live&&!d.waiting);
  $("nowbanner").classList.toggle("waiting",!!d.waiting);
  const nowClean=(ov.now||"").replace(/^(?:▶|⚙|✓|⧖)\s+/,"").replace(/^Idle — last said:\s*/,"");
  $("nowlbl").textContent=d.waiting?"Waiting on your answer":(live?"Now working on":"Completed last task");
  $("nowtext").innerHTML=(d.waiting?ico('hourglass')+' ':live?ico('play')+" ":ico('check')+" ")+md(nowClean)+(live&&!d.waiting?'<span class=cursor>▍</span>':"");
  // the last file touched — click jumps to the Files panel and opens its diff
  const lastFile=(d.files||[])[0];
  $("nowfile").style.display=lastFile?"":"none";
  if(lastFile)$("nowfile").innerHTML=`${ico('file')} <span class=nfn>${esc(base(lastFile.path))}</span>`;

  // narration — unbounded, server-paginated. The poll ships only the newest page
  // (d.narrative) + the full count (d.narrative_total); we keep an accumulator so
  // scrolled-in older entries survive, and prepend whatever's genuinely new.
  const fresh=d.narrative||[], total=d.narrative_total!=null?d.narrative_total:fresh.length;
  const delta=narrState.id===cur?total-narrState.total:0;   // new entries since last poll
  if(narrState.id!==cur||delta<0||delta>fresh.length){      // new session, or fell >1 page behind / shrank: resync
    if(narrState.id!==cur) _win.narr=30;                    // window resets only on a session switch
    narrState={id:cur,items:fresh.slice(),total};
  } else {
    if(delta>0) narrState.items=fresh.slice(0,delta).concat(narrState.items);
    else if(!narrState.items.length) narrState.items=fresh.slice();
    narrState.total=total;
  }
  curNarr=narrState.items;
  const moreNarr=async()=>{
    if(narrState.items.length>=narrState.total) return null;
    const st=narrState;
    const j=await sessJSON(`/api/narration?id=${encodeURIComponent(cur)}&offset=${narrState.items.length}&limit=60`);
    if(j===STALE||j.error||narrState!==st) return null;
    const shift=j.total!=null?j.total-st.total:0;   // entries that landed since the last poll: the page's first `shift` items are already held
    if(shift<0) return null;                         // shrank: the next poll resyncs
    narrState.items=narrState.items.concat((j.items||[]).slice(shift));   // total is the poll's to move
    curNarr=narrState.items;
    return {items:narrState.items,total:narrState.total};
  };
  winList("narr", narrState.items, (x,i)=>
    `<div class=narr onclick="openMsg(${i})" title="Read full message"><span class=t>${x.t?ago(d.now-Date.parse(x.t)/1000):""}</span><span class=x>${x.from_agent?`<span class=agenttag>${ico('agent')} ${esc(x.from_agent.name||'agent')}</span> `:''}${md(x.text)}</span><span class=chev>›</span></div>`,
    "no narration yet", {total:narrState.total,more:moreNarr});

  // pull requests — clickable links to the PRs this session generated (server sends created-only)
  const prs=d.prs||[];
  $("prpanel").style.display=prs.length?"":"none";
  $("prc").textContent=prs.length||"";
  winList("prs", prs, (p,i)=>{
    const st=p.state||"";  // "merged"/"closed" when the session's logs revealed it; else open
    const badge=st?` <span class="prstate ${st}">${st}</span>`:"";
    const atag=p.agent?' <span class=agenttag title="opened by a background agent">'+ico('agent')+' agent</span>':'';
    return `<div class="item prrow"><a class=prlink href="${esc(p.url)}" target=_blank rel=noopener title="${esc(p.url)}">`+
    `<span class="kind ${p.created?'new':''}">${p.created?'created':'worked on'}</span>${badge}${atag} `+
    `<b>${esc((p.repo?p.repo+' ':'')+'#'+p.num)}</b><span class=prurl>${esc(p.url)}</span>`+
    `<span class=prtime>${p.t?ago(d.now-Date.parse(p.t)/1000):""}</span><span class=chev>${st||'open'} ›</span></a></div>`;},
    "no pull requests created in this session");

  // decisions / open questions the session asked the user for (Claude AskUserQuestion, Auggie ask-user)
  const dec=d.decisions||[], nOpen=dec.filter(x=>x.open).length;
  $("decpanel").style.display=dec.length?"":"none";
  $("decc").textContent=dec.length?(nOpen?nOpen+" open · "+dec.length:dec.length):"";
  $("dec").innerHTML=dec.length?dec.map(x=>{
    const qs=(x.questions||[]).map(q=>
      (q.header?`<span class=dechd>${esc(q.header)}</span>`:"")+
      `<div class=decq>${md(q.q||"")}</div>`+
      (q.options&&q.options.length?`<div class=decopts>${q.options.map(o=>`<span class=decopt>${esc(o)}</span>`).join("")}</div>`:"")
    ).join("");
    const foot=x.open
      ? `<div class="decans open">${ico('hourglass')} ${x.kind==='permission'?'awaiting your approval — approve or deny in the session’s terminal':'awaiting your answer — decide in the session'}</div>`
      : `<div class=decans><span class=deck>${ico('check')} decided</span> ${md(x.answer||"")}</div>`;
    return `<div class="decitem${x.open?' isopen':''}">${qs}${foot}`+
           `<div class=dectime>${x.t?ago(d.now-Date.parse(x.t)/1000):""}</div></div>`;
  }).join(""):"<div class=empty>no questions asked</div>";

  // todos
  const td=d.todos||[];
  const order={completed:0,in_progress:1,pending:2};
  const sorted=[...td].sort((a,b)=>(order[a.status]??3)-(order[b.status]??3));
  const TICON={completed:ico('check'),in_progress:ico('play'),pending:ico('circle')};
  $("todoc").textContent=td.length?c.done+"/"+td.length:"";
  curTodos=sorted;
  winList("todos", sorted, (t,i)=>
    `<div class="todo t-${t.status} clk" onclick="openTodo(${i})"><span class=ic>${TICON[t.status]||ico('circle')}</span><span class=tx>${md(t.content)}</span></div>`, "no todos in this session");

  // requests (markdown + click to read full)
  curReqs=[...(d.requests||[])].reverse();
  $("reqc").textContent=curReqs.length||"";
  winList("reqs", curReqs, (r,i)=>
    `<div class="item clk" onclick="openReq(${i})">${r.from_tracker?`<div class="muted">note delivered by tracker${r.at?' at '+esc(new Date(r.at*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})):''}</div>`:''}<div class="mdtext clamp3">${md(r.text)}</div><div class="muted mono" style=font-size:11px;margin-top:3px>${r.t?ago(d.now-Date.parse(r.t)/1000):""}</div></div>`, "—");

  // files
  const fs=d.files||[];
  curFiles=fs;
  $("filec").textContent=fs.length||"";
  winList("files", fs, (f,i)=>
    `<div class="item filerow" onclick="openDiff(${i})" title="View diff"><div class=fpath><span class="kind ${f.created?'new':''}">${f.created?'created':'edited'}</span>${f.agent?' <span class=agenttag title="edited by a background agent">'+ico('agent')+' agent</span>':''} <b>${esc(base(f.path))}</b><span class=chev>diff ›</span></div>`+
    `<div class="muted mono" style=font-size:11px;margin-top:3px>${esc(f.path.replace("/"+base(f.path),""))} · ${f.ops}× · ${ago(d.now-Date.parse(f.last)/1000)}</div></div>`, "no files written yet");

  // commands (click to see output)
  curCmds=d.commands||[];
  $("cmdc").textContent=curCmds.length||"";
  winList("cmds", curCmds, (x,i)=>
    `<div class="item clk" onclick="openCmd(${i})"><span class="${x.ok?'ok':'bad'}">${x.ok?ico('check'):ico('x')}</span> <span class=muted>${KICON[x.kind]||'$'}</span> `+
    `<span class="cmd mono">${esc(x.cmd)}</span> <span class=chev style=float:right;color:var(--dim)>output ›</span></div>`, "—");

  syncModal();   // keep an open narration/request modal live with this poll

  EXT.forEach(f=>{try{f(d)}catch(e){console.error("ext render",e)}});
}
let curFiles=[], curDiffFile=null, curDiffOps=[], diffMode="diff", diffExpand=[], curDiffText=null, diffAllExpanded=false;
const isMd=p=>/\.(md|markdown|mdx)$/i.test(p||"");
async function openDiff(i){
  const f=curFiles[i]; if(!f||!cur)return;
  _setNav(openDiff,i,curFiles.length);
  curDiffFile=f; curDiffOps=[]; diffExpand=[]; curDiffText=null; diffAllExpanded=false;
  diffMode=isMd(f.path)?"md":"diff";   // markdown files render by default
  $("diffname").textContent=base(f.path);
  $("diffpath").textContent=f.path;
  updateMdToggle();
  $("diffbody").innerHTML="<div class=empty>loading…</div>";
  $("diffmodal").style.display="flex";
  try{const d=await sessJSON(`/api/diff?id=${encodeURIComponent(cur)}&file=${encodeURIComponent(f.path)}`);
      if(d===STALE)return;
      curDiffOps=(d.ops||[]).reverse();}   // newest edit first
  catch(e){curDiffOps=[];}
  try{const r=await sessJSON("/api/file?path="+encodeURIComponent(f.path));
      if(r===STALE)return;
      if(!r.error) curDiffText=r.content||"";}catch(e){}   // full file → GitHub-style context expansion
  renderDiffView();
}
function updateMdToggle(){
  const btn=$("diffmd");
  if(btn){ btn.style.display=isMd(curDiffFile&&curDiffFile.path)?"":"none";
           btn.innerHTML=diffMode==="md"?ico('layout')+" Diff":ico('layout')+" Rendered"; }
  const ab=$("diffall");   // expand-all only makes sense in diff mode with edits to expand
  if(ab){ ab.style.display=(diffMode==="diff"&&curDiffOps.length)?"":"none";
          ab.innerHTML=diffAllExpanded?ico('expand-vertical')+" Collapse":ico('expand-vertical')+" Expand all"; }
}
function toggleDiffMd(){ diffMode=diffMode==="md"?"diff":"md"; updateMdToggle(); renderDiffView(); }
function toggleDiffAll(){
  diffAllExpanded=!diffAllExpanded;
  if(diffAllExpanded){
    const N=(curDiffText!=null?curDiffText:"").split("\n").length;   // enough to clamp to the whole file
    diffExpand=curDiffOps.map(()=>({up:N,down:N}));
  } else diffExpand=[];
  renderDiffView();
}
async function renderDiffView(){
  updateMdToggle();   // sync the header buttons now that ops/mode are known
  if(diffMode==="md"){ await renderMdView(); return; }
  const now=Date.now()/1000;
  const fileLines=curDiffText!=null?curDiffText.split("\n"):[];
  $("diffbody").innerHTML=curDiffOps.length?curDiffOps.map((op,idx)=>
    `<div class=diffop><div class=diffhd><span class="kind ${op.kind==='created'?'new':''}">${op.kind}</span>`+
    `${op.ts?`<span>${ago(now-Date.parse(op.ts)/1000)}</span>`:""}</div>`+
    `<div class=diff>${renderOpDiff(op,idx,fileLines)}</div></div>`).join(""):
    "<div class=empty>no recorded edits for this file</div>";
}
// The recorded diff is just the edit's snippet; anchor its after-text uniquely in the
// real file so up/down can reveal the true surrounding lines (GitHub-style). A superseded
// or non-unique edit can't be anchored — then we show the snippet alone, no expander.
function _afterLines(op){
  let a=(op.diff||"").split("\n")
    .filter(l=>!/^(@@|\+\+\+|---)/.test(l) && l[0]!=="-")
    .map(l=> (l[0]==="+"||l[0]===" ") ? l.slice(1) : l);
  while(a.length && a[a.length-1]==="") a.pop();
  return a;
}
function _anchorIdx(a,f){
  if(!a.length || a.length>f.length) return -1;
  let hit=-1;
  for(let i=0;i+a.length<=f.length;i++){
    let ok=true; for(let j=0;j<a.length;j++){ if(f[i+j]!==a[j]){ok=false;break;} }
    if(ok){ if(hit>=0) return -1; hit=i; }   // ambiguous → don't guess a location
  }
  return hit;
}
// GitHub-style hunk header for the VISIBLE window around an anchored edit.
// New side is exact (anchored in the current file); old side = same start, length
// adjusted by the edit's +/- counts.
function _hunkHeader(diff, w){
  let add=0, del=0;
  (diff||"").split("\n").forEach(l=>{ if(/^(\+\+\+|---)/.test(l)) return;
    if(l[0]==="+") add++; else if(l[0]==="-") del++; });
  const n=w.downEnd-w.upStart, s=w.upStart+1;
  return `@@ -${s},${n-add+del} +${s},${n} @@`;
}
// ONE markup for the expand row, both renderers. dir 'up'|'down'; hd shown in the
// code column (up bar only, GitHub puts nothing on the bottom expander); attrs is an
// optional raw attribute string the caller owns (classic's inline onclick).
function diffExpBarHTML(dir, n, hd, attrs){
  const t=`${n} more line${n===1?'':'s'} ${dir==='up'?'above':'below'} — click for 20`;
  return `<div class="dexp" data-dir="${dir}" role=button tabindex=0 title="${esc(t)}" aria-label="${esc(t)}"${attrs?' '+attrs:''}>`+
         `<span class=dexp-gut>${ico(dir==='up'?'unfold-up':'unfold-down')}</span>`+
         `<span class=dexp-hd>${esc(hd||'')}</span></div>`;
}
function _expBar(idx,dir,n,hd){
  return diffExpBarHTML(dir,n,hd,`onclick="diffExpandMore(${idx},'${dir}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();diffExpandMore(${idx},'${dir}')}"`);
}
function _ctxWindow(at,len,fileLen,st){
  const end=at+len;
  return {upStart:Math.max(0,at-st.up), end:end, downEnd:Math.min(fileLen,end+st.down)};
}
function renderOpDiff(op,idx,fileLines){
  const after=_afterLines(op), at=_anchorIdx(after,fileLines);
  if(at<0) return renderDiff(op.diff);              // no reliable anchor → snippet only
  const st=diffExpand[idx]||{up:0,down:0}, w=_ctxWindow(at,after.length,fileLines.length,st);
  const upStart=w.upStart, end=w.end, downEnd=w.downEnd;
  const hd=_hunkHeader(op.diff,w);
  // The up bar already carries the file/hunk header: drop the leading ---/+++
  // pair and only the FIRST @@ line from the body. Later @@ lines separate
  // hunks and stay. renderDiff is shared, so filter its input here.
  let body=op.diff||"";
  if(upStart>0){
    const lines=body.split("\n");
    const from=(lines.length>=2&&lines[0].startsWith("---")&&lines[1].startsWith("+++"))?2:0;
    let firstHunk=true;
    body=lines.slice(from).filter(l=>{
      if(firstHunk&&l.startsWith("@@")){ firstHunk=false; return false; }
      return true;
    }).join("\n");
  }
  const hunk=renderDiff(body);
  const ctx=(a,b)=>fileLines.slice(a,b).map(l=>`<span class="dl dctx">${esc(l)||" "}</span>`).join("");
  return (upStart>0?_expBar(idx,'up',upStart,hd):"")+ctx(upStart,at)+hunk+
         ctx(end,downEnd)+(downEnd<fileLines.length?_expBar(idx,'down',fileLines.length-downEnd,""):"");
}
function diffExpandMore(idx,dir){
  const e=diffExpand[idx]||(diffExpand[idx]={up:0,down:0});
  e[dir]+=20; renderDiffView();
}
async function renderMdView(){
  const content=(curDiffText!=null?curDiffText:"")||reconstructAfter(curDiffOps);
  $("diffbody").innerHTML=content
    ? `<div class="msgbody mdmode" style=overflow:visible>${mdBlock(content,false,true)}</div>`
    : "<div class=empty>could not read the file to render</div>";
  upgradeMermaidIn($("diffbody"));
}
function reconstructAfter(ops){ return ops.length?_afterLines(ops[0]).join("\n"):""; }
function renderDiff(t){
  return (t||"").split("\n").map(l=>{
    let cls="dl";
    if(l.startsWith("+++")||l.startsWith("---"))cls="dl dh";
    else if(l.startsWith("@@"))cls="dl dat";
    else if(l[0]==="+")cls="dl dadd";
    else if(l[0]==="-")cls="dl ddel";
    return `<span class="${cls}">${esc(l)||" "}</span>`;
  }).join("");
}
function closeDiff(){$("diffmodal").style.display="none";}
let curNarr=[], curCmds=[], curReqs=[], curOv={};
let narrState={id:null,items:[],total:0};   // accumulator for server-paginated narration
// ---- modal navigation: prev/next across the list that opened the dialog ----
let curModal=null;
function _setNav(open,i,n,opts){
  opts=opts||{};
  curModal={open:open,i:i,n:n,fromEnd:n-1-i,len:opts.len||(()=>n),live:!!opts.live,refresh:opts.refresh};
  const pos=n>1?(i+1)+" / "+n:"";
  const a=$("msgnav"), b=$("diffnav");
  if(a)a.textContent=pos; if(b)b.textContent=pos;
}
function navModal(d){ if(!curModal)return; const j=curModal.i+d; if(j>=0&&j<curModal.n) curModal.open(j); }
function navFirst(){ if(curModal&&curModal.i>0) curModal.open(0); }   // jump to the current/latest entry (index 0 = newest)
// Keep an open text modal in sync with the 2s poll — re-render the entry being read
// with fresh data (content, "time ago", the N/total counter). Pinned by distance-
// from-end so prepended entries don't yank it, EXCEPT when they were on the newest
// (i=0) where it follows the latest, like a chat sticking to the top. Called from
// render(); only the in-memory text modal opts in (fetch-based ones would re-fetch).
function syncModal(){
  if(!curModal||!curModal.live)return;
  if($("msgmodal").style.display!=="flex")return;
  if(curModal.refresh){curModal.refresh();return;}   // fetch-based (agent/shell): re-fetch quietly
  const newN=curModal.len();
  if(!newN){closeMsg();return;}                    // the list emptied out
  const newI=curModal.i===0?0:Math.max(0,Math.min(newN-1,newN-1-curModal.fromEnd));
  const body=$("msgbody"), st=body?body.scrollTop:0;
  curModal.open(newI);
  if(body)body.scrollTop=st;                        // don't jump the reader mid-entry
}
const tago=t=>t?ago(Date.now()/1000-Date.parse(t)/1000):"";
// generic readable modal: title + optional time + markdown body
function openText(title,when,text){
  $("msgtitle").textContent=title;
  $("msgwhen").textContent=when||"";
  $("msgbody").className="msgbody mdmode";
  $("msgbody").innerHTML=mdBlock(text)||"<span class=muted>(empty)</span>";
  upgradeMermaidIn($("msgbody"));
  $("msgmodal").style.display="flex";
}
// ---- cost chip + modal (the server owns every number; this only formats and lays out) ----
function _usd(v){ return v==null?"?":"$"+v.toFixed(Math.abs(v)<0.01&&v!==0?4:2); }
function _ntok(n){ n=n||0; return n>=1e6?(n/1e6).toFixed(1)+"M":n>=1e3?Math.round(n/1e3)+"k":String(n); }
function contextSeriesOpen(root){
  const b=root && typeof root.querySelector==="function" && root.querySelector(".ctx-toggle");
  return !!(b && b.getAttribute("aria-expanded")==="true");
}
function contextSeriesSetOpen(root,open){
  if(!root || typeof root.querySelector!=="function") return;
  const b=root.querySelector(".ctx-toggle"), table=root.querySelector(".ctx-table");
  if(b && table){ b.setAttribute("aria-expanded",String(!!open)); table.hidden=!open; }
}
function contextSeriesToggle(button){ contextSeriesSetOpen(button.parentNode,button.getAttribute("aria-expanded")!=="true"); }
function contextSeriesHtml(series){
  const pts=(Array.isArray(series)?series:[]).filter(p=>Array.isArray(p)&&typeof p[0]==="number"&&Number.isFinite(p[0])&&p[0]>0&&typeof p[1]==="number"&&Number.isFinite(p[1])&&p[1]>=0);
  if(!pts.length) return "";
  const begin=pts[0][0], end=pts[pts.length-1][0], span=end-begin, max=Math.max(1,...pts.map(p=>p[1]));
  const xy=pts.map((p,i)=>[5+(span>0?(p[0]-begin)/span:(pts.length>1?i/(pts.length-1):.5))*110, 26-p[1]/max*22]);
  const labels=pts.map(p=>esc(new Date(p[0]*1000).toLocaleString())+": "+esc(Number(p[1]).toLocaleString())+" tokens");
  const marks=xy.map((v,i)=>`<g class="ctx-point" tabindex="0" aria-label="${labels[i]}"><line x1="${v[0]}" x2="${v[0]}" y1="1" y2="29"></line><circle cx="${v[0]}" cy="${v[1]}" r="5"><title>${labels[i]}</title></circle></g>`).join("");
  const rows=pts.map((p,i)=>`<tr><td>${esc(new Date(p[0]*1000).toLocaleString())}</td><td>${esc(Number(p[1]).toLocaleString())}</td></tr>`).join("");
  return `<div class="ctx-history"><svg class="ctx-series" viewBox="0 0 120 30" role="img" aria-label="Context over time; peak per bucket"><polyline points="${xy.map(v=>v.join(",")).join(" ")}"></polyline>${marks}</svg><div class="ctx-data"><button class="ctx-toggle" type="button" aria-expanded="false" onclick="contextSeriesToggle(this)">Context history data</button><div class="ctx-table" hidden><table><thead><tr><th>Time</th><th>Tokens</th></tr></thead><tbody>${rows}</tbody></table></div></div></div>`;
}
function contextPeakHtml(a){
  if(!a || typeof a.ctx_peak!=="number" || !Number.isFinite(a.ctx_peak) || a.ctx_peak<0) return "";
  const label=esc(_ntok(a.ctx_peak))+" peak context", n=a.ctx_peak_relative;
  const bar=typeof n==="number" && Number.isFinite(n)?
    `<svg class="ctxpeak-bar" viewBox="0 0 100 6" role="img" aria-label="relative to the largest agent in this session"><title>relative to the largest agent in this session</title><rect width="${Math.max(0,Math.min(100,n))}" height="6" rx="2"></rect></svg>`:"";
  return `<span class="ctxpeak">${label}${bar}</span>`;
}
function costChipText(c){
  if(!c) return "";
  const un=(c.unpriced||[]).length;
  if(c.total_usd!=null) return "$"+c.total_usd.toFixed(2)+(un?"+?":"");
  return un?"unpriced":"";
}
function costModalMd(c){
  c=c||{}; const ch=c.cache||{}, rows=[];
  rows.push("| | USD |","|---|---|");
  rows.push("| **Burned (this session)** | **"+_usd(c.total_usd)+"** |");
  rows.push("| Main session | "+_usd(c.main_usd)+" |");
  rows.push("| Agents (background sub-agents) | "+_usd(c.agents_usd)+" |");
  rows.push("| **Saved by prompt caching (net)** | **"+_usd(ch.saved_net_usd)+"** ("+_usd(ch.saved_gross_usd)+" on "+_ntok(ch.read_tokens)+" cache-read tokens, less "+_usd(ch.write_premium_usd)+" cache-write premium) |");
  let o=rows.join("\n");
  if((c.agents||[]).length) o+="\n\n**Agents**\n\n| Agent | USD |\n|---|---|\n"+c.agents.map(a=>"| "+String(a.label||a.aid).replace(/\|/g,"/")+" | "+_usd(a.usd)+" |").join("\n");
  if((c.models||[]).length) o+="\n\n**By model**\n\n| Model | Who | USD | In | Cache write | Cache read | Out |\n|---|---|---|---|---|---|---|\n"+
    c.models.map(m=>"| "+String(m.label||m.model).replace(/\|/g,"/")+" | "+m.who+" | "+_usd(m.usd)+" | "+_ntok(m.in)+" | "+_ntok((m.w5m||0)+(m.w1h||0))+" | "+_ntok(m.read)+" | "+_ntok(m.out)+" |").join("\n");
  if((c.unpriced||[]).length) o+="\n\n**Unpriced (not in the total):** "+c.unpriced.map(u=>u.model+" ("+_ntok(u.tokens)+" tokens)").join(", ");
  if(c.reported_usd!=null) o+="\n\nClaude Code reported "+_usd(c.reported_usd)+" at last exit (includes sub-agents)"+(c.reported_unknown?" — some models unpriced by Claude Code":"")+".";
  if(c.note) o+="\n\n"+c.note;
  o+="\n\nAgents here are the session's background agents; separate agent sessions are not included.";
  return o;
}
function usageMixHtml(m){
  if(!m) return "";
  function bar(title, parts, total){
    parts=Array.isArray(parts)?parts:[];
    let x=0;
    const rects=parts.map((p,i)=>{
      const w=typeof p.pct==="number" && isFinite(p.pct)?Math.max(0,Math.min(100,p.pct)):0;
      const start=x; x+=w;
      const desc=esc(p.label)+": "+(p.value==null?"not reported":esc(String(p.value)))+(p.pct==null?"":" ("+esc(String(p.pct))+"%)");
      return w>0?`<rect class="usage-mix-s${i}" x="${start}" y="0" width="${w}" height="10"><title>${desc}</title></rect>`:"";
    }).join("");
    const rows=parts.map((p,i)=>`<tr><th scope="row"><span class="usage-mix-swatch usage-mix-s${i}" aria-hidden="true"></span>${esc(p.label)}</th><td>${p.value==null?"Not reported":esc(Number(p.value).toLocaleString())}</td><td>${p.pct==null?"":esc(String(p.pct))+"%"}</td></tr>`).join("");
    const totalText=total==null?"Not reported":esc(Number(total).toLocaleString());
    return `<section class="usage-mix-bar"><h3>${esc(title)}</h3><p>Total: ${totalText} tokens</p><svg viewBox="0 0 100 10" preserveAspectRatio="none" role="img" aria-label="${esc(title)}; values in table below">${rects}</svg><table><thead><tr><th>Component</th><th>Tokens</th><th>Share</th></tr></thead><tbody>${rows}</tbody></table></section>`;
  }
  return `<div class="usage-mix"><h2>Token composition</h2>${m.cache_hit_pct==null?"":"<p>Cache hit: "+esc(String(m.cache_hit_pct))+"%</p>"}${bar("Input",m.input_segments,m.input_total)}${bar("Output",m.output_segments,m.out_total)}${m.note?"<p>"+esc(m.note)+"</p>":""}</div>`;
}
function openCostModal(c,mix){
  openText("Cost",(c&&c.basis)||"",costModalMd(c));
  if(mix) document.getElementById("msgbody").insertAdjacentHTML("beforeend",usageMixHtml(mix));
}
// Published artifacts (server owns the list: d.artifacts): one opens directly, several list as links.
function openArtifacts(list){
  list=list||[]; if(!list.length)return;
  if(list.length===1){window.open(list[0].url,"_blank","noopener");return;}
  openText("Artifacts",list.length+" published",list.map(a=>"- ["+String(a.title||a.slug).replace(/[\[\]]/g,"")+"]("+a.url+")").join("\n"));
}
window.openArtifacts=openArtifacts;
window.openCostModal=openCostModal; window.costChipText=costChipText;
// ---- pending work (ONE client for the classic card AND the Control Room tile) ----
// GET /api/pending is fetched here only (<=1/60s, 5s while a scan runs, never for read-only visitors);
// the server owns every verdict/label/summary -- this file only draws them. Control Room reads the globals
// pendingCache / openPendingList (guarded with typeof) so there is no second fetch or modal.
let pendingCache=null, pendingDirty=false, pendingAt=0, pendingBusy=false;
async function loadPending(){
  if(pendingBusy||trackerReadOnly)return;
  const now=Date.now(), every=(pendingCache&&pendingCache.running)?5000:60000;
  if(!pendingDirty&&pendingAt&&now-pendingAt<every)return;
  pendingBusy=true; pendingDirty=false; pendingAt=now;
  try{
    const res=await fetch("/api/pending");
    if(res&&res.ok){
      const j=await res.json();
      const changed=JSON.stringify(j)!==JSON.stringify(pendingCache);
      pendingCache=j;
      if(changed){
        renderPendingSide();
        if(pendingListShown())openPendingList(pendingCache);   // a finished scan refreshes an open list
        SIDE_EXT.forEach(f=>{try{f()}catch(e){console.error("side ext render",e)}});   // hand the Control Room board the new report now
      }
    }
  }catch(e){}
  finally{pendingBusy=false;}
}
function renderPendingSide(){
  const el=$("pendside"); if(!el)return;
  const c=pendingCache&&pendingCache.card;
  if(trackerReadOnly||!(c&&c.show)){el.hidden=true;el.innerHTML="";return;}
  el.hidden=false;
  el.innerHTML='<div class=pt>'+esc(c.title||"Pending work")+'</div><div class=ps>'+esc(c.summary||"")+'</div>'+
    (c.as_of?'<div class="ps pasof">as of '+esc(c.as_of)+'</div>':"");
  el.onclick=()=>openPendingList(pendingCache);
  el.onkeydown=e=>{ if(e.key==="Enter"||e.key===" "){ e.preventDefault(); openPendingList(pendingCache); } };
}
function pendingListShown(){ return $("msgmodal").style.display==="flex"&&$("msgtitle").textContent==="Pending work"; }
function _pendBtn(label,fn){ const b=document.createElement("button"); b.type="button"; b.className="mdbtn pendbtn"; b.textContent=label; b.onclick=fn; return b; }
function _pendBodyReset(){ curModal=null;const n=$("msgnav"); if(n)n.textContent=""; }   // else syncModal's live re-render overwrites our body
function openPendingList(p){
  p=p||pendingCache; if(!p||trackerReadOnly)return;
  _pendBodyReset();
  const c=p.card||{};
  openText("Pending work",c.summary||"","");
  const body=$("msgbody"); body.innerHTML="";
  const bar=document.createElement("div"); bar.className="pendbar";
  const scan=_pendBtn(p.running?"scanning…":"Scan now",()=>{
    scan.textContent="scanning…";
    pendingDirty=true; if(pendingCache)pendingCache.running=true;
    Promise.resolve().then(()=>fetch("/api/pending/run",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"}))
      .then(r=>{
        if(r&&r.ok===false){   // refused/failed: say so instead of showing "scanning…" forever
          if(pendingCache)pendingCache.running=false;
          return Promise.resolve(r.json&&r.json()).catch(()=>null).then(j=>{scan.textContent=(j&&j.error)||"scan refused";});
        }
        return loadPending();
      }).catch(()=>{scan.textContent="scan failed";});
  });
  bar.appendChild(scan); body.appendChild(bar);
  const rows=(p.items||[]).concat(p.tmp||[]);
  if(!rows.length){const e=document.createElement("div"); e.className="muted"; e.textContent="(nothing pending)"; body.appendChild(e);}
  rows.forEach(it=>{
    const r=document.createElement("div"); r.className="pendrow";
    const t=document.createElement("div"); t.className="pt"; t.textContent=it.label||it.reason||it.verdict||it.path||"";
    const s=document.createElement("div"); s.className="ps"; s.textContent=[it.path,it.branch].filter(Boolean).join("  ·  ");
    r.appendChild(t); r.appendChild(s);
    if(it.session_note){const n=document.createElement("div"); n.className="ps"; n.textContent=it.session_note; r.appendChild(n);}
    if(it.id){r.onclick=()=>openPendingItem(it.id); r.className+=" click";
      r.tabIndex=0; r.setAttribute("role","button");
      r.onkeydown=e=>{ if(e.key==="Enter"||e.key===" "){ e.preventDefault(); openPendingItem(it.id); } };}
    body.appendChild(r);
  });
}
async function pendingResume(r,say){
  const L=window.ExtLaunch;
  if(!L||typeof L.openAt!=="function"){say("Resume unavailable in this build — use Copy prompt");return;}
  const p=r.session&&window.ExtModels?await window.ExtModels.resumeChoice(r.session,false):undefined;
  if(p===null)return;
  let pr; try{pr=r.session?L.openAt(r.cwd,"resume",r.prompt,Object.assign({session:r.session,onResult:x=>{if(x&&x.ok===false&&!x.recreate)say("Resume failed: "+(x.error||"unknown error"));else if(x&&x.ok)say("");}},typeof p==="string"?{resume_wrapper:p}:(p||{}))):L.openAt(r.cwd,"new",r.prompt);}catch(e){say("Resume failed: "+e);return;}
  Promise.resolve(pr).then(x=>{if(x&&x.recreate)say("Confirm recreating the worktree to resume");else if(x&&x.ok===false)say("Resume failed: "+(x.error||"unknown error"));else if(x&&x.attached)say("Session already open in a terminal — nothing was typed; use Copy prompt");}).catch(e=>say("Resume failed: "+e));
}
function pendingOpenSession(id){ closeMsg(); if(window.CR&&typeof window.CR.openSession==="function")window.CR.openSession(id); else pick(id); }
function pendingCopyPrompt(text,btn){
  const old=btn.textContent, done=()=>{btn.textContent="Copied";setTimeout(()=>{btn.textContent=old;},1200);};
  const fb=()=>{const t=document.createElement("textarea");t.value=text;fallbackCopy(t,done);};
  if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(text).then(done).catch(fb);}else{fb();}
}
async function openPendingItem(id){
  if(trackerReadOnly)return;
  let d=null;
  try{ const res=await fetch("/api/pending/item?id="+encodeURIComponent(id)); if(res&&res.ok)d=await res.json(); }catch(e){}
  _pendBodyReset();
  if(!d){openText("Pending work","","Could not load this item (it may be gone — Scan now to refresh).");return;}
  openText(d.title||"Pending work",d.when||"",d.md||"");
  const body=$("msgbody"), r=d.resume||{}, bar=document.createElement("div"); bar.className="pendbar";
  const msg=document.createElement("span"); msg.className="muted pendmsg";
  bar.appendChild(_pendBtn("Resume",()=>pendingResume(r,t=>{msg.textContent=t;})));
  const cp=_pendBtn("Copy prompt",()=>pendingCopyPrompt(r.prompt||"",cp));   // ALWAYS shown: fallback when a launcher drops the prompt
  bar.appendChild(cp);
  (d.sessions||[]).forEach(row=>{const full=row.title||row.id, lab=full.length>40?full.slice(0,40)+"…":full, btn=_pendBtn("Open session: "+lab,()=>pendingOpenSession(row.id)); btn.title=row.role+(row.target?" — Resume target":""); bar.appendChild(btn);});   // AFTER Copy prompt
  bar.appendChild(msg);
  body.insertBefore(bar,body.firstChild||null);
}
window.openPendingList=openPendingList; window.openPendingItem=openPendingItem; window.loadPending=loadPending;
// Shared by both detail views; the server owns the action variant and commands.
const mcpReloadErrors={};
function renderMcpReload(slot,d){
  if(!slot)return;
  slot.textContent="";
  const m=d.mcp||{}, hint=m.reload||{}, status=m.reload_status;
  if(status&&status.detail){ const n=document.createElement("span"); n.textContent=" "+status.detail; slot.appendChild(n); }
  if(status&&status.tty){ const open=document.createElement("button"); open.type="button"; open.className="mini"; open.textContent="Open terminal"; open.onclick=()=>{if(window.ExtVT&&window.ExtVT.term)window.ExtVT.term.peek({tty:status.tty,session:d.id,mode:"resume"});}; slot.appendChild(open); }
  if(mcpReloadErrors[d.id]){ const n=document.createElement("span"); n.textContent=" "+mcpReloadErrors[d.id]; slot.appendChild(n); }
  if(!m.stale&&(!status||status.step!=="failed"))return;
  if(!m.stale||!hint.allowed){
    (hint.commands||[]).forEach(command=>{
      const n=document.createElement("code"); n.textContent=command; n.style.overflowWrap="anywhere"; slot.appendChild(n);
      const copy=document.createElement("button"); copy.type="button"; copy.className="mini"; copy.textContent="Copy";
      copy.onclick=()=>copyText(command,()=>{copy.textContent="Copied";}); slot.appendChild(copy);
    });
    if(hint.note){ const note=document.createElement("span"); note.textContent=hint.note; slot.appendChild(note); }
    return;
  }
  const b=document.createElement("button"); b.type="button"; b.textContent="Reload MCP"; b.className="mini";
  b.disabled=!!(status&&["starting","stopping","resuming"].includes(status.step));
  b.onclick=async()=>{
    b.disabled=true; delete mcpReloadErrors[d.id];
    const post=async confirm=>{const r=await fetch("/api/session/mcp-reload",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({session:d.id,confirm})}); return {status:r.status,body:await r.json()};};
    try{
      let r=await post(false);
      if(r.body.needs_confirm&&window.confirm(r.body.message))r=await post(true);
      if(!r.body.needs_confirm&&!r.body.started)mcpReloadErrors[d.id]=r.body.error||"Reload failed";
    }catch(e){mcpReloadErrors[d.id]="Reload failed: "+String(e);}
    b.disabled=false;
  };
  slot.appendChild(b);
}
window.renderMcpReload=renderMcpReload;
const MCPCHIPS=[];
let mcpChipListeners=false;
function renderMcpChip(host,d){
  if(!host)return;
  let w=host._mcp;
  if(!w){
    const det=document.createElement("details"), sum=document.createElement("summary"), pop=document.createElement("div");
    const head=document.createElement("div"), label=document.createElement("div"), list=document.createElement("ul"), reload=document.createElement("span");
    det.className="mcpchip"; sum.className="mcpchip-btn"; pop.className="mcpchip-pop";
    pop.setAttribute("role","group"); pop.setAttribute("aria-label","MCP servers");
    head.className="mcpchip-head"; label.className="mcpchip-label"; list.className="mcpchip-list"; reload.className="mcpchip-reload";
    pop.appendChild(head); pop.appendChild(label); pop.appendChild(list); pop.appendChild(reload);
    det.appendChild(sum); det.appendChild(pop); host.appendChild(det);
    w=host._mcp={det,sum,pop,head,label,list,reload,sig:null,sid:null}; det._sum=sum;
    for(let i=MCPCHIPS.length-1;i>=0;i--)if(!MCPCHIPS[i].isConnected)MCPCHIPS.splice(i,1);
    MCPCHIPS.push(det);
    det.addEventListener("toggle",()=>{
      pop.style.top=""; pop.style.left="";
      if(!det.open)return;
      const r=sum.getBoundingClientRect();
      if(window.innerWidth<=600){pop.style.top=Math.min(r.bottom+4,window.innerHeight*0.4)+"px";return;}
      const width=pop.getBoundingClientRect().width;
      const left=r.left+width>window.innerWidth-12?r.right-width:r.left;
      pop.style.left=Math.max(12,Math.min(left,window.innerWidth-12-width))+"px";
      pop.style.top=(r.bottom+4)+"px";
    });
    if(!mcpChipListeners){
      document.addEventListener("click",e=>{MCPCHIPS.forEach(chip=>{if(chip.open&&!chip.contains(e.target))chip.open=false;});},true);
      document.addEventListener("keydown",e=>{if(e.key==="Escape")MCPCHIPS.forEach(chip=>{if(chip.open){const focus=chip.contains(document.activeElement);chip.open=false;if(focus)chip._sum.focus();}});},true);
      mcpChipListeners=true;
    }
  }
  const m=d.mcp||{}, show=!!((m.servers&&m.servers.length)||m.reload_status);
  if(w.sid!==d.id||!show)w.det.open=false;
  w.sid=d.id; w.det.hidden=!show; w.sum.textContent=m.chip||"MCP";
  w.det.classList.toggle("mcpchip-warn",!!m.stale);
  w.sum.title=m.summary||""; w.sum.setAttribute("aria-label",m.summary||"MCP servers");
  const sig=JSON.stringify([d.id,m.servers,m.label,m.stale,m.reload,m.reload_status,mcpReloadErrors[d.id]]);
  if(w.sig===sig)return;
  w.sig=sig; w.head.textContent=m.summary||"MCP servers"; w.label.textContent=m.label||""; w.list.textContent="";
  (m.servers||[]).forEach(row=>{
    const li=document.createElement("li"), name=document.createElement("b"), scope=document.createElement("span"), status=document.createElement("span");
    name.textContent=row.name; scope.className="mcpchip-scope"; scope.textContent=[row.scope,row.type].filter(Boolean).join(" · ");
    status.className="mcpchip-st st-"+row.status; status.textContent=row.note||row.status;
    li.appendChild(name); li.appendChild(scope); li.appendChild(status); w.list.appendChild(li);
  });
  renderMcpReload(w.reload,d);
  if(!m.stale&&!(m.missing||[]).length&&!m.reload_status&&(m.servers||[]).every(r=>r.status==="active")){
    const footer=document.createElement("span"); footer.textContent="All configured servers are loaded."; w.reload.appendChild(footer);
  }
}
window.renderMcpChip=renderMcpChip;
function paintHeadline(d){
  const hl=d.headline||{};
  $("ov_hlrow").style.display=hl.text?"":"none";
  $("ov_hl").innerHTML=hlHtml(hl);
}
// the server's headline -> band pill + inline-md text; no policy here (server owns mode/text/label).
// inline=true (session rows): anchors unwrapped -- a row is one click/Enter target, no inner tab stops.
function hlHtml(hl,inline){let t=md(hl.text||"");if(inline)t=t.replace(/<a href="[^"]*"[^>]*>([\s\S]*?)<\/a>(?:<button[^>]*\blnkcopy\b[^>]*>[^<]*<\/button>)?/g,"$1");return (hl.label?'<span class="hlband hl-'+esc(hl.band||"")+(hl.state==="failed"?" hl-failed":"")+'">'+esc(hl.label)+'</span> ':'')+t;}
function openMsg(i){const n=curNarr[i]; if(!n)return; _setNav(openMsg,i,curNarr.length,{len:()=>curNarr.length,live:true}); openText(n.from_agent?"Message from "+(n.from_agent.name||"agent"):"Narration",tago(n.t),n.text);}
// the Now banner → jump to the panel that reflects the CURRENT activity (server says which via
// now_kind), flash it so you see WHERE it's happening, AND open that item's live dialog.
function openNow(){
  const k=curOv.now_kind||"narration";
  const el=$({agents:"bgpanel", shells:"shpanel", todo:"card_todos", narration:"card_narr"}[k]||"card_narr");
  if(el && el.style.display!=="none"){
    el.scrollIntoView({behavior:"smooth", block:"center"});
    el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");   // re-trigger the flash
    setTimeout(()=>el.classList.remove("flash"), 1500);
  }
  // open the dialog of the item that's actually active (running agent/shell, in-progress todo, newest narration)
  if(k==="agents" && curAgents.length){ const i=curAgents.findIndex(a=>a.running); openAgent(i<0?0:i); }
  else if(k==="shells" && curShells.length){ const i=curShells.findIndex(s=>s.running); openShell(i<0?0:i); }
  else if(k==="todo"){ const i=curTodos.findIndex(t=>t.status==="in_progress"); if(i>=0) openTodo(i); }
  else if(curNarr && curNarr.length){ openMsg(0); }
}
// the last-file chip in the banner → scroll to the Files panel, flash it, open the newest file's diff
function openLastFile(e){
  if(e) e.stopPropagation();            // don't also trigger the banner's openNow
  if(!curFiles.length) return;
  const el=$("card_files");
  if(el){ el.scrollIntoView({behavior:"smooth", block:"center"});
          el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
          setTimeout(()=>el.classList.remove("flash"), 1500); }
  openDiff(0);                          // curFiles[0] = most recently updated file
}
function openReq(i){const r=curReqs[i]; if(!r)return; _setNav(openReq,i,curReqs.length,{len:()=>curReqs.length,live:true}); openText("Prompt",tago(r.t),r.text);}
async function openCmd(i){
  const x=curCmds[i]; if(!x||!cur)return;
  _setNav(openCmd,i,curCmds.length);
  $("msgtitle").textContent="Command";
  $("msgwhen").textContent=tago(x.t);
  $("msgbody").className="msgbody cmdmode";
  $("msgbody").innerHTML=`<div class=cmdcode><span class="${x.ok?'ok':'bad'}">${x.ok?ico('check'):ico('x')}</span> ${esc(x.cmd)}</div><div class=empty>loading output…</div>`;
  $("msgmodal").style.display="flex";
  let d;
  try{d=await sessJSON(`/api/output?id=${encodeURIComponent(cur)}&cmd=${encodeURIComponent(x.id)}`)}
  catch(e){d={}}
  if(d===STALE)return;
  $("msgbody").innerHTML=`<div class=cmdcode><span class="${x.ok?'ok':'bad'}">${x.ok?ico('check'):ico('x')}</span> ${esc(d.cmd||x.cmd)}</div>`+
    (d.out?`<pre class=cmdout>${esc(d.out)}</pre>`:"<div class=empty>no output captured</div>");
}
let curShells=[], curAgents=[], curTodos=[];
let showAgentsDone=false, showShellsDone=false, showAgentSessDone=false;
function toggleAgentsDone(){showAgentsDone=!showAgentsDone; if(lastData)render(lastData);}
function toggleShellsDone(){showShellsDone=!showShellsDone; if(lastData)render(lastData);}
function toggleAgentSessDone(){showAgentSessDone=!showAgentSessDone; if(lastData)render(lastData);}
function openTodo(i){
  const t=curTodos[i]; if(!t)return;
  _setNav(openTodo,i,curTodos.length);
  openText("Task",t.status,"**"+(t.content||"")+"**"+(t.desc?"\n\n"+t.desc:""));
}
async function openShell(i,quiet){
  const s=curShells[i]; if(!s||!cur)return;
  _setNav(openShell,i,curShells.length,{live:!!s.running,refresh:()=>openShell(i,true)});
  const body=$("msgbody"), st=quiet?body.scrollTop:0;
  $("msgtitle").textContent="Shell · "+s.id;
  $("msgwhen").textContent=(s.running?"running":"done")+(s.ts?" · "+tago(s.ts):"");
  $("msgbody").className="msgbody cmdmode";
  if(!quiet)$("msgbody").innerHTML=`<div class=cmdcode>${esc(s.cmd)}</div><div class=empty>loading output…</div>`;
  $("msgmodal").style.display="flex";
  let d;try{d=await sessJSON(`/api/shell?id=${encodeURIComponent(cur)}&shell=${encodeURIComponent(s.id)}`)}catch(e){d={}}
  if(d===STALE)return;
  $("msgbody").innerHTML=`<div class=cmdcode>${esc(d.cmd||s.cmd)}</div>`+
    (d.out?`<pre class=cmdout>${esc(d.out)}</pre>`:"<div class=empty>no output yet</div>");
  if(quiet)body.scrollTop=st;
}
async function openAgent(i,quiet){
  const a=curAgents[i]; if(!a||!cur)return;
  _setNav(openAgent,i,curAgents.length,{live:!!a.running,refresh:()=>openAgent(i,true)});
  const body=$("msgbody"), st=quiet?body.scrollTop:0;
  $("msgtitle").textContent="Agent";
  $("msgwhen").textContent=(a.running?"running":"done")+(a.ts?" · "+tago(a.ts):"");
  $("msgbody").className="msgbody";
  if(!quiet)$("msgbody").innerHTML="<div class=empty>loading…</div>";
  $("msgmodal").style.display="flex";
  let d;try{d=await sessJSON(`/api/agent?id=${encodeURIComponent(cur)}&agent=${encodeURIComponent(a.aid||a.id)}`)}catch(e){d={}}
  if(d===STALE)return;
  const messages=(d.messages||[]).filter((_,index)=>index!==d.report_index);
  $("msgbody").innerHTML=(d.report?`<div class=agenttag>Final report</div>${mdBlock(d.report)}`:"")+(d.task?`<div class=cmdcode>${esc(d.task)}</div>`:"")+
    `<div class="muted mono" style=margin-bottom:10px>${d.tools||0} tool calls · ${d.running?'running':'done'}</div>`+
    (messages.length?messages.map(m=>looksLikeBlockMd(m.text)?mdBlock(m.text):md(m.text)).join('<br><br>'):(d.report?"":"<div class=empty>no narration recorded</div>"));
  upgradeMermaidIn($("msgbody"));
  if(quiet)body.scrollTop=st;
}
function closeMsg(){$("msgmodal").style.display="none";}
// Classic view's per-session state: everything below belongs to ONE session and dies on a switch.
onSessionReset(function(){
  closeDiff(); closeMsg(); curModal=null;
  curFiles=[]; curDiffFile=null; curDiffOps=[]; diffExpand=[]; curDiffText=null; diffAllExpanded=false;
  curNarr=[]; curCmds=[]; curReqs=[]; curOv={}; curShells=[]; curAgents=[]; curTodos=[];
  narrState={id:null,items:[],total:0}; _win={};
  clearDetailSearch(); dSid=null; const c=$("dsearchcard"); if(c)c.style.display="none";
  const n=$("noteinput"); if(n)n.value="";
  const scope=$("note-scope"), expiry=$("note-expiry");
  if(scope)scope.value="session"; if(expiry)expiry.value="";
  notifSession=null; notifRunning=null;          // re-baseline: never announce A's completions under B
  document.title="tracker";
});
function copyModal(bodyId,btn){
  const el=$(bodyId); if(!el)return;
  const text=el.innerText||el.textContent||"";
  const done=()=>{if(btn){const o=btn.innerHTML;btn.innerHTML=ico('check')+" Copied";setTimeout(()=>btn.innerHTML=o,1200);}};
  if(navigator.clipboard&&navigator.clipboard.writeText){
    navigator.clipboard.writeText(text).then(done).catch(()=>fallbackCopy(el,done));
  }else{fallbackCopy(el,done);}
}
function fallbackCopy(el,done){
  let ok=false;
  if(el.tagName==="TEXTAREA"){   // hidden readonly draft source: copy a FRESH non-readonly off-screen textarea (copyNote's technique) -- iOS can't select() a readonly one
    const t=document.createElement("textarea"); t.value=el.value;
    t.style.cssText="position:fixed;left:-9999px;top:0;opacity:0";
    document.body.appendChild(t); t.select(); try{t.setSelectionRange(0,t.value.length);}catch(e){}
    try{ok=document.execCommand("copy");}catch(e){}
    document.body.removeChild(t);
  }else{
    const r=document.createRange();r.selectNodeContents(el);
    const s=getSelection();s.removeAllRanges();s.addRange(r);
    try{ok=document.execCommand("copy");}catch(e){}
    s.removeAllRanges();
  }
  if(ok)done();   // "Copied" only when the copy really happened
}
// per-code-block copy button (like docs sites) — copies just that block's raw text
function copyCode(btn){
  // a draft quote carries its clean paste-ready text in a hidden textarea (.cpsrc); a fence copies its <code>
  const src=btn.parentNode.querySelector(".cpsrc");
  const code=src||btn.parentNode.querySelector("code")||btn.parentNode.querySelector(".mdpre");
  if(!code)return;
  const text=src?src.value:(code.innerText||code.textContent||"");
  const done=()=>{const o=btn.innerHTML;btn.classList.add("ok");btn.innerHTML=ico('check')+" Copied";setTimeout(()=>{btn.innerHTML=o;btn.classList.remove("ok");},1200);};
  if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(text).then(done).catch(()=>fallbackCopy(code,done));}
  else fallbackCopy(code,done);
}
// Copy for inline code and links: ONE floating button in <body>, shown after a short hover (mouse only) next
// to the md()-rendered (classless) inline `code` or http(s) link under the pointer. It lives outside every row,
// so clicking it never opens the row under it. Headline rows (anchors unwrapped, one click target) and <pre>
// (fences have their own Copy) are skipped. Touch: none by design -- WebKit would swallow the row's first tap.
const FLCOPY_SKIP=".shline,.cr-rail-hl,.cr-tile-line--hl,pre,.xterm";
function copyTargetOf(t){
  if(!t||!t.closest)return null;
  if(t.closest(".lnkcopy"))return null;                               // the artifact chip is its own Copy
  const a=t.closest('a[href^="http"]'), k=t.closest("code");
  const el=a&&k?(a.contains(k)?a:k):(a||k);           // the OUTER one: [`x`](url) -> url; `curl https://...` -> the command
  if(!el||el.className||el.closest(FLCOPY_SKIP))return null;   // md() emits classless <code>/<a>; classed ones have their own Copy
  if(el.tagName==="A"&&el.nextElementSibling&&/\blnkcopy\b/.test(el.nextElementSibling.className||""))return null;   // already has its chip
  const link=el.tagName==="A", text=link?el.getAttribute("href"):(el.textContent||"");
  return text?{el,text,kind:link?"link":"code"}:null;
}
let _flBtn=null,_flEl=null,_flText="",_flHide=0,_flT=0;
function _flOff(){ if(_flBtn)_flBtn.hidden=true; _flEl=null; }
function _flShow(c){
  if(_flBtn&&_flBtn.classList.contains("ok"))return;                 // hold still while it says "Copied"
  if(!c.el.isConnected)return;                                        // the 2 s repaint detached it
  const rs=[...c.el.getClientRects()]; if(!rs.length)return;
  const r=rs[rs.length-1];
  if(!_flBtn){ _flBtn=document.createElement("button"); _flBtn.type="button"; _flBtn.className="codecopy flcopy";
    _flBtn.onclick=()=>copyText(_flText,()=>{_flBtn.classList.add("ok");_flBtn.innerHTML=ico('check')+" Copied";setTimeout(()=>{_flBtn.classList.remove("ok");_flOff();},900);}); document.body.appendChild(_flBtn); }
  if(_flEl===c.el&&!_flBtn.hidden)return;
  _flEl=c.el; _flText=c.text;
  const lbl=c.kind==="link"?"Copy link":"Copy";
  _flBtn.innerHTML=ico('copy')+" Copy"; _flBtn.title=lbl; _flBtn.setAttribute("aria-label",lbl);
  _flBtn.style.left=Math.max(4,Math.min(innerWidth-80,r.right+4))+"px"; _flBtn.style.top=Math.max(4,r.top-3)+"px";
  _flBtn.hidden=false;
}
function copyText(text,done){
  if(!text)return;
  const fb=()=>{const t=document.createElement("textarea");t.value=text;fallbackCopy(t,done);};
  if(navigator.clipboard&&navigator.clipboard.writeText)navigator.clipboard.writeText(text).then(done).catch(fb); else fb();
}
function _flOver(e){
  if(e.pointerType!=="mouse")return;                                  // touch/pen: no floating button
  if(_flBtn&&_flBtn.contains(e.target)){clearTimeout(_flHide);return;}
  clearTimeout(_flT); clearTimeout(_flHide);
  const c=e.buttons?null:copyTargetOf(e.target);                      // mid-drag (selecting): never pop over the text
  if(c)_flT=setTimeout(()=>_flShow(c),300); else _flHide=setTimeout(_flOff,250);
}
function _flAway(e){ if(!_flBtn||!_flBtn.contains(e.target)){clearTimeout(_flT);_flOff();} }
document.addEventListener("pointerover",_flOver);
document.addEventListener("pointerdown",_flAway,true);                // a press elsewhere (row click, drag start) hides it
document.addEventListener("scroll",()=>{clearTimeout(_flT);_flOff();},true);
// Claude Artifact chip (md() emits button.lnkcopy right after the link): copies its preceding anchor's href at click time.
function _lnkCopyClick(e){
  const b=e.target&&e.target.closest&&e.target.closest(".lnkcopy"); if(!b)return;
  e.stopPropagation(); e.preventDefault();                            // capture phase: the row/modal under it never sees the click
  const a=b.previousElementSibling, href=a&&a.getAttribute&&a.getAttribute("href");
  copyText(href,()=>{b.classList.add("ok");setTimeout(()=>b.classList.remove("ok"),1200);});
}
document.addEventListener("click",_lnkCopyClick,true);
function popOutEl(title,el){
  if(!el)return;
  const head=[...document.querySelectorAll("style, link[rel=stylesheet]")].map(e=>e.outerHTML).join("");
  const sprite=document.querySelector('svg.brandsprite')?.outerHTML||'';   // <use href="#i-…"> needs the sprite in the new document
  const w=window.open("","_blank");
  if(!w){alert("Popup blocked — allow popups for this page to open in a new tab.");return;}
  const theme=document.documentElement.classList.contains("light")?" class=light":"";   // carry dark/light into the new tab
  // Control Room scopes every rule under .tracker-next/.cr, so re-create that scope in
  // the new tab; classic bodies have no such ancestor and stay byte-identical.
  const scope=el.closest?el.closest(".tracker-next"):null;
  const cls=String(el.className||"");
  const bodyHtml=`<div class="${cls}" style="overflow:visible;max-height:none">${el.innerHTML}</div>`;
  const wrapped=scope?`<div class="${String(scope.className||"").replace(/"/g,'&quot;')}">${bodyHtml}</div>`:bodyHtml;
  w.document.write(
    `<!doctype html><html${theme}><head><meta charset=utf-8>`+
    `<meta name=viewport content="width=device-width, initial-scale=1">`+   // else mobile renders the tab at desktop width
    `<title>${esc(title)}</title>${head}`+
    `</head>`+
    `<body>${sprite}<div class=pw><h1>${esc(title)}</h1>${wrapped}</div></body></html>`);
  w.document.close();
  w.focus();   // move keyboard focus to the popped-out tab, not the parent window
}
function popOut(titleId,bodyId){
  const body=$(bodyId); if(!body)return;
  popOutEl(($(titleId)&&$(titleId).textContent)||"Tracker",body);
}
function flashTo(id){
  const el=$(id); if(!el||el.style.display==="none")return;
  el.scrollIntoView({behavior:"smooth",block:"start"});
  el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
  setTimeout(()=>el.classList.remove("flash"),1400);
}
document.addEventListener("keydown",e=>{if(e.key==="Escape"){closeDiff();closeMsg();closeBgDrawer();}});
// ---- per-session notes stack ----
// What the server says will actually happen to a pushed note — never guessed here.
// "turn" = live, its next turn-end delivers; "wake" = idle, waits for the next prompt
// or resume; "none" = this tool has no drain hook at all.
function attachPromptComplete(input){
  if(!input||input._promptCompleter)return;
  input._promptCompleter=true;
  let menu=null, options=[], selected=0, revision=0, token=null;
  function close(){revision++;if(menu){menu.remove();menu=null}options=[];token=null;input.setAttribute('aria-expanded','false')}
  function highlight(){if(menu)Array.from(menu.children).forEach((button,i)=>button.setAttribute('aria-selected',i===selected?'true':'false'))}
  function choose(index){
    const item=options[index], current=token;
    if(!item||!current||input.value!==current.value||input.selectionStart!==current.end){close();return}
    input.value=current.value.slice(0,current.start)+item.body+current.value.slice(current.end);
    const cursor=current.start+item.body.length;
    input.setSelectionRange(cursor,cursor);
    close();
    input.dispatchEvent(new Event('input',{bubbles:true}));
    fetch('/api/prompts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'use',name:item.name})}).catch(()=>{});
  }
  input.setAttribute('aria-autocomplete','list');
  input.setAttribute('aria-expanded','false');
  input.addEventListener('input',async function(){
    const value=input.value,end=input.selectionStart;
    const match=typeof end==='number'?value.slice(0,end).match(/(?:^|\s)!!([a-z0-9-]*)$/):null;
    if(!match){close();return}
    const seq=++revision, query=match[1], start=end-query.length-2;
    try{
      const response=await fetch('/api/prompts');
      const data=response.ok?await response.json():{};
      if(seq!==revision||input.isConnected===false||input.value!==value||input.selectionStart!==end)return;
      options=(Array.isArray(data.prompts)?data.prompts:[]).filter(p=>p&&typeof p.name==='string'&&typeof p.body==='string'&&p.name.startsWith(query));
      if(menu)menu.remove();menu=null;
      if(!options.length){close();return}
      token={value,start,end};selected=0;
      menu=document.createElement('div');menu.className='prompt-complete';menu.setAttribute('role','listbox');
      options.forEach((item,i)=>{
        const button=document.createElement('button');button.type='button';button.textContent=item.name;button.setAttribute('role','option');
        button.addEventListener('mousedown',e=>e.preventDefault());button.addEventListener('click',()=>choose(i));menu.appendChild(button);
      });
      if(!input.parentElement){close();return}
      if(input.parentElement.classList)input.parentElement.classList.add('prompt-complete-host');
      input.parentElement.appendChild(menu);highlight();input.setAttribute('aria-expanded','true');
    }catch(e){if(seq===revision)close()}
  });
  input.addEventListener('keydown',function(e){
    if(!menu||!options.length)return;
    if(e.key==='Escape'){e.preventDefault();close();return}
    if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();e.stopPropagation();selected=(selected+(e.key==='ArrowDown'?1:-1)+options.length)%options.length;highlight();return}
    if(e.key==='Enter'||e.key==='Tab'){e.preventDefault();e.stopPropagation();choose(selected)}
  });
  input.addEventListener('blur',close);
}
window.attachPromptComplete=attachPromptComplete;
document.addEventListener('focusin',function(e){
  const input=e.target;
  if(input&&input.matches&&input.matches('#noteinput,.crd-plan-input,.crd-note-queue-input,.crd-phone-input,.compose-input'))attachPromptComplete(input);
});
// prompt-complete end

const PUSH_SAYS={
  term:{toast:"Queued — the tracker types it in when this session goes idle",
        tip:"Queued — this session runs in a tracker terminal; the note is typed in when idle. Click to un-queue.",
        chip:ico('hourglass')+" queued · on idle"},
  turn:{toast:"Queued — lands when the session finishes this turn",
        tip:"Queued — the session picks it up when it finishes this turn. Click to un-queue.",
        chip:ico('hourglass')+" queued"},
  wake:{toast:"Queued — this session is idle, so it lands the next time it runs",
        tip:"Queued — this session is idle. It has no turn to finish, so the note lands the next time you prompt it or resume it. Click to un-queue.",
        chip:ico('hourglass')+" queued · on wake"},
  none:{toast:"Queued — this tool can't auto-deliver, use copy",
        tip:"Queued, but this tool has no hook to deliver it — use copy. Click to un-queue.",
        chip:ico('hourglass')+" queued · copy it"}};
function pushSays(){return PUSH_SAYS[(lastData&&lastData.push_when)||"turn"]||PUSH_SAYS.turn}
function renderNotes(notes){
  const el=$("notes_list"), nc=$("notec");
  if(!el)return;
  nc.textContent=notes.length||"";
  const says=pushSays();
  // display newest-first (server stores in append order; reverse for display)
  const rev=[...notes].reverse();
  const sessionNotes=notes.filter(n=>!n.scope||n.scope==="session");
  const queue=(lastData&&lastData.note_queue)||{};
  const toggle=`<button type="button" class="note-queue-toggle" onclick="pauseNoteQueue()">${queue.paused?"Resume queue":"Pause queue"}</button>`;
  el.innerHTML=toggle+(rev.length?rev.map((n,ri)=>{
    const idx=notes.length-1-ri;   // actual index in the server's array (for delete)
    const id=esc(JSON.stringify(n.id));
    const scope=n.scope||"session", sessionIndex=sessionNotes.findIndex(x=>x.id===n.id);
    const typing=scope==="session"&&queue.typing===n.id;
    const scoped=scope!=="session";
    const scopeLabel=scoped?`<span class="grey">scope: ${scope==="repo"?"repo":"all"}</span>`:"";
    const expiry=n.expires_label?`<span class="grey">expires ${esc(n.expires_label)}</span>`:"";
    const disabled=typing?' disabled title="being typed"':'';
    const reason=lastData&&lastData.note_hold==="paused"?"paused — terminal and hook delivery held except Send now":lastData&&lastData.note_hold;
    const hold=n.pushed&&reason?`<span class="grey"> held: ${esc(reason)}</span>`:"";
    const push=scoped?scopeLabel:n.pushed
      ?`<button type="button" onclick="toggleQueuedNote(${id})"${disabled} title="${typing?'being typed':esc(says.tip)}">${says.chip} · cancel</button>${hold}`
      :n.unconfirmed
        ?`<span class="link grey" onclick="pushNote(${idx})" title="This may already have been sent; queuing types it again">sent · not confirmed — re-queue</span>`
        :`<span class="link green" onclick="pushNote(${idx})" title="Send this into the live session">${ico('play')} push</span>`;
    return `<div class="noteitem${n.pushed?" queued":""}">`+
      // per-session notes are user-authored free text -- the control room already
      // renders these with mdHtml() (crd-note-row); same data, so md() here too.
      `<div class=ntxt>${md(n.text||"")}</div>`+
      `<div class=nft>`+
        `<span class="link blue" onclick="copyNote(${idx})" title="Copy to clipboard">${ico('copy')} copy</span>`+
        push+expiry+
        (!scoped&&n.pushed?`<button type="button" aria-label="Move note earlier" onclick="moveQueuedNote(${id},-1)"${disabled}${sessionIndex===0?' disabled':''}>${ico('arrow-up')}</button>`+
          `<button type="button" aria-label="Move note later" onclick="moveQueuedNote(${id},1)"${disabled}${sessionIndex===sessionNotes.length-1?' disabled':''}>${ico('arrow-down')}</button>`+
          `<button type="button" onclick="sendQueuedNoteNow(${id})"${disabled}>Send now</button>`:"")+
        `<button type="button" onclick="removeNote(${idx})"${disabled}>${ico('close')} remove</button>`+
      `</div></div>`;
  }).join(""):`<div class=empty>no notes yet</div>`);
}
async function addNote(){
  if(!cur){alert("Pick a session first");return}
  const inp=$("noteinput");
  const text=(inp.value||"").trim();
  if(!text)return;
  const sid=cur;
  const j=await sessJSON("/api/notes",{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({session:sid,text,scope:$("note-scope")?.value||"session",expires:$("note-expiry")?.value||""})});
  if(j===STALE||j.error)return;
  inp.value="";if(lastData)lastData.notes=j.notes||[];renderNotes((lastData&&lastData.notes)||[]);renderSide();
}
async function removeNote(idx){
  if(!cur)return;
  const sid=cur;
  const j=await sessJSON("/api/notes/delete",{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({session:sid,id:((lastData&&lastData.notes)||[])[idx]?.id||null,index:idx,scope:((lastData&&lastData.notes)||[])[idx]?.scope||"session",text:((lastData&&lastData.notes)||[])[idx]?.text,pushed:!!(((lastData&&lastData.notes)||[])[idx]&&((lastData&&lastData.notes)||[])[idx].pushed)})});
  if(j===STALE)return;
  if(j.error==="notes changed"){toast("Notes changed — list refreshed","");poll();return}
  if(j.error)return;
  if(lastData)lastData.notes=j.notes||[];renderNotes((lastData&&lastData.notes)||[]);renderSide();
}
async function pushNote(idx){
  if(!cur)return;
  const sid=cur;
  const j=await sessJSON("/api/notes/push",{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({session:sid,id:((lastData&&lastData.notes)||[])[idx]?.id||null,index:idx,text:((lastData&&lastData.notes)||[])[idx]?.text,pushed:!!(((lastData&&lastData.notes)||[])[idx]&&((lastData&&lastData.notes)||[])[idx].pushed)})});
  if(j===STALE)return;
  if(j.error==="notes changed"){toast("Notes changed — list refreshed","");poll();return}
  if(j.error)return;
  if(lastData)lastData.notes=j.notes||[];
  renderNotes(lastData?lastData.notes||[]:[]);renderSide();
  const now=(j.notes||[])[idx];
  if(now&&now.pushed) toast(pushSays().toast,"");
}
async function queueNoteAction(path, body){
  if(!cur)return;
  const j=await sessJSON(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({session:cur,...body})});
  if(j===STALE)return;
  if(j.error){toast(j.error,"");poll();return}
  if(lastData&&j.notes)lastData.notes=j.notes;
  if(lastData&&typeof j.paused==="boolean")lastData.note_queue={...(lastData.note_queue||{}),paused:j.paused};
  renderNotes(lastData?lastData.notes||[]:[]);renderSide();poll();
}
function pauseNoteQueue(){return queueNoteAction("/api/notes/pause",{paused:!((lastData&&lastData.note_queue)||{}).paused})}
function toggleQueuedNote(id){return queueNoteAction("/api/notes/push",{id,pushed:true})}
function sendQueuedNoteNow(id){return queueNoteAction("/api/notes/send-now",{id})}
function moveQueuedNote(id,delta){
  const notes=((lastData&&lastData.notes)||[]).filter(n=>!n.scope||n.scope==="session"), idx=notes.findIndex(n=>n.id===id), to=idx+delta;
  if(idx<0||to<0||to>=notes.length)return;
  return queueNoteAction("/api/notes/move",{id,to});
}
function copyNote(idx){
  if(!lastData)return;
  const txt=((lastData.notes||[])[idx]||{}).text||"";
  if(!txt)return;
  const done=()=>{};
  if(navigator.clipboard){navigator.clipboard.writeText(txt).catch(()=>{});}
  else{const el=document.createElement("textarea");el.value=txt;document.body.appendChild(el);el.select();try{document.execCommand("copy");}catch(e){}document.body.removeChild(el);}
  toast("Note copied","");
}
let flags=[], flagRevealedFor=null;   // which session we've already auto-revealed the panel for
async function loadFlags(){try{flags=await(await cachedJSON("/api/flags")).json()}catch(e){return}renderFlags()}
// one flag row — shared by the per-session panel and the cross-session list, so both
// inherit resolve/reopen/delete instead of the list growing its own half-working copy.
function flagRow(f,now,withWho){
  const s=sessions.find(x=>x.id===f.session);
  const who=withWho?`<div class=who onclick="jumpToFlag('${f.session}')" title="Open this session">`+
    `${esc((s&&(s.title||s.project))||f.project||f.session.slice(0,8))}</div>`:"";
  return `<div class="flag ${f.resolved?'done':'open'}">${who}`+
    `<div class=note>${f.resolved?ico('check')+' ':ico('flag')+' '}${esc(f.note)}</div>`+
    (f.context?`<div class=ctx>while: ${esc(f.context)}</div>`:"")+
    `<div class=ft><span>${ago(now-f.ts)}</span>`+
    `<span class="link blue" onclick="resolveFlag(${f.id})">${f.resolved?'reopen':ico('check')+' resolve'}</span>`+
    `<span class="link grey" onclick="delFlag(${f.id})">delete</span></div></div>`;
}
function renderFlags(){
  const mine=flags.filter(f=>f.session===cur).sort((a,b)=>(a.resolved-b.resolved)||b.ts-a.ts);
  const open=mine.filter(f=>!f.resolved).length;
  $("flagc").textContent=mine.length?`${open} open / ${mine.length}`:"";
  const bc=$("flagbtnc"); if(bc)bc.textContent=open?" · "+open:"";   // header button shows the open-flag count
  const now=listNow;
  $("flags").innerHTML=mine.length?mine.map(f=>flagRow(f,now,false)).join(""):
    "<div class=empty>no flags yet</div>";
  // an open flag on the session you're looking at shouldn't need a click to find: reveal the
  // (otherwise opt-in) panel. ONCE per selection — guarded like autoExpandedFor, else the 2s
  // poll would keep re-opening a panel you just closed.
  if(open&&cur&&flagRevealedFor!==cur){
    flagRevealedFor=cur;
    const c=$("flagcard"); if(c&&c.style.display==="none"){c.style.display="";const b=$("flagbtn"); if(b)b.classList.add("on");}
  }
  renderAllFlags();
}
// every session's flags in one list — the panel that makes a flag findable at all.
function renderAllFlags(){
  const openN=flags.filter(f=>!f.resolved).length;
  const n=$("allflagsn"); if(n)n.textContent=openN?openN:"";
  const btn=$("allflagsbtn"); if(btn){btn.classList.toggle("has",!!openN);
    btn.title=openN?`${openN} open flag${openN==1?'':'s'} across all sessions`:"Open flags across every session";}
  const box=$("allflags"); if(!box)return;
  const now=listNow;
  const all=flags.slice().sort((a,b)=>(a.resolved-b.resolved)||b.ts-a.ts);
  box.innerHTML=all.length?all.map(f=>flagRow(f,now,true)).join(""):
    "<div class=empty>no flags yet</div>";
}
// jump from the cross-session list to the flagged session (and open its Flags panel)
function jumpToFlag(sid){
  pick(sid);
  closeDrawer();
  const c=$("flagcard"); if(c){c.style.display="";const b=$("flagbtn"); if(b)b.classList.add("on");
    c.scrollIntoView({behavior:"smooth",block:"nearest"});}
}
function toggleAllFlags(){
  const box=$("allflags"); if(!box)return;
  const show=box.style.display==="none";
  box.style.display=show?"":"none";
  const b=$("allflagsbtn"); if(b)b.classList.toggle("on",show);
  if(show)renderAllFlags();
}
async function addFlag(){
  if(!cur){alert("Pick a session first");return}
  const sid=cur;
  const note=prompt("Flag an issue or gap to resolve:");
  if(!note||!note.trim())return;
  const s=sessions.find(x=>x.id===sid)||{};
  await fetch("/api/flags",{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({session:sid,project:s.project||"",note,context:($("nowtext").textContent||"").replace(/[▶▍]/g,"").trim()})});
  loadFlags();
}
async function flagAction(path,id){
  await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({id})});
  loadFlags();
}
// the Flags panel is opt-in: hidden until the header "Flag an issue" button reveals it
function toggleFlags(){
  const c=$("flagcard"); if(!c)return;
  const show=c.style.display==="none";
  c.style.display=show?"":"none";
  const b=$("flagbtn"); if(b)b.classList.toggle("on",show);
  if(show)c.scrollIntoView({behavior:"smooth",block:"nearest"});
}
function resolveFlag(id){flagAction("/api/flags/resolve",id)}
function delFlag(id){if(confirm("Delete this flag?"))flagAction("/api/flags/delete",id)}
function toggleRaw(){const r=$("raw");
  if(r.style.display==="none"){r.textContent=lastData?JSON.stringify(lastData,null,2):"no data yet";r.style.display="block"}
  else r.style.display="none";
}
$("q").addEventListener("keydown",e=>{if(e.key==="Enter")doSearch();if(e.key==="Escape")clearSearch();});
$("dq").addEventListener("keydown",e=>{if(e.key==="Escape"){clearDetailSearch();e.stopPropagation();}});
setBell();
start();

// Collapsible panels: the chevron in each card header toggles its body. State lives on the
// static .card element, so it survives the 2s re-render (which only rewrites inner content) —
// no persistence needed. One delegated handler covers every panel: State, Activity, background.
function toggleCard(h){const on=h.parentElement.classList.toggle("collapsed");h.setAttribute("aria-expanded",!on);}
document.querySelectorAll(".card>h2").forEach(h=>{h.tabIndex=0;h.setAttribute("role","button");h.setAttribute("aria-expanded","true");});
document.addEventListener("click",e=>{if(e.target.closest("button,a,input,textarea,select"))return;const h=e.target.closest(".card>h2");if(h)toggleCard(h);});
document.addEventListener("keydown",e=>{if(e.key!=="Enter"&&e.key!==" ")return;const h=e.target.closest&&e.target.closest(".card>h2");if(h&&e.target===h){e.preventDefault();toggleCard(h);}});

document.addEventListener("keydown",e=>{
  const open=$("msgmodal").style.display==="flex"||$("diffmodal").style.display==="flex";
  if(!open)return;
  if(e.key==="ArrowLeft"){navModal(-1);e.preventDefault();}
  else if(e.key==="ArrowRight"){navModal(1);e.preventDefault();}
});
// `r` = Refresh now. Skipped while typing (input/textarea/select/contenteditable), inside a terminal
// (.xterm / #cr-term-root), with ctrl/meta/alt/shift held, on key repeat, or with a modal/dialog open.
document.addEventListener("keydown",e=>{
  if(e.key!=="r"||e.defaultPrevented||e.repeat||e.ctrlKey||e.metaKey||e.altKey||e.shiftKey)return;
  const t=e.target;
  if(t&&(/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)||t.isContentEditable||(t.closest&&t.closest(".xterm,#cr-term-root"))))return;
  if($("msgmodal").style.display==="flex"||$("diffmodal").style.display==="flex"||document.querySelector('.cr-dialog-layer[aria-hidden="false"]'))return;
  refreshNow();
});

// ---- generic windowed list: render a growing window, reveal +30 on scroll,
// survive the 2s poll (persisted window + preserved scroll position). Used by
// every list panel so "scroll to load older" works app-wide.
// opts (optional): {total, more}. total = full count incl. entries not yet loaded
// (server-paginated panels); more() = async ()=>{items,total}|null fetching the
// next batch. Omit both for fully in-memory panels.
let _win={};
// Advance a windowed panel by one batch: reveal the next 30 already-loaded items,
// or fetch the next server page when the local window is exhausted. Both triggers
// (scroll + IntersectionObserver) call this — keep the load path in one place.
function _winAdvance(elId){
  const el=$(elId); if(!el||!el._items||!el._items.length) return;
  const n=_win[elId]||30;
  if(n<el._items.length){ _win[elId]=n+30; winList(elId, el._items, el._render, el._empty, el._opts); }
  else if(el._opts && el._opts.more && !el._loading){   // window exhausted: fetch older from the server
    el._loading=true;
    el._opts.more().then(res=>{ el._loading=false;
      if(res){ _win[elId]=(_win[elId]||30)+30; el._opts.total=res.total; winList(elId, res.items, el._render, el._empty, el._opts); }
    }, ()=>{ el._loading=false; });
  }
}
function winList(elId, items, render, empty, opts){
  opts=opts||{};
  const el=$(elId); if(!el)return;
  el._render=render; el._empty=empty; el._opts=opts;
  if(!items||!items.length){ el.innerHTML="<div class=empty>"+empty+"</div>"; _win[elId]=30; el._items=[]; return; }
  el._items=items;
  const total=opts.total!=null?opts.total:items.length;
  const shown=Math.min(_win[elId]||30, items.length);
  const top=el.scrollTop;
  let html=items.slice(0,shown).map(render).join("");
  const older=total-shown;                 // local window + server-side not-yet-loaded
  if(older>0) html+=`<div class=loadmore>${ico('arrow-down')} ${older} older — scroll to load</div>`;
  el.innerHTML=html;
  el.scrollTop=top;
  // Load the next batch as the "↓ older" sentinel nears the bottom of THIS box.
  // Two triggers, for reliability: a scroll handler (fires on every scroll) and an
  // IntersectionObserver with a prefetch margin (visibility-driven — catches the
  // momentum / sub-pixel / trackpad cases the scroll math can miss).
  if(!el._wired){ el._wired=true;
    el.addEventListener("scroll",()=>{ if(el.scrollTop+el.clientHeight>=el.scrollHeight-64) _winAdvance(elId); });
    if(window.IntersectionObserver)
      el._io=new IntersectionObserver(es=>{ if(es.some(e=>e.isIntersecting)) _winAdvance(elId); },
                                      {root:el, rootMargin:"0px 0px 240px 0px"});
  }
  if(el._io){ el._io.disconnect();             // last render's sentinel is gone; watch the new one
    const sentinel=el.querySelector(".loadmore");
    if(sentinel) el._io.observe(sentinel);
  }
}
