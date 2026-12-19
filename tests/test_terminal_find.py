"""Exercise the actual shared terminal find component under a small Node DOM."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'aitracker/web/ext_vt.js'

DOM = r'''
class Element {
  constructor(tag){this.tag=tag;this.children=[];this.events={};this.style={};this.attributes={};this.hidden=false;this.value="";this.textContent="";this.className="";}
  setAttribute(k,v){this.attributes[k]=v;}
  appendChild(c){this.children.push(c);c.parentNode=this;return c;}
  insertBefore(c,r){let i=this.children.indexOf(r);this.children.splice(i,0,c);c.parentNode=this;return c;}
  addEventListener(k,f){(this.events[k] ||= []).push(f);}
  fire(k, data={}){let ev=Object.assign({key:"",target:this,prevented:false,stopped:false,preventDefault(){this.prevented=true},stopPropagation(){this.stopped=true}},data); for(let f of this.events[k]||[])f(ev);return ev;}
  focus(){document.activeElement=this;}
  select(){}
}
const document={createElement:t=>new Element(t),activeElement:null};
function _iconThenText(e,n,t){e.textContent=t;} function _iconOnly(e,n){}
function esc(x){return x.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");}
function setup(owner,xterm){let host=new Element('div'), toolbar=new Element('div'), pane=new Element('div');host.appendChild(toolbar);host.appendChild(pane);return {host,toolbar,pane,ui:_createFindBar(toolbar,pane,owner,xterm)};}
'''

@unittest.skipUnless(shutil.which('node'), 'node unavailable')
class TerminalFindTests(unittest.TestCase):
    def node(self, body):
        src = SRC.read_text()
        start = src.find('  // ===== shared terminal find bar =====')
        end = src.find('  // ===== end shared terminal find bar =====')
        self.assertGreaterEqual(start, 0, 'find component missing')
        self.assertGreater(end, start)
        js = DOM + src[start:end] + '\n' + body
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'test.js'; path.write_text(js)
            p = subprocess.run(['node', str(path)], capture_output=True, text=True, timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout.strip().splitlines()[-1])

    def test_xterm_keyboard_navigation_wrap_and_close(self):
        result = self.node(r'''
let lines=['alpha','alpha again','Alpha']; let scroll=[], selections=[];
let term={buffer:{active:{length:3,getLine:i=>({translateToString:()=>lines[i]})}},select:(...a)=>selections.push(a),scrollToLine:i=>scroll.push(i),clearSelection:()=>selections.push('clear')};
let owner={term,focus(){document.activeElement='terminal';}}; let {ui,pane,toolbar}=setup(owner,true);
let key=pane.fire('keydown',{metaKey:true,key:'f'});ui.input.value='alpha';ui.input.fire('input');
ui.bar.fire('keydown',{target:ui.input,key:'Enter'});ui.bar.fire('keydown',{target:ui.input,key:'Enter'});
let mid=ui.count.textContent; ui.bar.fire('keydown',{target:ui.input,key:'Enter',shiftKey:true});
let prev=ui.count.textContent;ui.bar.fire('keydown',{target:ui.input,key:'Escape'});
console.log(JSON.stringify({mid,prev,scroll,selections,hidden:ui.bar.hidden,focus:document.activeElement,intercepted:key.prevented,buttons:toolbar.children.length}));
''')
        self.assertEqual(result['mid'], '2 of 3')
        self.assertEqual(result['prev'], '1 of 3')
        self.assertEqual(result['scroll'], [0, 1, 0])
        self.assertEqual(result['selections'], [[0, 0, 5], [0, 1, 5], [0, 0, 5], 'clear'])
        self.assertTrue(result['hidden'] and result['intercepted'])
        self.assertEqual(result['focus'], 'terminal')
        self.assertEqual(result['buttons'], 1)

    def test_xterm_query_change_clears_old_selection(self):
        result = self.node(r'''
let selected=[];let term={buffer:{active:{length:1,getLine:()=>({translateToString:()=> 'alpha'})}},select:()=>selected.push('select'),scrollToLine(){},clearSelection:()=>selected.push('clear')};
let {ui}=setup({term,focus(){}},true);ui.open();ui.input.value='alpha';ui.input.fire('input');ui.next.fire('click');ui.input.value='not found';ui.input.fire('input');
console.log(JSON.stringify({selected,count:ui.count.textContent}));
''')
        self.assertEqual(result, {'selected':['select','clear'], 'count':'0 of 0'})

    def test_grid_history_live_navigation_and_escaping(self):
        result = self.node(r'''
let timer; function setTimeout(fn){timer=fn; return 1;} function clearTimeout(){timer=null;}
let calls=[];function fetchScrollback(tty,offset,rows){calls.push([tty,offset,rows]);return Promise.resolve({total:2,rows:[[0,'<Hit> and hit',[]],[1,'one hit',[]]]});}
let owner={ttyId:'t',grid:[{text:'live hit'}],rowEls:[{}],_paintRow(){},_scrollHistory(v){calls.push(['scroll',v])},_scrollToBottom(){calls.push(['bottom'])},input:{focus(){}}};
let {ui}=setup(owner,false);ui.open();ui.input.value='hit';ui.input.fire('input');timer();
Promise.resolve().then(()=>{ui.next.fire('click');ui.next.fire('click');ui.next.fire('click');let count=ui.count.textContent;
let html=_vtFindHighlight('<Hit> and hit',0,13,'hit');console.log(JSON.stringify({count,calls,html}));});
''')
        self.assertEqual(result['count'], '3 of 4')
        self.assertEqual(result['calls'][-3:], [['scroll', 2], ['scroll', 2], ['scroll', 1]])
        self.assertEqual(result['html'], '&lt;<span class="vtfindhit">Hit</span>&gt; and <span class="vtfindhit">hit</span>')

    def test_ctrl_f_passes_through_and_toolbar_and_labels(self):
        result = self.node(r'''
let owner={grid:[],rowEls:[],input:{focus(){}},_paintRow(){},_scrollToBottom(){}};
function fetchScrollback(){return Promise.resolve({rows:[]});}
let {ui,pane,toolbar}=setup(owner,false);let ev=pane.fire('keydown',{ctrlKey:true,key:'f'});
let before=ui.bar.hidden;toolbar.children[0].fire('click');
console.log(JSON.stringify({before,after:ui.bar.hidden,prevented:ev.prevented,labels:[toolbar.children[0],ui.input,ui.previous,ui.next,ui.bar.children[4]].map(e=>e.attributes['aria-label'])}));
''')
        self.assertTrue(result['before']); self.assertFalse(result['after']); self.assertFalse(result['prevented'])
        self.assertEqual(result['labels'], ['Find in terminal', 'Find terminal text', 'Previous match', 'Next match', 'Close terminal find'])

    def test_grid_async_stale_responses_and_queued_steps(self):
        result = self.node(r'''
let timer; function setTimeout(fn){timer=fn; return 1;} function clearTimeout(){timer=null;}
let pending=[]; function fetchScrollback(){return new Promise(resolve=>pending.push(resolve));}
let seen=[];let owner={ttyId:'t',grid:[],rowEls:[],_paintRow(){},_scrollHistory:x=>seen.push(x),_scrollToBottom(){},input:{focus(){}}};
let {ui}=setup(owner,false);ui.open();ui.input.value='old';ui.input.fire('input');timer();ui.input.value='new';ui.input.fire('input');timer();
ui.next.fire('click');ui.next.fire('click');pending[1]({total:2,rows:[[0,'new',[]],[1,'new',[]]]});pending[0]({total:1,rows:[[0,'old',[]]]});
Promise.resolve().then(()=>console.log(JSON.stringify({count:ui.count.textContent,seen,query:owner._find.query})));
''')
        self.assertEqual(result, {'count': '2 of 2', 'seen': [2, 1], 'query': 'new'})

    def test_grid_painter_highlights_across_sgr_runs_and_clears(self):
        src = SRC.read_text()
        self.assertIn("Terminal.prototype._paintRow = function", src)
        start = src.index("Terminal.prototype._paintRow = function")
        end = src.index("Terminal.prototype._layoutCursor", start)
        painter = src[start:end]
        result = self.node("""
