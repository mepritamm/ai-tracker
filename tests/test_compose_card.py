"""Compose injection guard and shared component checks."""
import os, unittest
from unittest import mock
from aitracker import term_vt
from tests import test_term_notes as note_tests


class TestComposeGuard(unittest.TestCase):
    write_pidfile=note_tests.TestNoteWorker.write_pidfile
    frame=note_tests.TestNoteWorker.frame
    received=note_tests.TestNoteWorker.received
    def setUp(self):
        note_tests.TestNoteWorker.setUp(self)
        self.ptys=mock.patch.dict(term_vt.PTYS, {'test-compose':self.pt}, clear=True);self.ptys.start()
    def tearDown(self):
        self.ptys.stop();note_tests.TestNoteWorker.tearDown(self)
    def inject(self, during_wait=None):
        handler=mock.Mock()
        def quiet(_):
            if during_wait:during_wait()
            return True
        with mock.patch.object(term_vt.term_gate,'guard',return_value=True), \
             mock.patch.object(term_vt,'_reap'),mock.patch.object(term_vt,'_wait_for_quiescence',side_effect=quiet):
            term_vt.inject(handler,None,{'session':'s','tty':'test-compose','text':'new text','submit':False,'guard_draft':True})
        return handler._json.call_args.args[0]
    def test_existing_draft_is_not_overwritten_or_submitted(self):
        self.frame('half typed')
        result=self.inject()
        self.assertFalse(result['ok']);self.assertEqual(result['draft'],'half typed')
        self.assertEqual(self.received(),b'')
    def test_draft_appearing_during_wait_is_not_typed_over(self):
        self.frame('')
        result=self.inject(during_wait=lambda:self.frame('new draft'))
        self.assertFalse(result['ok']);self.assertEqual(result['draft'],'new draft')
        self.assertEqual(self.received(),b'')
    def test_unknown_input_box_fails_closed(self):
        with self.pt.lock:self.pt.screen.feed(b'\x1b[2J\x1b[Hdialog')
        result=self.inject()
        self.assertFalse(result['ok']);self.assertEqual(self.received(),b'')


