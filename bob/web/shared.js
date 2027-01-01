/* Shared widgets moved verbatim from app.js land in S4. */

/* ---- termSplit (lifted verbatim from app.js, S4) ---- */

const TSPLITS={};   // key -> latest split built for that key (so Close/Snapshot/Restore need no DOM query)

// Resolve a semantic token to a concrete colour for SVG/mermaid, which need a
// value rather than a stylesheet rule. The token stays the source of truth;
// the var() fallback keeps non-browser callers (tests, SSR) honest.
function _uiToken(name, node){
  try{
    if(typeof getComputedStyle==="function"){
      const root=node||(typeof document!="undefined"&&document.documentElement)||null;
      if(root){ const val=getComputedStyle(root).getPropertyValue(name); if(val&&val.trim())return val.trim(); }
    }
  }catch(e){}
  return "var("+name+")";
}
function _seriesColors(){
  try{
    if(typeof window!=="undefined"&&window.UI&&window.UI.palette&&typeof window.UI.palette.series==="function"){
      const colours=window.UI.palette.series();
      if(colours&&colours.length)return colours;
    }
  }catch(e){}
  const out=[];
  for(let i=1;i<=8;i++)out.push("var(--series-"+i+")");
  out.push("var(--series-other)");
  return out;
}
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

/* ---- md (lifted verbatim from app.js, S4) ---- */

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

/* ---- mdBlock (lifted verbatim from app.js, S4) ---- */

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
              return `<div class="cblock mmdfall"><div class=mmdftag>${ico("diagram")} mermaid: ${esc(t)}</div><button class=codecopy data-kind="ghost" data-size="sm" onclick="copyCode(this)" title="Copy this block">${ico('copy')}<span class="ui-btn__label">Copy</span></button><pre class=mdpre><code>${esc(src)}</code></pre></div>`; })();
        out.push(`<div class="mmd-slot" data-mmd-src="${b64}">${fallback}</div>`); continue; }
      out.push(`<div class=cblock><button class=codecopy data-kind="ghost" data-size="sm" onclick="copyCode(this)" title="Copy this block">${ico('copy')}<span class="ui-btn__label">Copy</span></button><pre class=mdpre><code>${esc(src)}</code></pre></div>`); continue; }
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
        : `<div class="cblock dq"><button class=codecopy data-kind="ghost" data-size="sm" onclick="copyCode(this)" title="${isDraft?"Copy this draft":"Copy this quote"}">${ico('copy')}<span class="ui-btn__label">Copy</span></button><textarea class=cpsrc hidden readonly>${esc(raw)}</textarea><blockquote class=mdq>${inner}</blockquote></div>`); continue; }
    if(!l.trim()){ i++; continue; }
    const p=[];
    while(i<L.length&&L[i].trim()&&!/^\s*>/.test(L[i])&&!/^#{1,6}\s/.test(L[i])&&!/^\s*[-*+]\s+/.test(L[i])&&!/^\s*\d+\.\s+/.test(L[i])&&!/^\s*```/.test(L[i])&&!(L[i].includes("|")&&i+1<L.length&&sep(L[i+1]))){ p.push(L[i]); i++; }
    out.push(`<p class=mdp>${file?md(p.join(" ")):md(p.join("\n")).replace(/\n/g,"<br>")}</p>`);
  }
  return out.join("");
}

/* ---- mermaid (lifted verbatim from app.js, S4) ---- */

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
    flow.push(`classDef ssp fill:${_uiToken("--surface-inverse")},stroke:${_uiToken("--line-strong")},color:${_uiToken("--text-inverse")}`);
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
    flow.push(`classDef jsec fill:${_uiToken("--surface-inverse")},stroke:${_uiToken("--line-strong")},color:${_uiToken("--text-inverse")}`);
    flow.push(`class ${secIds.join(",")} jsec`);
  }
  return _mermaidSvgFlow(flow.join("\n"));
}