function Terminal() {} function _padSpaces(n){return n > 0 ? ' '.repeat(n) : ''};
function sgrRunClass(s){return {cls:s,style:''}};
""" + painter + """
let t=new Terminal();t.viewingHistory=false;t.grid=[{text:'<Hello>',runs:[[0,3,'a'],[3,7,'b']]}];
t.rowEls=[{}];t.cols=7;t._find={query:'hello', matches:[{row:0,start:1,history:false}], index:0};t._paintRow(0);let marked=t.rowEls[0].innerHTML;
t._find.query='';t._paintRow(0);console.log(JSON.stringify({marked,cleared:t.rowEls[0].innerHTML}));
""")
        self.assertEqual(result['marked'], '<span class="a">&lt;<span class="vtfindhit vtfindhit--current">He</span></span><span class="b"><span class="vtfindhit vtfindhit--current">llo</span>&gt;</span>')
        self.assertNotIn('vtfindhit', result['cleared'])

    def test_current_history_row_uses_scrollback_offset(self):
        src = SRC.read_text()
        start = src.index('Terminal.prototype._paintRow = function')
        end = src.index('Terminal.prototype._layoutCursor', start)
        result = self.node('function Terminal(){} function _padSpaces(n){return " ".repeat(Math.max(0,n));} function sgrRunClass(){return {cls:"",style:""}};' + src[start:end] + r'''
let t=new Terminal(); t.viewingHistory=true; t.rows=3; t.cols=3; t.scrollTotal=5; t.scrollOffset=2;
t.historyGrid=[{text:'hit'},{text:'hit'},{text:'hit'}]; t.rowEls=[{},{},{}];
t._find={query:'hit',matches:[{history:true,offset:2,start:0}],index:0};
for(let i=0;i<3;i++)t._paintRow(i);
console.log(JSON.stringify(t.rowEls.map(x=>x.innerHTML)));
''')
        self.assertNotIn('vtfindhit--current', result[0])
        self.assertNotIn('vtfindhit--current', result[1])
        self.assertIn('vtfindhit--current', result[2])

    def test_grid_painter_finds_unstyled_text_around_styled_runs(self):
        src = SRC.read_text()
        start = src.index("Terminal.prototype._paintRow = function")
        end = src.index("Terminal.prototype._layoutCursor", start)
        painter = src[start:end]
        result = self.node("""