class TestComposeUI(unittest.TestCase):
    @unittest.skipUnless(__import__("shutil").which("node"), "node required")
    def test_compose_actions_and_retarget(self):
        import subprocess
        web=os.path.join(os.path.dirname(os.path.dirname(__file__)),"aitracker","web")
        script=r'''const fs=require('fs'),vm=require('vm');const root=process.argv[1];
(async()=>{
 const path=root+'/ext_compose.js';if(!fs.existsSync(path))throw Error('ComposeCard missing');
 const calls=[];
 function el(tag){return {tag,children:[],handlers:{},style:{},classList:{add(){}},value:'',textContent:'',hidden:false,disabled:false,
  appendChild(x){this.children.push(x);x.parentElement=this;return x;},remove(){if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(x=>x!==this);},
  addEventListener(n,fn){this.handlers[n]=fn;},setAttribute(){},focus(){},setSelectionRange(){},dispatchEvent(){}};}
 let owner='s',attached=true;const host=el('div');const ctx={window:{attachPromptComplete:()=>{},ExtVT:{ttySession:()=>owner}},document:{createElement:el},
  fetch:async(url,opt)=>{calls.push([url,opt&&opt.body?JSON.parse(opt.body):null]);return {ok:true,json:async()=>url.startsWith('/api/session')?{id:'s',term_attached:attached,term_tty:attached?'t':null,notes:[],note_queue:{}}:{ok:true,submitted:true,notes:[]}};}};
 vm.runInNewContext(fs.readFileSync(path,'utf8'),ctx);
 const card=ctx.window.ComposeCard.open(host,{sid:'s',tid:'t'});await card.ready;
 card.input.value='line one\nline two';await card.send.handlers.click();
 const sent=calls.find(x=>x[0]==='/api/term/inject');
 if(!sent||sent[1].text!=='line one\nline two'||!sent[1].guard_draft||!sent[1].submit)throw Error('compose send request incorrect');
 card.input.value='queue me';await card.queue.handlers.click();
 const queued=calls.find(x=>x[0]==='/api/notes');
 if(!queued||queued[1].text!=='queue me'||queued[1].pushed!==true)throw Error('compose queue request incorrect');
 owner='other';card.input.value='do not send';const before=calls.length;await card.queue.handlers.click();
 if(calls.length!==before||card.input.value!=='do not send')throw Error('retargeted terminal accepted a stale compose action');
 card.close();owner='s';attached=false;calls.length=0;
 const warming=ctx.window.ComposeCard.open(host,{sid:'s',tid:'t'});await warming.ready;
 if(warming.send.textContent!=='Send when ready')throw Error('warming terminal label incorrect');
 warming.input.value='warm queue';await warming.send.handlers.click();
 if(!calls.some(x=>x[0]==='/api/notes'&&x[1].text==='warm queue'&&x[1].pushed===true)||calls.some(x=>x[0]==='/api/term/inject'))throw Error('warming send did not queue safely');
 const replacement=ctx.window.ComposeCard.open(host,{sid:'s',tid:'t'});await replacement.ready;warming.input.value='stale card';const count=calls.length;await warming.queue.handlers.click();
 if(calls.length!==count)throw Error('replaced compose card still accepted actions');
 replacement.close();console.log('compose sends multiline text and queues notes');
})().catch(e=>{console.error(e);process.exit(1)});
'''
        result=subprocess.run(["node","-e",script,web],text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)

    @unittest.skipUnless(__import__("shutil").which("node"), "node required")
    def test_existing_draft_offers_explicit_choices(self):
        import subprocess
        web=os.path.join(os.path.dirname(os.path.dirname(__file__)),"aitracker","web")
        script=r'''const fs=require('fs'),vm=require('vm');const root=process.argv[1];
(async()=>{
 function el(tag){return {tag,children:[],handlers:{},style:{},classList:{add(){}},value:'',textContent:'',hidden:false,disabled:false,appendChild(x){this.children.push(x);x.parentElement=this;return x;},remove(){},addEventListener(n,fn){this.handlers[n]=fn;},setAttribute(){},focus(){},setSelectionRange(){},dispatchEvent(){}};}
 const calls=[];let first=true;
 const ctx={window:{attachPromptComplete:()=>{},ExtVT:{ttySession:()=> 's'}},document:{createElement:el},fetch:async(url,opt)=>{
  calls.push([url,opt&&opt.body?JSON.parse(opt.body):null]);return {ok:true,json:async()=>url.startsWith('/api/session')?{id:'s',term_attached:true,term_tty:'t',notes:[],note_queue:{}}:url==='/api/term/inject'&&first?(first=false,{ok:false,draft:'existing'}):{ok:true,submitted:true,notes:[]}};}};
 vm.runInNewContext(fs.readFileSync(root+'/ext_compose.js','utf8'),ctx);
 const card=ctx.window.ComposeCard.open(el('div'),{sid:'s',tid:'t'});await card.ready;card.input.value='new';await card.send.handlers.click();
 function find(e,text){if(e.textContent===text)return e;for(const c of e.children||[]){let x=find(c,text);if(x)return x;}return null;}
 const choices=find(card.element,'Send anyway (appends)'),queue=find(card.element,'Queue instead');
 if(!choices||!queue||choices.parentElement.hidden||card.input.value!=='new')throw Error('draft choices or input were lost');
 await choices.handlers.click();
 const writes=calls.filter(x=>x[0]==='/api/term/inject');
 if(writes.length!==2||writes[0][1].guard_draft!==true||writes[1][1].guard_draft!==false||writes[1][1].clear_first!==false)throw Error('explicit append request incorrect');
 card.close();console.log('compose offers explicit append or queue after a draft');
})().catch(e=>{console.error(e);process.exit(1)});
'''
        result=subprocess.run(["node","-e",script,web],text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)

    @unittest.skipUnless(__import__("shutil").which("node"), "node required")
    def test_compose_queue_controls(self):
        import subprocess
        web=os.path.join(os.path.dirname(os.path.dirname(__file__)),"aitracker","web")
        script=r'''const fs=require('fs'),vm=require('vm');const root=process.argv[1];
(async()=>{
 function el(tag){return {tag,children:[],handlers:{},style:{},classList:{add(){}},value:'',textContent:'',hidden:false,disabled:false,appendChild(x){this.children.push(x);x.parentElement=this;return x;},remove(){},addEventListener(n,fn){this.handlers[n]=fn;},setAttribute(){},focus(){},setSelectionRange(){},dispatchEvent(){}};}
 const calls=[];const ctx={window:{attachPromptComplete:()=>{},ExtVT:{ttySession:()=> 's'}},document:{createElement:el},fetch:async(url,opt)=>{
  calls.push([url,opt&&opt.body?JSON.parse(opt.body):null]);return {ok:true,json:async()=>url.startsWith('/api/session')?{id:'s',term_attached:true,term_tty:'t',notes:[{id:'a',text:'one',pushed:true},{id:'b',text:'two',pushed:true}],note_queue:{typing:'b'}}:{ok:true,notes:[]}};}};
 vm.runInNewContext(fs.readFileSync(root+'/ext_compose.js','utf8'),ctx);
 const card=ctx.window.ComposeCard.open(el('div'),{sid:'s',tid:'t'});await card.ready;
 const rows=card.element.children.find(e=>e.className==='compose-notes').children;
 if(rows.length!==2)throw Error('queued notes missing');
 const actions=row=>Object.fromEntries(row.children.filter(e=>e.tag==='button').map(e=>[e.textContent,e]));
 const first=actions(rows[0]),second=actions(rows[1]);
 if(!second.Cancel.disabled||!second['Send now'].disabled||first.Cancel.disabled)throw Error('typing state not respected');
 await first.Later.handlers.click();await first.Cancel.handlers.click();await first['Send now'].handlers.click();
 const sent=calls.filter(x=>x[0].startsWith('/api/notes/'));
 if(!sent.some(x=>x[0]==='/api/notes/move'&&x[1].id==='a'&&x[1].to===1))throw Error('move request incorrect');
 if(!sent.some(x=>x[0]==='/api/notes/push'&&x[1].id==='a'&&x[1].pushed===true))throw Error('cancel request incorrect');
 if(!sent.some(x=>x[0]==='/api/notes/send-now'&&x[1].id==='a'))throw Error('send-now request incorrect');
 card.close();console.log('compose shows and controls queued notes');
})().catch(e=>{console.error(e);process.exit(1)});
'''
        result=subprocess.run(["node","-e",script,web],text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)

@unittest.skipUnless(__import__('shutil').which('node'), 'node required')
class TestComposePageLoad(unittest.TestCase):
    def test_assembled_page_loads_and_both_toolbars_wire_compose(self):
        from aitracker.page import build_page
        from tests.test_cr_rail_polish import _extract_script_content, _run_node, _REAL_DOM_PREAMBLE, _REAL_DOM_MID
        page=build_page()
        self.assertIn('window.ComposeCard.open(host, {sid:sid, tid:ttyId})', page)
        self.assertIn('window.ComposeCard.open(el.pane, {sid:sid, tid:st.tty})', page)
        js='\n'.join([_REAL_DOM_PREAMBLE,_extract_script_content(page),_REAL_DOM_MID,'console.log("loaded");'])
        rc,out,err=_run_node(js)
        self.assertEqual(rc,0,err)
        self.assertIn('loaded',out)