// ---- pie → dedicated small SVG (no flowchart reuse — a proportional slice with a percent
// legend is nothing the flow layout would give). Colours cycle a fixed palette so a
// repeated diagram stays visually stable; slice text goes to the legend, not the arc, so
// long labels don't overflow the wedge.
function _mermaidPieSvg(src){
  const palette=_seriesColors();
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
    const large=sweep>Math.PI?1:0, fill=palette[i%palette.length];
    // Guard: a single-slice pie can't be drawn as an arc — render the full circle instead
    if(slices.length===1){ arcs.push(`<circle class=mmdn cx="${cx}" cy="${cy}" r="${R}" fill="${fill}"/>`); }
    else { arcs.push(`<path class=mmdn d="M${cx},${cy} L${x1.toFixed(1)},${y1.toFixed(1)} A${R},${R} 0 ${large} 1 ${x2.toFixed(1)},${y2.toFixed(1)} Z" fill="${fill}" stroke-width="1.5"/>`); }
    angle+=sweep;
  });
  const legX=225; let legY=32;
  const legend=slices.map((s,i)=>{
    const pct=(s.value/total*100).toFixed(1), fill=palette[i%palette.length];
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
    parts.push(`<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="5" fill="${_seriesColors()[0]}"/>`);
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
// second palette). Both views now read the same semantic --surface-*/--text-*/
// --line-* tokens (palette parity, W4 PP0), with dark values on
// `:root[data-theme="dark"]`. getComputedStyle(el) already resolves through
// whichever scope `el` sits in (classic region, CR root, or a force-theme
// pane) — this only needs to pick the right variable NAMES, mirroring
// ext_vt.js's _xtermTheme(el).
function _mermaidThemeVars(el){
  // One palette for both views: the semantic tokens resolve through whichever
  // scope `el` sits in (classic region, CR root, or a force-theme pane).
  const node=el||document.documentElement;
  const v=(name)=>_uiToken(name, node);
  return {
    background: v("--surface-raised"),
    primaryColor: v("--surface-top"),
    primaryTextColor: v("--text-primary"),
    primaryBorderColor: v("--line-default"),
    lineColor: v("--line-strong"),
    secondaryColor: v("--surface-sunken"),
    tertiaryColor: v("--surface-note"),
    textColor: v("--text-primary"),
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
// the hand-rolled renderer already uses (app.css's `.mmd{background:var(--surface-sunken);...}` —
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

/* ---- modelChip (lifted verbatim from app.js, S4) ---- */

// Model marker (classic sidebar row + session header): the server's model_label as the same
// .cr-model-chip the control room uses; raw id in the tooltip.
const modelChipHtml=(label,id)=>`<span class=cr-model-chip title="${esc(id||"").replace(/"/g,"&quot;")}">${esc(label)}</span>`;

/* ---- seen (lifted verbatim from app.js, S4) ---- */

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

/* ---- gallery (lifted verbatim from app.js, S4) ---- */

// One gallery renderer for both detail views; the server supplies the refs and media.
function renderImageGallery(container, sid, images, opts){
  opts=opts||{};
  if(!container)return;
  images=Array.isArray(images)?images:[];
  if(container.classList&&container.classList.add){ try{container.classList.add("ui-card");}catch(e){} }
  if(container.setAttribute)container.setAttribute("data-kind","section");
  container.hidden=!images.length;
  if(!images.length){container._imageSignature=null;container.replaceChildren();return;}
  const signature=JSON.stringify([sid,images,!!opts.open]);
  if(container._imageSignature===signature)return;
  const expanded=opts.open ? true : (container._imageSid===sid && container._imageExpanded===true);
  container._imageSid=sid; container._imageExpanded=expanded; container._imageSignature=signature;
  container.replaceChildren();
  const grid=document.createElement('div');grid.className='image-gallery-grid';grid.hidden=!expanded;
  // opts.open: the grid is open and the inner "Images (N)" toggle is left out,
  // because the rail's Images tab already IS the toggle (the classic call
  // passes nothing and keeps its toggle + collapsed start).
  if(!opts.open){
    const toggle=document.createElement('button');
    toggle.type='button'; toggle.className='image-gallery-toggle';
    toggle.textContent='Images ('+images.length+')';
    toggle.setAttribute('aria-expanded',String(expanded));
    toggle.onclick=()=>{grid.hidden=!grid.hidden;container._imageExpanded=!grid.hidden;toggle.setAttribute('aria-expanded',String(!grid.hidden));};
    container.append(toggle);
  }
  images.forEach((image,i)=>{
    const url='/api/image?id='+encodeURIComponent(sid)+'&ref='+encodeURIComponent(image.ref);
    const button=document.createElement('button');button.type='button';button.className='image-gallery-item';
    button.setAttribute('aria-label','Open image '+(i+1));
    const thumb=document.createElement('img');thumb.loading='lazy';thumb.src=url;thumb.alt='Image '+(i+1);
    button.appendChild(thumb);button.onclick=()=>openImageLightbox(url,i+1,image.ref);grid.appendChild(button);
  });
  container.append(grid);
}
function openImageLightbox(url,index,ref,opts){
  if(typeof window!=="undefined"&&window.UI&&window.UI.modals&&typeof window.UI.modals.open==="function"){
    const image=document.createElement('img');image.src=url;image.alt='Image '+index;
    const sid=(typeof lastData!=="undefined"&&lastData&&lastData.id)||(typeof cur!=="undefined"?cur:"");
    const ro=opts||((sid&&ref)?{route:{name:"session.image",sid:sid,value:String(ref)},parent:{name:"session",sid:sid}}:{});
    window.UI.modals.open({size:'media',title:'Image '+index,body:image,
      route:ro.route,parent:ro.parent,routePush:ro.routePush});
    return;
  }
}

// Switch the view (Control Room vs classic) and persist it to the server's
// UI_VIEW key. The view is server-owned (config.UI_VIEW), so a switch here
// applies everywhere; a read-only refusal still applies to this tab only and
// says why. UI.view.set() does the document-level work (data-view + region
// toggles + the ui:view event); this only adds the persistence.
function chooseView(mode){
  mode = mode === "cr" ? "cr" : "classic";
  var apply = function(){ if(window.UI&&UI.view&&typeof UI.view.set==="function") UI.view.set(mode); };
  try {
    fetch("/api/config", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({key: "UI_VIEW", value: mode})
    }).then(function(r){ return r.json().then(function(j){ return {ok: r.ok, j: j}; }); })
      .then(function(res){
        if(res.ok){ apply(); return; }
        // Read-only (or another refusal): apply to this tab only, say why.
        apply();
        if(window.UI&&UI.toast){
          UI.toast({title: "View not saved", body: (res.j && res.j.error) || "This view is read-only here."});
        }
      })
      .catch(function(){ apply(); });
  } catch(e) { apply(); }
}
window.chooseView = chooseView;

/* ---- diff (lifted verbatim from app.js, S4) ---- */

let curDiffOperation="";
const isMd=p=>/\.(md|markdown|mdx)$/i.test(p||"");
function _diffError(code){
  curDiffOps=[]; curDiffText=null;
  const body=$("diffbody"); if(!body)return;
  body.innerHTML="";
  if(window.UI&&UI.route&&typeof UI.route.errorState==="function"){
    body.appendChild(UI.route.errorState(code||"DL-FILE",
      {label:"this session",route:{name:"session",sid:cur}}));
  } else body.textContent=code||"error";
}
async function openDiff(i,opts){
  const f=curFiles[i]; if(!f||!cur)return;
  _setNav(openDiff,i,curFiles.length);
  curDiffFile=f; curDiffOps=[]; diffExpand=[]; curDiffText=null; diffAllExpanded=false;
  curDiffOperation=opts&&opts.operation||"";
  diffMode=!curDiffOperation&&isMd(f.path)?"md":"diff";   // a routed edit shows the diff
  $("diffname").textContent=base(f.path);
  $("diffpath").textContent=f.path;
  updateMdToggle();
  $("diffbody").innerHTML="<div class=empty>loading…</div>";
  const ro=opts||(f.ref?{route:{name:"session.diff",sid:cur,value:f.ref},parent:{name:"session",sid:cur}}:{});
  _openModal($("diffmodal"),"lg",ro);
  $("diffmodal").style.display="flex";
  const ref=f.ref||"";
  if(!ref){ _diffError("DL-TOKEN"); return; }
  try{const d=await sessJSON(`/api/diff?id=${encodeURIComponent(cur)}&ref=${encodeURIComponent(ref)}`);
      if(d===STALE)return;
      if(d&&d.code){ _diffError(d.code); return; }
      curDiffOps=(d.ops||[]).reverse();}   // newest edit first
  catch(e){curDiffOps=[];}
  try{const r=await sessJSON(`/api/file?id=${encodeURIComponent(cur)}&ref=${encodeURIComponent(ref)}`);
      if(r===STALE)return;
      if(!r.error) curDiffText=r.content||"";}catch(e){}   // full file → GitHub-style context expansion
  await renderDiffView();
  if(curDiffOperation){
    const match=$("diffbody").querySelector(".diffop.reveal-hit");
    if(match)match.scrollIntoView({block:"nearest"});
  }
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
    `<div class="diffop${curDiffOperation&&op.id===curDiffOperation?' reveal-hit':''}"${op.id?` data-op="${esc(op.id)}"`:''}><div class=diffhd><span class="kind ${op.kind==='created'?'new':''}">${op.kind}</span>`+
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
function closeDiff(){_closeModal($("diffmodal"));}

/* ---- openText (lifted verbatim from app.js, S4) ---- */

// Shared overlays open through the UI modal router so Escape, the stack and
// focus come from one place; the markup ids stay for the classic/CR callers.
// ---- popup ownership (B4): an async opener captures a token, and a late
// response is dropped if a newer popup opened or this one closed since. ----
var POPUP_SEQ=0;
function popupToken(){ POPUP_SEQ++; return POPUP_SEQ; }
function popupAlive(seq){ return !!seq&&seq===POPUP_SEQ; }
function _openModal(root,size,opts){
  if(!root)return null;
  popupToken();
  try{
    if(typeof window!=="undefined"&&window.UI&&window.UI.modals&&typeof window.UI.modals.open==="function"){
      const o={size:size||"md",adopt:root};
      if(opts&&opts.route){ o.route=opts.route; o.parent=opts.parent||null; o.routePush=opts.routePush; }
      const layer=window.UI.modals.open(o);
      root._uiModalLayer=layer;
      return layer;
    }
  }catch(e){}
  return null;
}
function _closeModal(root){
  if(!root)return;
  if(root.id==="msgmodal") _popupGotoSet(null);   // a fresh overlay never inherits the last popup's target
  popupToken();                                    // a late response must not write into the closed popup
  const layer=root._uiModalLayer;
  if(layer&&typeof layer.close==="function"){
    root._uiModalLayer=null;
    try{layer.close();}catch(e){}
  }
  root.style.display="none";
}
// generic readable modal: title + optional time + markdown body
function openText(title,when,text,opts){
  _popupGotoSet(opts&&opts.goto);
  $("msgtitle").textContent=title;
  $("msgwhen").textContent=when||"";
  $("msgbody").className="msgbody mdmode";
  // opts.html is already-escaped literal markup (a script block + its Explain
  // row) appended after the markdown, so the script never goes through md().
  var mdHtmlBody=mdBlock(text)||"";
  var extra=(opts&&opts.html)?String(opts.html):"";
  $("msgbody").innerHTML=(mdHtmlBody+extra)||"<span class=muted>(empty)</span>";
  upgradeMermaidIn($("msgbody"));
  _openModal($("msgmodal"),"md",opts);
  $("msgmodal").style.display="flex";
}
// ---- cost chip + modal (the server owns every number; this only formats and lays out) ----
function _usd(v){ return v==null?"?":"$"+v.toFixed(Math.abs(v)<0.01&&v!==0?4:2); }
function _ntok(n){ n=n||0; return n>=1e6?(n/1e6).toFixed(1)+"M":n>=1e3?Math.round(n/1e3)+"k":String(n); }

/* ---- context (lifted verbatim from app.js, S4) ---- */

function contextSeriesToggle(button){ contextSeriesSetOpen(button.parentNode,button.getAttribute("aria-expanded")!=="true"); }
function contextSeriesHtml(series){
  const pts=(Array.isArray(series)?series:[]).filter(p=>Array.isArray(p)&&typeof p[0]==="number"&&Number.isFinite(p[0])&&p[0]>0&&typeof p[1]==="number"&&Number.isFinite(p[1])&&p[1]>=0);
  if(!pts.length) return "";
  const begin=pts[0][0], end=pts[pts.length-1][0], span=end-begin, max=Math.max(1,...pts.map(p=>p[1]));
  const xy=pts.map((p,i)=>[5+(span>0?(p[0]-begin)/span:(pts.length>1?i/(pts.length-1):.5))*110, 26-p[1]/max*22]);
  const labels=pts.map(p=>esc(new Date(p[0]*1000).toLocaleString())+": "+esc(Number(p[1]).toLocaleString())+" tokens");
  const marks=xy.map((v,i)=>`<g class="ctx-point ui-spark__point" tabindex="0" aria-label="${labels[i]}"><line x1="${v[0]}" x2="${v[0]}" y1="1" y2="29"></line><circle cx="${v[0]}" cy="${v[1]}" r="5"><title>${labels[i]}</title></circle></g>`).join("");
  const rows=pts.map((p,i)=>`<tr><td>${esc(new Date(p[0]*1000).toLocaleString())}</td><td>${esc(Number(p[1]).toLocaleString())}</td></tr>`).join("");
  // Icon-only toggle: "Context history data" is its accessible name (aria-label),
  // never visible text; the glyph comes from ico() so it follows the
  // Config icon style. Both headers (classic and Control Room) share this builder.
  return `<div class="ctx-history"><svg class="ctx-series ui-spark" data-kind="line" viewBox="0 0 120 30" role="img" aria-label="Context over time; peak per bucket"><polyline class="ui-spark__line" points="${xy.map(v=>v.join(",")).join(" ")}"></polyline>${marks}</svg><div class="ctx-data"><button class="ctx-toggle ui-btn ui-button" data-kind="icon" data-size="sm" type="button" aria-expanded="false" aria-label="Context history data" onclick="contextSeriesToggle(this)">${typeof ico==="function"?ico("diagram"):'<span class="ico ico-glyph" aria-hidden="true">▦</span>'}</button><div class="ctx-table" hidden><table><thead><tr><th>Time</th><th>Tokens</th></tr></thead><tbody>${rows}</tbody></table></div></div></div>`;
}
function contextPeakHtml(a){
  if(!a || typeof a.ctx_peak!=="number" || !Number.isFinite(a.ctx_peak) || a.ctx_peak<0) return "";
  const label=esc(_ntok(a.ctx_peak))+" peak context", n=a.ctx_peak_relative;
  const bar=typeof n==="number" && Number.isFinite(n)?
    `<svg class="ctxpeak-bar" viewBox="0 0 100 6" role="img" aria-label="relative to the largest agent in this session"><title>relative to the largest agent in this session</title><rect width="${Math.max(0,Math.min(100,n))}" height="6" rx="2"></rect></svg>`:"";
  return `<span class="ctxpeak ui-meter" data-kind="bar">${label}${bar}</span>`;
}

/* ---- cost (lifted verbatim from app.js, S4) ---- */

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
    return `<section class="usage-mix-bar ui-meter" data-kind="stack"><h3>${esc(title)}</h3><p>Total: ${totalText} tokens</p><svg viewBox="0 0 100 10" preserveAspectRatio="none" role="img" aria-label="${esc(title)}; values in table below">${rects}</svg><table><thead><tr><th>Component</th><th>Tokens</th><th>Share</th></tr></thead><tbody>${rows}</tbody></table></section>`;
  }
  return `<div class="usage-mix ui-card" data-kind="section"><h2>Token composition</h2>${m.cache_hit_pct==null?"":"<p>Cache hit: "+esc(String(m.cache_hit_pct))+"%</p>"}${bar("Input",m.input_segments,m.input_total)}${bar("Output",m.output_segments,m.out_total)}${m.note?"<p>"+esc(m.note)+"</p>":""}</div>`;
}
function openCostModal(c,mix,opts){
  const sid=(typeof lastData!=="undefined"&&lastData&&lastData.id)||(typeof cur!=="undefined"?cur:"");
  const ro=opts||(sid?{route:{name:"session.cost",sid:sid},parent:{name:"session",sid:sid}}:{});
  openText("Cost",(c&&c.basis)||"",costModalMd(c),ro);
  if(mix) document.getElementById("msgbody").insertAdjacentHTML("beforeend",usageMixHtml(mix));
}

/* ---- openMsg (lifted verbatim from app.js, S4) ---- */

// The narration key is chronological (0 = oldest) in the FULL narration, so
// new arrivals and older-page loads never move an existing link.
 function openMsg(i,opts){const n=curNarr[i]; if(!n)return; _setNav(openMsg,i,curNarr.length,{len:()=>curNarr.length,live:true}); let key="n"+i; try{const total=(typeof lastData!=="undefined"&&lastData&&lastData.narrative_total!=null)?lastData.narrative_total:curNarr.length; key="n"+Math.max(0,total-1-i);}catch(e){} const ro=opts||{route:{name:"session.msg",sid:cur,value:key},parent:{name:"session",sid:cur}}; if(!ro.goto)ro.goto={kind:"narration",key:n.id||"",t:n.t,sid:(typeof cur!=="undefined"&&cur!=null?String(cur):"")}; openText(n.from_agent?"Message from "+(n.from_agent.name||"agent"):"Narration",tago(n.t),n.text,ro);}

/* ---- closeMsg (lifted verbatim from app.js, S4) ---- */

function closeMsg(){_closeModal($("msgmodal"));}

/* ---- pending permission scripts + Explain (part 1: full script, AI summary) ---- */

// Everything this block draws goes through esc(): a script is data, never markdown.
// The decisions panels and the ask modal both use cmdBlockHtml.
function _num(n){
  n=Number(n)||0; var s=String(n), out="", c=0;
  for(var i=s.length-1;i>=0;i--){ out=s.charAt(i)+out; if(++c===3&&i>0){ out=","+out; c=0; } }
  return out;
}
function cmdFence(text){
  var s=String(text==null?"":text), best=0, run=0;
  for(var i=0;i<s.length;i++){ if(s.charAt(i)==="`"){ run++; if(run>best)best=run; } else run=0; }
  var f="", n=Math.max(3,best+1);
  for(var j=0;j<n;j++) f+="`";
  return f+"\n"+s+"\n"+f;
}
// The Copy control is a real UI.button in its own flow row, so it never sits on
// top of the script (the old absolute .codecopy overlapped the first lines in
// every palette and mode). Built with UI.button when the page has it, and the
// exact string handler means it works the same before UI's listeners exist.
function _copyBtnHtml(){
  var fallback='<button type="button" class="ui-btn ui-button pcmd-copy" data-kind="ghost" data-size="sm" onclick="copyRaw(this)" aria-label="Copy this script">'+
    (typeof ico==="function"?ico("copy"):"")+'<span class="ui-btn__label">Copy</span></button>';
  try{
    if(typeof UI!=="undefined"&&UI.button&&typeof document!=="undefined"&&document.createElement){
      var el=UI.button("Copy",{kind:"ghost",size:"sm",icon:"copy",class:"pcmd-copy",onClick:"copyRaw(this)"});
      if(el&&el.setAttribute) el.setAttribute("aria-label","Copy this script");
      if(el&&el.outerHTML) return el.outerHTML;
    }
  }catch(e){}
  return fallback;
}
function cmdBlockHtml(cmd){
  cmd=String(cmd==null?"":cmd);
  // data-raw carries the exact script; a literal CR would be normalised to LF by the
  // HTML parser, so each one is written as &#13; and decoded back on read.
  var raw=esc(cmd).replace(/\r/g,"&#13;");
  return '<div class="cblock pcmd-cblock" data-raw="'+raw+'">'+
    '<div class="pcmd-toolbar">'+_copyBtnHtml()+'</div>'+
    '<pre class="mdpre pcmd-pre"><code>'+esc(cmd)+'</code></pre></div>';
}
function fallbackCopy(el,done){
  let ok=false;
  if(el.tagName==="TEXTAREA"){   // iOS needs a fresh non-readonly textarea, not the hidden readonly source.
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
  return ok;
}
function copyRaw(btn){
  if(!btn)return;
  var block=null;
  try{ if(btn.closest) block=btn.closest(".pcmd-cblock")||btn.closest(".cblock"); }catch(e){}
  if(!block) block=btn.parentNode;
  var text=block&&block.getAttribute?block.getAttribute("data-raw"):"";
  if(text==null)text="";
  var done=function(){
    var old=btn.innerHTML; btn.classList.add("ok");
    btn.innerHTML=(typeof ico==="function"?ico("check"):"")+'<span class="ui-btn__label">Copied</span>';
    setTimeout(function(){ btn.innerHTML=old; btn.classList.remove("ok"); },1200);
  };
  // A textarea/`<code>` copy normalises CR to LF, so it cannot carry this script
  // exactly. Say so rather than hand over a changed script; an LF-only script
  // still copies fine through the existing fallback.
  var fallback=function(){
    var hasCR=text.indexOf("\r")>=0;
    if(!hasCR){
      try{ if(fallbackCopy({tagName:"TEXTAREA",value:text},done))return; }catch(e){}
    }
    if(typeof UI!=="undefined"&&typeof UI.toast==="function"){
      UI.toast(hasCR?"Copy can\u2019t keep this script\u2019s line endings exactly. Copy it in the session\u2019s terminal.":"Copy failed. Select the script and copy it.");
    }
    btn.classList.add("bad");
    var old=btn.innerHTML;
    btn.innerHTML='<span class="ui-btn__label">Copy failed</span>';
    setTimeout(function(){ btn.innerHTML=old; btn.classList.remove("bad"); },1600);
  };
  if(typeof navigator!=="undefined"&&navigator.clipboard&&navigator.clipboard.writeText){
    navigator.clipboard.writeText(text).then(done).catch(fallback);
  }else fallback();
}
// The first line made only of three or more backticks is the fence; the body runs to the
// next line that is exactly that fence. The server's md_fence guarantees the fence is
// longer than any backtick run in the script, so a CR and a trailing newline survive.
function fencedCmdHtml(d,q,prose){
  d=d||{};
  if(d.kind!=="permission"||d.tool!=="Bash")return null;
  var s=String(q==null?"":q), lines=s.split("\n"), off=0, at=-1, F="";
  for(var i=0;i<lines.length;i++){
    if(/^```+$/.test(lines[i])){ at=off; F=lines[i]; break; }
    off+=lines[i].length+1;
  }
  if(at<0)return null;
  var bodyStart=at+F.length;
  if(s.charAt(bodyStart)!=="\n")return null;
  var closeAt=s.indexOf("\n"+F,bodyStart);
  if(closeAt<0)return null;
  var after=closeAt+1+F.length;
  if(after<s.length&&s.charAt(after)!=="\n")return null;
  var body=s.slice(bodyStart+1,closeAt);
  var before=s.slice(0,at).replace(/\n$/,"");
  var tail=s.slice(after<s.length?after+1:after);
  function draw(x){ return typeof prose==="function"?prose(x):esc(x); }
  return draw(before)+cmdBlockHtml(body)+draw(tail);
}
function keepCmdView(root,paint){
  var keep=[], focus=null;
  try{
    var nodes=root&&root.querySelectorAll?root.querySelectorAll("details.pcmd"):[];
    for(var i=0;i<nodes.length;i++){
      var n=nodes[i], pre=n.querySelector?n.querySelector(".pcmd-pre"):null;
      keep.push({id:n.getAttribute?n.getAttribute("data-call"):null,open:!!n.open,top:pre?pre.scrollTop:0,left:pre?pre.scrollLeft:0});
    }
    // A poll repaint replaces every node, so a focused Copy or Explain button
    // would lose focus mid-keyboard use. Remember which control in which block.
    var act=null;
    try{ act=(typeof document!=="undefined"&&document.activeElement)?document.activeElement:null; }catch(e){}
    if(act&&root&&root.contains&&root.contains(act)&&act.closest){
      var blk=act.closest(".pcmd");
      if(blk&&blk.getAttribute){
        var cid=blk.getAttribute("data-call")||"";
        if(act.classList&&act.classList.contains&&act.classList.contains("pcmd-copy")) focus={id:cid,sel:".pcmd-copy"};
        else if(act.getAttribute&&act.getAttribute("data-explain")!=null) focus={id:cid,sel:"[data-explain]"};
      }
    }
  }catch(e){}
  var out=paint();
  try{
    var again=root&&root.querySelectorAll?root.querySelectorAll("details.pcmd"):[];
    for(var j=0;j<again.length;j++){
      var m=again[j], k=null;
      for(var q=0;q<keep.length;q++){ if(keep[q].id===m.getAttribute("data-call")){ k=keep[q]; break; } }
      if(!k)continue;
      m.open=k.open;
      var pr=m.querySelector?m.querySelector(".pcmd-pre"):null;
      if(pr){ pr.scrollTop=k.top; pr.scrollLeft=k.left; }
    }
    if(focus){
      var fblk=null;
      for(var r=0;r<again.length;r++){ if(again[r].getAttribute&&again[r].getAttribute("data-call")===focus.id){ fblk=again[r]; break; } }
      var f=fblk&&fblk.querySelector?fblk.querySelector(focus.sel):null;
      if(f&&typeof f.focus==="function") f.focus();
    }
  }catch(e){}
  return out;
}

// One cached Explain target for the page; state per call id. A finished summary changes
// the HTML string, so both views repaint and keepCmdView holds their scroll and open state.
var ExplainCmd={target:null,missing:false,error:"",state:{},_target:null,at:0};
function _explainSid(d){
  if(d){ if(d.id)return String(d.id); if(d.meta&&d.meta.sessionId)return String(d.meta.sessionId); }
  try{ if(typeof cur!=="undefined"&&cur)return String(cur); }catch(e){}
  return "";
}
function explainTargetEnsure(force){
  if(ExplainCmd._target)return ExplainCmd._target;   // one fetch in flight; every caller shares it
  if(!force&&(ExplainCmd.target||ExplainCmd.missing))return null;
  // A burst of forced refetches (every repaint of every surface on the same
  // config change) coalesces onto the last result instead of one request each.
  if(force&&ExplainCmd.target&&ExplainCmd.at&&Date.now()-ExplainCmd.at<60000)return null;
  if(typeof fetch!=="function"){ ExplainCmd.error="Explain needs a page with network access."; return null; }
  ExplainCmd._target=fetch("/api/session/explain/target",{credentials:"same-origin"}).then(function(r){
    if(r&&r.status===404){ ExplainCmd.missing=true; return null; }
    return r.json().catch(function(){ return {}; }).then(function(j){
      if(!r||!r.ok||!j||typeof j!=="object"){ if(!ExplainCmd.target)ExplainCmd.error=(j&&j.error)||("Couldn't read the Explain model (HTTP "+(r?r.status:"?")+")."); return null; }
      ExplainCmd.target=j; ExplainCmd.missing=false; ExplainCmd.error=""; ExplainCmd.at=Date.now(); return j;
    });
  }).catch(function(){ if(!ExplainCmd.target)ExplainCmd.error="Couldn't reach Bob to read the Explain model."; return null; })
    .then(function(v){
      ExplainCmd._target=null;
      // An idle permission wait need not repaint either detail view. Replace
      // only its loading line, leaving the script disclosure and scroll alone.
      if(typeof document!=="undefined"&&document.querySelectorAll){
        document.querySelectorAll("[data-explain-pending]").forEach(function(row){
          var parent=row.parentNode;
          if(!parent)return;
          parent.insertAdjacentHTML("beforeend",_explainControls(row.getAttribute("data-explain-pending"),row.getAttribute("data-sid")));
          parent.removeChild(row);
        });
      }
      return v;
    });
  return ExplainCmd._target;
}
function explainTargetRefresh(){
  ExplainCmd.at=0;
  return explainTargetEnsure(true);
}
function explainChooseModel(e){
  if(e&&e.preventDefault)e.preventDefault();
  try{ if(window.UI&&UI.nav&&typeof UI.nav.open==="function") UI.nav.open("config",{section:"Agents",show:"cfg:EXPLAIN_MODEL"}); }catch(err){}
}
function explainStart(sid,callId){
  var t=ExplainCmd.target;
  if(!t||t.ok===false||ExplainCmd.missing)return;
  var st=ExplainCmd.state[callId];
  if(st&&st.phase==="loading")return;
  ExplainCmd.state[callId]={phase:"loading"};
  _explainPost(sid,callId,t.fp,false);
}
function _explainPost(sid,callId,fp,poll){
  if(typeof fetch!=="function"){ ExplainCmd.state[callId]={phase:"error",error:"Explain needs a page with network access."}; return; }
  var body={session:sid,call:callId,fp:fp}; if(poll)body.poll=true;
  fetch("/api/session/explain",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})
    .then(function(r){ return r.json().catch(function(){ return {}; }).then(function(j){ return {r:r,j:j||{}}; }); })
    .then(function(o){
      var j=o.j, code=o.r?o.r.status:0;
      if(code===409){ ExplainCmd.state[callId]={phase:"error",error:j.error||"The Explain model changed. Check the button and try again."}; return; }
      if(code&&(code<200||code>=300)&&code!==202){ ExplainCmd.state[callId]={phase:"error",error:j.error||("Explain failed (HTTP "+code+").")}; return; }
      if(j.state==="error"||j.error){ ExplainCmd.state[callId]={phase:"error",error:j.error||"Explain failed."}; return; }
      if(j.state==="done"||j.text){ ExplainCmd.state[callId]={phase:"done",text:String(j.text||""),model:j.model||"",notice:j.notice||""}; return; }
      ExplainCmd.state[callId]={phase:"loading"};
      setTimeout(function(){ _explainPost(sid,callId,fp,true); },1500);
    })
    .catch(function(){ ExplainCmd.state[callId]={phase:"error",error:"Couldn't reach Bob to explain this script."}; });
}
function _explainControls(callId,sid){
  var id=esc(callId), s=esc(sid||"");
  var st=ExplainCmd.state[callId]||null, t=ExplainCmd.target;
  var h="";
  if(ExplainCmd.missing){
    h+='<div class="pcmd-state muted">not available in this build</div>';
  }else if(ExplainCmd.error){
    h+='<div class="pcmd-state pcmd-err">'+esc(ExplainCmd.error)+'</div>';
  }else if(t&&t.ok===false){
    h+='<button type="button" class="ui-btn ui-button pcmd-explain" data-kind="ghost" data-size="sm" data-explain="'+id+'" data-sid="'+s+'" disabled aria-disabled="true">Explain with '+esc(t.label||"the Explain model")+'</button>';
    h+='<div class="pcmd-state pcmd-err">'+esc(t.error||"The Explain model isn\u2019t usable.")+'</div>';
    h+='<button type="button" class="pcmd-link" onclick="explainChooseModel(event)">Choose the Explain model</button>';
  }else if(!t){
    h+='<div class="pcmd-state muted" data-explain-pending="'+id+'" data-sid="'+s+'">Reading the Explain model\u2026</div>';
  }else if(st&&st.phase==="loading"){
    h+='<div class="pcmd-state">Asking '+esc(t.label||"the model")+'\u2026</div>';
  }else if(st&&st.phase==="error"){
    h+='<div class="pcmd-state pcmd-err">'+esc(st.error||"Explain failed.")+'</div>';
    h+='<button type="button" class="ui-btn ui-button pcmd-explain" data-kind="ghost" data-size="sm" data-explain="'+id+'" data-sid="'+s+'">Try again</button>';
  }else if(st&&st.phase==="done"){
    h+='<div class="pcmd-ai">AI-generated by '+esc(st.model||t.label||"the model")+'. It can be wrong; read the script before you approve.</div>';
    if(st.notice) h+='<div class="pcmd-state">'+esc(st.notice)+'</div>';
    h+='<div class="pcmd-text">'+esc(st.text||"")+'</div>';
  }else{
    h+='<button type="button" class="ui-btn ui-button pcmd-explain" data-kind="ghost" data-size="sm" data-explain="'+id+'" data-sid="'+s+'">Explain with '+esc(t.label||"the model")+'</button>';
    h+='<span class="pcmd-hint">Sends this script to '+esc(t.recipient||"the chosen model")+'.</span>';
  }
  return h;
}
function _explainRow(c,sid){
  var note=c.desc?'<div class="pcmd-note">Agent\u2019s note: '+esc(c.desc)+'</div>':"";
  return '<div class="pcmd-exp">'+note+_explainControls(c.id,sid)+'</div>';
}
function pendingCmdsHtml(d,open,sid){
  d=d||{};
  var calls=d.pending_commands||[];
  if(!calls.length)return "";
  if(!ExplainCmd.target&&!ExplainCmd.missing&&!ExplainCmd.error) explainTargetEnsure();
  // The parent session id is passed in by each surface; the decision's own `id`
  // is the tool-call id (providers/claude.py) and must never stand in for it.
  sid=sid||(d.meta&&d.meta.sessionId)||_explainSid(null);
  var html="";
  for(var i=0;i<calls.length;i++){
    var c=calls[i]; if(!c||!c.id)continue;
    var n=Number(c.lines)||0;
    var label=(n>1?n+"-line script":"script");
    if(c.agent) label+=" \u00b7 in subagent: "+esc(c.agent);
    html+='<details class="pcmd" data-call="'+esc(c.id)+'"'+(open?" open":"")+'>';
    html+='<summary class="pcmd-sum">'+label+'</summary>';
    // The agent's note and the Explain row sit ABOVE the script (plan B3), so
    // the AI summary reads before the lines it describes.
    html+=_explainRow(c,sid);
    html+=cmdBlockHtml(c.cmd);
    if(Number(c.len)>String(c.cmd==null?"":c.cmd).length){
      html+='<div class="pcmd-cap">Showing the first '+_num(String(c.cmd||"").length)+' of '+_num(c.len)+' characters. Read the rest in the session\u2019s terminal before you approve.</div>';
    }
    html+='</details>';
  }
  if(Number(d.pending_more)>0){
    html+='<div class="pcmd-more muted">'+_num(d.pending_more)+' more pending '+(Number(d.pending_more)===1?"call":"calls")+'.</div>';
  }
  return html;
}
(function(){
  if(typeof document==="undefined"||!document.addEventListener)return;
  document.addEventListener("click",function(e){
    var t=e.target&&e.target.closest?e.target.closest("[data-explain]"):null;
    if(!t)return;
    if(e.preventDefault)e.preventDefault();
    if(e.stopPropagation)e.stopPropagation();
    if(t.getAttribute("aria-disabled")==="true"||t.disabled)return;
    explainStart(t.getAttribute("data-sid")||"",t.getAttribute("data-explain"));
  },false);
})();

/* ---- openCall (the fetch-and-render half of Classic's command opener, part 2) ---- */

// A call's tool input is data, never markdown: it takes the same literal path a script does.
// Bash shows its command (the full one, capped); every other tool its input as text.
function _callInputText(d){
  var inp=d&&d.input, tool=String((d&&d.tool)||"");
  if(!inp||typeof inp!=="object")return "";
  if(!Object.keys(inp).length)return "";
  if(tool==="Bash"&&typeof inp.command==="string")return inp.command;
  try{ return JSON.stringify(inp,null,2); }catch(e){ return ""; }
}
// A local caller's call can be longer than the popup carries; say how much was kept.
function _capNotice(shown,total){
  shown=Number(shown)||0; total=Number(total)||0;
  if(!(total>shown))return "";
  return '<div class="pcmd-cap">Showing the first '+_num(shown)+' of '+_num(total)+' characters.</div>';
}

async function openCall(id,opts){
  opts=opts||{};
  var sid=opts.sid||_explainSid(null);
  if(!sid||!id)return false;
  var row=opts.row||null;
  var ok=(typeof opts.ok==="boolean")?opts.ok:((row&&typeof row.ok==="boolean")?row.ok:true);
  var mark=ok?(typeof ico==="function"?ico("check"):"ok"):(typeof ico==="function"?ico("x"):"x");
  $("msgtitle").textContent=opts.title||"Command";
  $("msgwhen").textContent=opts.when||(typeof tago==="function"?tago(opts.t!=null?opts.t:(row&&row.t)):"");
  $("msgbody").className="msgbody cmdmode";
  $("msgbody").innerHTML='<div class=cmdcode><span class="'+(ok?"ok":"bad")+'">'+mark+'</span> '+esc(opts.cmd||(row&&row.cmd)||"")+'</div><div class=empty>loading output\u2026</div>';
  // Call details above the Agent map share its history entry, not their own.
  var ro=opts.route===null?null:(opts.route
    ? {route:opts.route,parent:opts.parent||{name:"session",sid:sid}}
    : {route:{name:"session.cmd",sid:sid,value:String(id)},parent:{name:"session",sid:sid}});
  _popupGotoSet(opts.goto);
  _openModal($("msgmodal"),"md",ro);
  $("msgmodal").style.display="flex";
  var token=POPUP_SEQ;   // this popup's generation; a late answer must not land in another
  var d={};
  try{ d=await sessJSON("/api/output?id="+encodeURIComponent(sid)+"&cmd="+encodeURIComponent(id)+(opts.full?"&full=1":"")); }
  catch(e){ d={}; }
  if(!popupAlive(token))return true;   // closed or replaced while the answer loaded
  if(typeof STALE!=="undefined"&&d===STALE)return true;
  var cmd=(d&&d.cmd)||opts.cmd||(row&&row.cmd)||"";
  var good=(d&&typeof d.ok==="boolean")?d.ok:ok;
  var m2=good?(typeof ico==="function"?ico("check"):"ok"):(typeof ico==="function"?ico("x"):"x");
  var out=(d&&d.out)||"";
  var empty=(d&&d.done===false)?"No output yet":"no output captured";
  var outHtml=(out?'<pre class=cmdout>'+esc(out)+'</pre>':'<div class=empty>'+empty+'</div>');
  var inputText=_callInputText(d);
  if(inputText){
    // A local caller's full call: the tool (or its full command), then the output.
    var label=esc(String((d&&d.tool)||"Call"));
    $("msgbody").innerHTML='<div class=cmdcode><span class="'+(good?"ok":"bad")+'">'+m2+'</span> '+label+'</div>'+
      cmdBlockHtml(inputText)+_capNotice(inputText.length,(d&&d.cmd_len))+
      outHtml+_capNotice(out.length,(d&&d.out_len));
  }else{
    // No input (a remote caller, or an answer without one): exactly today's popup.
    $("msgbody").innerHTML='<div class=cmdcode><span class="'+(good?"ok":"bad")+'">'+m2+'</span> '+esc(cmd)+'</div>'+outHtml;
  }
  return true;
}

/* ---- decisionMd + qAnswer (the question text of the popup, part 2) ---- */

// The single fallback rule: a question's own answer, else (single-question + closed) the decision's text.
function qAnswer(d,q,n){ return q.answer || (n <= 1 && !d.open ? (d.answer || "") : ""); }
function decisionMd(d, plainQuestion){
  d=d||{};
  var q0=(d.questions&&d.questions[0])||{q:"",options:[]};
  var lines=[], nq=(d.questions||[]).length;
  if(nq>1){
    (d.questions||[]).forEach(function(q,i){
      lines.push((i?"\n":"")+"**"+(i+1)+"/"+nq+(q.header?" \u00b7 "+q.header:"")+"** \u2014 "+q.q);
      if(d.open)(q.options||[]).forEach(function(o){ lines.push("- "+o); });
      var a=qAnswer(d,q,nq);
      if(a)lines.push("\u2192 "+a);
    });
    if(!d.open&&d.answer&&!(d.questions||[]).some(function(q){ return q.answer; }))lines.push("\n\u2192 "+d.answer);
  }else{
    if(q0.q)lines.push(plainQuestion?q0.q:"**"+q0.q+"**");
    (q0.options||[]).forEach(function(o){ lines.push("- "+o); });
    var a1=qAnswer(d,q0,1);
    if(!d.open&&a1)lines.push("\n\u2192 "+a1);
  }
  if(d.open)lines.push("\n_View-only \u2014 answer in the session itself; Bob never writes to it._");
  return lines.join("\n");
}

/* ---- Go to message (part 2 C) ---- */

var POPUP_GOTO=null;
function _navHas(target){
  try{ return !!(window.UI&&UI.nav&&typeof UI.nav.has==="function"&&UI.nav.has(target)); }catch(e){ return false; }
}
function _gotoTarget(goto){
  if(!goto)return null;
  var sid=goto.sid||_explainSid(null);
  if(goto.kind==="agent"||goto.agent){
    if(!_navHas("session:item"))return null;
    var focus=goto.focus||goto.agent||"";
    var at=goto.at||(goto.step!=null?{step:goto.step}:null);
    return {target:"session:item",args:{route:{name:"session.agents",sid:sid,value:""},focus:focus,at:at,key:goto.key||""}};
  }
  if(!_navHas("session:message"))return null;
  if(!(goto.key||goto.t))return null;
  return {target:"session:message",args:{sid:sid,goto:goto}};
}
function _popupGotoSet(goto){
  var t=_gotoTarget(goto);
  POPUP_GOTO=t?goto:null;
  try{
    var b=document&&document.getElementById?document.getElementById("msggoto"):null;
    if(b)b.style.display=t?"":"none";
  }catch(e){}
}
function goToMessage(){
  var t=_gotoTarget(POPUP_GOTO);
  try{ closeMsg(); }catch(e){ _closeModal($("msgmodal")); }
  if(!t)return;
  var r;
  try{ r=window.UI.nav.open(t.target,t.args); }catch(err){ r=false; }
  if(r===false){ try{ if(window.UI&&typeof UI.toast==="function")UI.toast("Open the session to go to this message."); }catch(e){} return; }
  try{
    if(t.args&&t.args.goto&&t.args.goto.fallback&&window.UI&&typeof UI.toast==="function"){
      UI.toast("No reply followed this thinking. Showing the prompt from that turn.");
    }
  }catch(e){}
  // A thinking block whose turn had no reply lands on the prompt instead; say
  // so, so the jump does not look like it missed the message.

}

/* ---- promptComplete (lifted verbatim from app.js, S4) ---- */

function attachPromptComplete(input){
  if(!input||input._promptCompleter)return;
  input._promptCompleter=true;
  let menu=null, pop=null, options=[], selected=0, revision=0, token=null;
  function close(){
    revision++;
    if(pop){try{pop.close()}catch(e){} pop=null;}
    if(menu){menu.remove();menu=null}
    options=[];token=null;input.setAttribute('aria-expanded','false');
  }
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
      if(pop){try{pop.close()}catch(e){} pop=null;}
      if(menu)menu.remove();menu=null;
      if(!options.length){close();return}
      token={value,start,end};selected=0;
      menu=document.createElement('div');menu.className='prompt-complete';menu.setAttribute('role','listbox');
      options.forEach((item,i)=>{
        const button=document.createElement('button');button.type='button';button.textContent=item.name;button.setAttribute('role','option');
        button.addEventListener('mousedown',e=>e.preventDefault());button.addEventListener('click',()=>choose(i));menu.appendChild(button);
      });
      if(typeof window!=='undefined'&&window.UI&&typeof window.UI.popover==='function'){
        pop=window.UI.popover(input,menu,{placement:'top'});
      }else{
        if(!input.parentElement){close();return}
        if(input.parentElement.classList)input.parentElement.classList.add('prompt-complete-host');
        input.parentElement.appendChild(menu);
      }
      highlight();input.setAttribute('aria-expanded','true');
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

/* ---- esc: the one escape helper delegates to UI.esc (S4) ---- */

function esc(s){return UI.esc(s)}

/* ---- S5 shared primitives: model chip, note item, toggle, series palette ---- */

(function(){
  function _noteButton(label, iconName, onClick, act, id){
    let button;
    if(typeof window!=="undefined"&&window.UI&&typeof window.UI.button==="function"){
      button=window.UI.button("",{kind:"icon",icon:iconName,title:label,onClick:onClick});
    }else{
      button=document.createElement("button");
      button.type="button";
      button.textContent=label;
      if(onClick)button.addEventListener("click",onClick);
    }
    if(button.setAttribute){
      button.setAttribute("aria-label",label);
      if(act)button.setAttribute("data-act",act);
      if(id!=null)button.setAttribute("data-id",id);
    }
    return button;
  }

  function _noteChip(text, tone, state){
    if(typeof window!=="undefined"&&window.UI&&typeof window.UI.chip==="function"){
      return window.UI.chip(text,{kind:"badge",tone:tone||"meta",state:state});
    }
    const span=document.createElement("span");
    span.className="ui-chip";
    span.textContent=text;
    return span;
  }

  // One note row for both views. Callers pass the note plus the actions they
  // support; the row is built only from the shared primitives and tokens.
  function noteItem(note, opts){
    opts=opts||{};
    const n=note||{};
    const h=(typeof window!=="undefined"&&window.UI&&typeof window.UI.h==="function")?window.UI.h:null;
    const make=(tag,cls,text)=>{
      if(h){ const attrs={}; if(cls)attrs.class=cls; if(text!=null)attrs.text=text; return h(tag,attrs); }
      const el=document.createElement(tag);
      if(cls)el.className=cls;
      if(text!=null)el.textContent=text;
      return el;
    };
    const scope=n.scope||"session", scoped=scope!=="session";
    const root=make("div","noteitem shared-note"+(n.pushed?" queued":""));
    if(root.setAttribute){
      root.setAttribute("data-pushed",n.pushed?"true":"false");
      root.setAttribute("data-scope",scope);
    }
    const body=make("div","ntxt shared-note__body");
    body.innerHTML=md(n.text||"");
    root.appendChild(body);
    const meta=make("div","nft shared-note__meta");
    if(scoped)meta.appendChild(_noteChip("scope: "+(scope==="repo"?"repo":"all"),"scope"));
    else if(n.pushed)meta.appendChild(_noteChip(opts.stateLabel||"queued","state","working"));
    else if(n.unconfirmed)meta.appendChild(_noteChip("sent · not confirmed","meta"));
    if(n.expires_label)meta.appendChild(_noteChip("expires "+n.expires_label,"meta"));
    if(opts.heldLabel)meta.appendChild(_noteChip(opts.heldLabel,"meta"));
    if(!opts.readonly){
      if(typeof opts.onCopy==="function")meta.appendChild(_noteButton("copy","copy",()=>opts.onCopy(n),"note-copy",n.id));
      if(typeof opts.onSend==="function"){
        meta.appendChild(_noteButton(n.pushed?"cancel":"push",n.pushed?"close":"play",()=>opts.onSend(n),
          n.pushed?"note-cancel":"note-push",n.id));
      }
      if(!scoped&&n.pushed&&typeof opts.onMove==="function"){
        const earlier=_noteButton("Move note earlier","arrow-up",()=>opts.onMove(n,-1),"note-move",n.id);
        const later=_noteButton("Move note later","arrow-down",()=>opts.onMove(n,1),"note-move",n.id);
        earlier.setAttribute("data-dir","-1");later.setAttribute("data-dir","1");
        if(opts.first)earlier.disabled=true;
        if(opts.last)later.disabled=true;
        meta.appendChild(earlier);meta.appendChild(later);
      }
      if(!scoped&&n.pushed&&typeof opts.onSendNow==="function"){
        meta.appendChild(_noteButton("Send now","play",()=>opts.onSendNow(n),"note-now",n.id));
      }
      if(typeof opts.onDelete==="function")meta.appendChild(_noteButton("remove","close",()=>opts.onDelete(n),"note-remove",n.id));
      if(typeof opts.onPause==="function"&&typeof window!=="undefined"&&window.UI&&typeof window.UI.toggle==="function"){
        meta.appendChild(window.UI.toggle({checked:!!opts.paused,label:opts.pauseLabel||"Pause queue",
          onChange:v=>opts.onPause(v,n)}));
      }
    }
    root.appendChild(meta);
    return root;
  }

  if(typeof window!=="undefined"){
    window.noteItem=noteItem;
    if(window.UI){
      window.UI.noteItem=noteItem;
    }
  }
})();

// The recovery banner is shared host chrome; give it the ui-banner primitive's
// recovery variant while keeping its id and the app's show/hide logic.
function _upgradeRecoveryBanner(){
  try{
    const banner=document.getElementById("recovery-banner");
    if(!banner)return;
    if(banner.classList&&banner.classList.add)banner.classList.add("ui-banner");
    if(banner.setAttribute)banner.setAttribute("data-kind","recovery");
  }catch(e){}
}
if(typeof document!=="undefined"){
  if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",_upgradeRecoveryBanner);
  else _upgradeRecoveryBanner();
}

/* ---- window exports for the lifted widgets ---- */

Object.assign(window,{termSplit,termSplitSet,termSplitOn,termSplitOpen,termSplitClose,termSplitSnapshot,termSplitRestore});

window.openCostModal=openCostModal;

/* ---- Plan reader (shared widget) ----
   The plan for review is rendered by both views: the classic Plan card and the
   control-room "Plan for review" panel (and the Plans index preview). The parts
   they share live here, once: the status chip, the revision strip, the revision
   fetch, the diff lines and the wide reading dialog. The server owns status,
   status_label, title and revisions; this only renders them. Each caller passes
   the session it is rendering ({sid, plan, owner}), so neither view reads the
   other's state. */
window.PlanReader=(function(){
  // Visual tone for the server's status key; the label text is always status_label.
  var TONE={awaiting:"awaiting",replied:"done",building:"working"};
  var wideState={open:false,sid:"",rev:0,tab:"body",data:null,owner:"",raw:false,seq:0};
  var revCache=new Map();   // sid -> {updatedAt, revs: Map(n -> Promise)}

  function tone(status){ return TONE[status]||"idle"; }
  function statusChip(plan){
    plan=plan||{};
    var st=typeof plan.status==="string"&&plan.status?plan.status:"unknown";
    var label=plan.status_label==null||plan.status_label===""?"—":String(plan.status_label);
    var el=UI.chip(label,{tone:"state",state:tone(st),class:"planchip"});
    el.setAttribute("data-status",st);
    return el;
  }
  function revWho(r){
    if(r&&r.by==="agent") return "agent"+(r.agent?" ("+r.agent+")":"");
    if(r&&r.by==="outside") return "outside the session";
    return "session";
  }
  function revText(r){
    return "v"+(r&&r.n!=null?r.n:"?")+(r&&r.tool?" "+r.tool:"")+" · "+revWho(r||{});
  }
  // A revision of another plan file is labelled with that file's name (decision 3).
  function revLabel(r,plan){
    var t=revText(r);
    var p=r&&r.path, q=plan&&plan.path;
    if(p&&q&&p!==q){
      var base=String(p).split("/").pop();
      if(base) t+=" · "+base;
    }
    return t;
  }
  // The one flag line every plan surface shows: the file is gone (transcript text
  // shown instead), or it was edited outside the session (the file wins).
  function flagText(plan,atText){
    plan=plan||{};
    if(plan.file_missing) return "file no longer on disk — showing the last text the session wrote";
    return "edited outside the session"+(atText?" ("+atText+")":"")+" — the file on disk wins";
  }
  function revList(plan){
    return Array.isArray(plan&&plan.revisions)?plan.revisions.filter(function(r){ return r&&typeof r==="object"; }):[];
  }
  // One chip per revision; the newest is pressed. The strip is rebuilt only when
  // its signature moves, so the 2s poll leaves it (and its focus) alone.
  function renderRevisions(plan,sid,now,opts){
    opts=opts||{};
    var host=opts.el; if(!host)return;
    var revs=revList(plan);
    if(!revs.length){ host.textContent=""; host.hidden=true; host._planRevSig=""; return; }
    host.hidden=false;
    var sig=sid+"|"+plan.updated_at+"|"+JSON.stringify(revs.map(function(r){
      return [r.n,r.t,r.tool,r.by,r.agent,r.added,r.removed,r.has_body,r.path];
    }));
    if(host._planRevSig===sig)return;
    host._planRevSig=sig;
    host.textContent="";
    var lab=document.createElement("span");
    lab.className="revlbl"; lab.textContent="Revisions"; host.appendChild(lab);
    var chips=[];
    revs.forEach(function(r,i){
      var stats=(r.added||r.removed)?" +"+(r.added||0)+"/-"+(r.removed||0):"";
      var ts=r.t?Date.parse(r.t):NaN;
      var when=isFinite(ts)?ago(Math.max(0,(now||Date.now()/1000)-ts/1000)):"";
      var chip=UI.chip(revLabel(r,plan),{
        kind:"filter",
        class:"planrev"+(r.by==="outside"?" planrev--outside":""),
        pressed:i===revs.length-1,
        onClick:function(e){
          if(e&&e.stopPropagation)e.stopPropagation();
          chips.forEach(function(c){ c.setAttribute("aria-pressed",c===chip?"true":"false"); });
          if(typeof opts.onPick==="function") opts.onPick(r.n);
        }
      });
      chip.setAttribute("data-rev",String(r.n));
      // Hover help is UI.tooltip, never a native tooltip attribute.
      UI.tooltip(chip,[revLabel(r,plan)+stats,when].filter(Boolean).join(" · "));
      chips.push(chip);
      host.appendChild(chip);
    });
  }
  // A revision fetch is shared by the classic inline diff and the wide dialog. The
  // cache is keyed by session + the plan's updated_at, so a 2s poll never refetches.
  // `raw` skips sessJSON's stale-selection check, for a caller rendering a session
  // other than the classic selection.
  function fetchRevision(sid,n,updatedAt,raw){
    var entry=revCache.get(sid);
    if(!entry||entry.updatedAt!==updatedAt){ entry={updatedAt:updatedAt,revs:new Map()}; revCache.set(sid,entry); }
    var key=String(n);
    if(entry.revs.has(key)) return entry.revs.get(key);
    var url="/api/plan?id="+encodeURIComponent(sid)+"&rev="+encodeURIComponent(n);
    var base=raw
      ? fetch(url).then(function(r){
          return r.json().catch(function(){ return {}; }).then(function(j){
            if(!r.ok&&j&&j.error==null) j.error="http "+r.status;
            return j||{error:"empty response"};
          });
        })
      : sessJSON(url).then(function(j){
          if(j===STALE){ entry.revs.delete(key); return {stale:true}; }
          return j||{error:"empty response"};
        });
    var p=base.catch(function(err){ return {error:String((err&&err.message)||err)}; });
    entry.revs.set(key,p);
    return p;
  }
  function diffHtml(diff){
    if(diff==null||diff==="") return '<div class="muted plan-diff-empty">No diff available for this revision.</div>';
    var lines=String(diff).replace(/\r/g,"").split("\n");
    return '<div class="plan-diff-lines">'+lines.map(function(line){
      var cls="dl dctx";
      if(line.startsWith("+++")||line.startsWith("---")||line.startsWith("@@")||line.startsWith("diff ")||line.startsWith("index ")) cls="dl dh";
      else if(line.charAt(0)==="+") cls="dl dadd";
      else if(line.charAt(0)==="-") cls="dl ddel";
      return '<span class="'+cls+'">'+(esc(line)||"&nbsp;")+'</span>';
    }).join("")+"</div>";
  }

  // Wide reading dialog: Body | Diff for one revision, through UI.modals (its one
  // Escape router, focus trap and scrim). Own overlay so #msgmodal keeps its width.
  function ensureWide(){
    var root=document.getElementById("planwide-modal");
    if(root)return root;
    root=document.createElement("div");
    root.id="planwide-modal";
    root.className="overlay";
    root.setAttribute("data-region","host");
    var box=document.createElement("div");
    box.className="modal plan-wide";
    box.setAttribute("aria-labelledby","planwidetitle");
    var head=document.createElement("div"); head.className="mh";
    var titleEl=document.createElement("span"); titleEl.className="fn"; titleEl.id="planwidetitle";
    var metaEl=document.createElement("span"); metaEl.className="pp"; metaEl.id="planwidemeta";
    var tabs=document.createElement("span"); tabs.className="mnav"; tabs.id="planwidetabs";
    var close=UI.button("",{kind:"icon",size:"sm",icon:"close",class:"planwide-close",
      onClick:function(e){ if(e&&e.stopPropagation)e.stopPropagation(); closeWide(); }});
    close.setAttribute("aria-label","Close");
    head.appendChild(titleEl); head.appendChild(metaEl); head.appendChild(tabs); head.appendChild(close);
    var body=document.createElement("div"); body.className="msgbody mdmode"; body.id="planwidebody";
    box.appendChild(head); box.appendChild(body);
    root.appendChild(box);
    document.body.appendChild(root);
    return root;
  }
  function wideTabs(){
    var host=document.getElementById("planwidetabs"); if(!host)return;
    host.textContent="";
    host.appendChild(UI.seg([{value:"body",label:"Body"},{value:"diff",label:"Diff"}],{
      role:"tabs",size:"sm",value:wideState.tab,
      onChange:function(v){ showWide(v); }
    }));
  }
  function paintWideError(body){
    if(!wideState.errorCode||!body||!window.UI||!UI.route||!UI.route.errorState)return;
    body.insertBefore(UI.route.errorState(wideState.errorCode,
      {label:"this plan",route:{name:"session.plan",sid:wideState.sid,value:wideState.planRef||""}}),
      body.firstChild);
  }
  function showWide(tab){
    if(!wideState.open)return;
    wideState.tab=tab==="diff"?"diff":"body";
    var body=document.getElementById("planwidebody"); if(!body)return;
    body.scrollTop=0;
    var d=wideState.data;
    if(!d){ body.className="msgbody mdmode"; body.innerHTML='<div class=empty>loading…</div>'; paintWideError(body); return; }
    if(d.error){ body.className="msgbody mdmode"; body.innerHTML='<div class=empty>'+esc(d.error)+'</div>'; paintWideError(body); return; }
    if(wideState.tab==="diff"){
      body.className="msgbody mdmode plan-wide-diffbody";
      body.innerHTML=diffHtml(d.diff);
      paintWideError(body);
      return;
    }
    body.className="msgbody mdmode";
    if(d.body==null){ body.innerHTML='<div class=empty>Body unavailable for this revision.</div>'; paintWideError(body); return; }
    try{
      body.innerHTML=mdBlock(String(d.body))||'<div class=empty>(empty)</div>';
      upgradeMermaidIn(body);
    }catch(e){ body.textContent=String(d.body); }
    paintWideError(body);
  }
  // rev null/0 opens the CURRENT FILE (the body the card shows, file wins); a
  // revision chip asks for that revision. src = {sid, plan, owner, raw}.
  function openWide(rev,src){
    src=src||{};
    var plan=src.plan, sid=src.sid||"";
    if(!plan||!sid)return;
    var revs=revList(plan);
    var n=rev==null?0:parseInt(rev,10);
    if(!isFinite(n)||n<0) n=0;
    var root=ensureWide();
    if(wideState.open) _closeModal(root);
    var seq=wideState.seq+1;
    wideState={open:true,sid:sid,rev:n,tab:"body",data:null,owner:src.owner||"",raw:!!src.raw,seq:seq,
      errorCode:src.errorCode||"",planRef:(plan&&plan.ref)||""};
    var titleEl=document.getElementById("planwidetitle"), metaEl=document.getElementById("planwidemeta");
    if(titleEl)titleEl.textContent=plan.title!=null?String(plan.title):"";
    if(metaEl)metaEl.textContent=n?"v"+n+" of "+revs.length:"current file";
    wideTabs();
    // Open first, then show: adopt records the display to restore on close, so an
    // Escape close through the router must find the hidden value, not "flex".
    var route=src.route?Object.assign({},src.route):((plan&&plan.ref)?{name:"session.plan",sid:sid,value:plan.ref}:{name:"session.plan",sid:sid,value:""});
    if(n) route.rev=String(n);
    var layer=_openModal(root,"lg",{route:route,parent:src.parent||{name:"session",sid:sid},routePush:src.routePush});
    root.style.display="flex";
    if(layer) layer.onClose=function(){ if(wideState.seq===seq) wideState.open=false; };
    if(!n){
      wideState.data={body:plan.body==null?null:String(plan.body),diff:null};
      showWide("body");
      return;
    }
    showWide("body");
    fetchRevision(sid,n,plan.updated_at,wideState.raw).then(function(r){
      if(!wideState.open||wideState.seq!==seq)return;
      if(r&&r.stale)return;
      wideState.data=r||{error:"Could not load this revision."};
      showWide(wideState.tab);
    });
  }
  function closeWide(){
    var root=document.getElementById("planwide-modal");
    wideState.open=false;
    if(root)_closeModal(root);
  }
  // A caller closes the dialog only when it opened the one showing (and, with
  // keepSid, only when that dialog reads another session), so switching sessions
  // in one view never dismisses a dialog the other view opened.
  function closeWideFor(owner,keepSid){
    if(!wideState.open||wideState.owner!==owner)return;
    if(keepSid!==undefined&&wideState.sid===keepSid)return;
    closeWide();
  }

  // The "Artifacts (N)" section both views render under a plan (the classic
  // Plan card, the control-room Plan panel and both Plans-index previews).
  // The server owns the list ({slug,title,url,at}); this only draws it. The
  // newest five show by default with a "Show all N" disclosure; `opts.all`
  // shows every item. Each item links out and carries a Copy-link button.
  var ART_SHOW=5;
  function artifactList(list,opts){
    opts=opts||{};
    list=Array.isArray(list)?list.filter(function(a){
      return a&&typeof a.url==="string"&&a.url&&a.title!=null;
    }):[];
    if(!list.length)return null;
    var now=opts.now||(Date.now()/1000);
    var host=UI.h("div",{class:"plan-arts"+(opts.class?" "+opts.class:""),
      role:"group","aria-label":opts.label||"Plan artifacts"});
    host.appendChild(UI.h("div",{class:"plan-arts-head"},
      [UI.h("span",{class:"plan-arts-lbl"},["Artifacts ("+list.length+")"])]));
    var ul=UI.h("ul",{class:"plan-arts-list"});
    host.appendChild(ul);
    function itemFor(a){
      var li=UI.h("li",{class:"plan-art"});
      var title = a.title;
      if (title === null || title === undefined || String(title).trim() === "") title = a.slug || a.url;
      var link=UI.h("a",{class:"plan-art-title",href:a.url,target:"_blank",rel:"noopener"},
        [String(title)]);
      li.appendChild(link);
      var ts=a.at?Date.parse(a.at):NaN;
      if(isFinite(ts)){
        li.appendChild(UI.h("span",{class:"plan-art-time"},
          [ago(Math.max(0,(now||0)-ts/1000))]));
      }
      var copy=UI.button("",{kind:"icon",size:"sm",icon:"copy",class:"plan-art-copy",
        onClick:function(e){
          if(e&&e.stopPropagation)e.stopPropagation();
          try{ if(typeof copyText==="function") copyText(a.url); }catch(err){}
        }});
      copy.setAttribute("aria-label","Copy link");
      UI.tooltip(copy,"Copy link");
      li.appendChild(copy);
      return li;
    }
    var shown=opts.all?list.length:Math.min(ART_SHOW,list.length);
    for(var i=0;i<shown;i++) ul.appendChild(itemFor(list[i]));
    if(shown<list.length){
      var more=UI.button("Show all "+list.length,{kind:"ghost",size:"sm",class:"plan-arts-more",
        onClick:function(){
          for(var j=shown;j<list.length;j++) ul.appendChild(itemFor(list[j]));
          if(more.parentNode) more.parentNode.removeChild(more);
        }});
      host.appendChild(more);
    }
    return host;
  }
  return {
    tone:tone, statusChip:statusChip, revText:revText, revisions:revList,
    renderRevisions:renderRevisions, fetchRevision:fetchRevision, diffHtml:diffHtml,
    revLabel:revLabel, flagText:flagText,
    artifactList:artifactList,
    openWide:openWide, closeWide:closeWide, closeWideFor:closeWideFor,
    isWideOpen:function(){ return wideState.open; }
  };
})();