function Terminal() {} function _padSpaces(n){return n > 0 ? ' '.repeat(n) : ''};
function sgrRunClass(s){return {cls:s,style:''}};
""" + painter + """
let t=new Terminal();t.viewingHistory=false;t.grid=[{text:'hit RED hit',runs:[[4,7,'red']]}];
t.rowEls=[{}];t.cols=11;t._find={query:'hit'};t._paintRow(0);let found=t.rowEls[0].innerHTML;
t._find.query='';t._paintRow(0);console.log(JSON.stringify({found,cleared:t.rowEls[0].innerHTML}));
""")
        self.assertEqual(result['found'], '<span class="vtfindhit">hit</span> <span class="red">RED</span> <span class="vtfindhit">hit</span>')
        self.assertEqual(result['cleared'], '    <span class="red">RED</span>    ')

    def test_grid_debounces_input_and_marks_current(self):
        result = self.node(r'''
let timers=new Map(), nextTimer=0, calls=0;
function setTimeout(fn){let id=++nextTimer; timers.set(id,fn); return id;}
function clearTimeout(id){timers.delete(id);}
function fetchScrollback(){calls++;return Promise.resolve({rows:[],total:0});}
let owner={ttyId:'t',grid:[{text:'hit hit'}],rowEls:[{}],_paintRow(){},_scrollToBottom(){},input:{focus(){}}};
let {ui}=setup(owner,false);ui.open();ui.input.value='h';ui.input.fire('input');ui.input.value='hit';ui.input.fire('input');
let before=calls; for (const fn of timers.values()) fn();
Promise.resolve().then(()=>{ui.next.fire('click');
  let html=_vtFindHighlight('hit hit',0,7,'hit',0);
  console.log(JSON.stringify({before,calls,html}));});
''')
        self.assertEqual(result['before'], 0)
        self.assertEqual(result['calls'], 1)
        self.assertIn('vtfindhit--current', result['html'])

    def test_served_page_wires_find_into_both_renderers(self):
        from aitracker.page import build_page
        page = build_page()
        self.assertIn('_createFindBar(toolbarEl, pane, this, false)', page)
        self.assertIn('_createFindBar(toolbarEl, pane, this, true)', page)
        self.assertIn('vtfindhit--current', page)
        self.assertIn('.vtfindbar[hidden]', page)

    def test_xterm_unicode_cell_coordinates(self):
        result = self.node(r'''
let cells=[['😀',2],['',0],[' ',1],['é',1]];let line={length:4,getCell:i=>({getWidth:()=>cells[i][1],getChars:()=>cells[i][0]}),translateToString:()=> '😀 é'};
console.log(JSON.stringify([_vtFindColumn(line,0),_vtFindColumn(line,2),_vtFindColumn(line,3),_vtFindColumn(line,4)]));
''')
        self.assertEqual(result, [0, 2, 3, 4])

if __name__ == '__main__': unittest.main()
