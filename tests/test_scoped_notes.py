"""Scoped reminder notes and expiry across session providers."""
import json, os, tempfile, time, unittest
from unittest import mock
from aitracker import config, registry, store, util


class TestScopedNotes(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.patches=[mock.patch.object(config,'NOTES_FILE',os.path.join(self.tmp.name,'notes.json')),
                      mock.patch.object(config,'NOTE_QUEUE_FILE',os.path.join(self.tmp.name,'queue.json'))]
        for p in self.patches:p.start()
        self.main=os.path.join(self.tmp.name,'main'); self.work=os.path.join(self.tmp.name,'work')
        self.git=os.path.join(self.main,'.git'); self.wt=os.path.join(self.git,'worktrees','w1')
        os.makedirs(self.wt); os.makedirs(self.work)
        with open(os.path.join(self.work,'.git'),'w') as f:f.write('gitdir: '+self.wt+'\n')
        with open(os.path.join(self.wt,'commondir'),'w') as f:f.write('../..\n')
        self.repo_key='scope:repo:'+os.path.realpath(self.main)

    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.tmp.cleanup()

    def test_main_and_worktree_share_repo_reminders(self):
        store.save_notes({self.repo_key:[{'id':'aaaaaaaaaaaa','text':'repo','pushed':False}],
                          'scope:global':[{'id':'bbbbbbbbbbbb','text':'global','pushed':False}],
                          'one':[{'id':'cccccccccccc','text':'personal','pushed':False}]})
        self.assertEqual(util.main_repo_root(self.main),os.path.realpath(self.main))
        self.assertEqual(util.main_repo_root(self.work),os.path.realpath(self.main))
        a=store.notes_for('one',self.main,time.time());b=store.notes_for('two',self.work,time.time())
        self.assertEqual([(n['text'],n['scope']) for n in a],[('personal','session'),('repo','repo'),('global','global')])
        self.assertEqual([(n['text'],n['scope']) for n in b],[('repo','repo'),('global','global')])

    def test_global_notes_reach_both_provider_detail_shapes(self):
        store.save_notes({'scope:global':[{'id':'aaaaaaaaaaaa','text':'global','pushed':False}]})
        for sid in ('claude1','auggie:one'):
            with self.subTest(sid=sid):
                provider=mock.Mock();provider.prefix='auggie:' if ':' in sid else ''
                provider.parse.return_value={'meta':None,'push_when':'none','notes':[]}
                with mock.patch.object(registry,'provider_for',return_value=provider), \
                     mock.patch.object(registry,'_attached_pty',return_value=None), \
                     mock.patch.object(registry,'resolve_fork_child',return_value=''), \
                     mock.patch.object(registry,'fork_parent_of',return_value=''):
                    detail=registry.parse_any(sid)
                self.assertEqual([(n['text'],n['scope']) for n in detail['notes']],[('global','global')])

    def test_expired_reminders_are_hidden_and_pruned_on_next_write(self):
        now=time.time()
        store.save_notes({'scope:global':[{'id':'aaaaaaaaaaaa','text':'old','pushed':False,'expires':now-1},
                                          {'id':'bbbbbbbbbbbb','text':'new','pushed':False,'expires':now+100}]})
        self.assertEqual([n['text'] for n in store.notes_for('s','',now)],['new'])
        store.add_note('s','next',False)
        self.assertEqual([n['text'] for n in store.load_notes()['scope:global']],['new'])

    def test_scoped_notes_never_claim_or_pop_even_if_hand_edited(self):
        store.save_notes({'scope:global':[{'id':'aaaaaaaaaaaa','text':'reminder','pushed':True}]})
        self.assertIsNone(store.claim_next_note('scope:global','t',time.time()))
        self.assertIsNone(store.pop_next_note('scope:global',time.time()))
        self.assertEqual(len(store.load_notes()['scope:global']),1)
    def test_scoped_counts_reach_claude_and_auggie_list_rows(self):
        store.save_notes({self.repo_key:[{'id':'aaaaaaaaaaaa','text':'repo','pushed':False}],
                          'scope:global':[{'id':'bbbbbbbbbbbb','text':'global','pushed':False}],
                          'one':[{'id':'cccccccccccc','text':'personal','pushed':False}]})
        providers=[]
        for sid,cwd,prefix in [('one',self.main,''),('auggie:two',self.work,'auggie:')]:
            p=mock.Mock();p.prefix=prefix;p.available.return_value=True
            p.list.return_value=[{'id':sid,'cwd':cwd,'mtime':0}];providers.append(p)
        with mock.patch.object(registry,'PROVIDERS',providers), mock.patch.object(registry,'_models',return_value=None), \
             mock.patch.object(registry,'load_pins',return_value=[]), mock.patch.object(registry,'load_flags',return_value=[]), \
             mock.patch.object(registry,'load_forks',return_value={}):
            rows={r['id']:r for r in registry.all_sessions()}
        self.assertEqual((rows['one']['note_count'],rows['one']['scoped_notes']),(1,2))
        self.assertEqual((rows['auggie:two']['note_count'],rows['auggie:two']['scoped_notes']),(0,2))
        self.assertEqual((rows['one']['note_total'],rows['auggie:two']['note_total']),(3,2))

    def test_expiry_preserves_sending_and_unconfirmed_evidence(self):
        now=time.time()
        store.save_notes({'s':[{'id':'aaaaaaaaaaaa','text':'sending','pushed':True,'sending':1,'expires':now-1},
                               {'id':'bbbbbbbbbbbb','text':'unconfirmed','pushed':False,'unconfirmed':2,'expires':now-1},
                               {'id':'cccccccccccc','text':'queued','pushed':True,'expires':now-1}]})
        store.add_note('other','write',False)
        self.assertEqual([n['id'] for n in store.load_notes()['s']],['aaaaaaaaaaaa','bbbbbbbbbbbb'])
        self.assertEqual([n['id'] for n in store.notes_for('s','',now)],['aaaaaaaaaaaa','bbbbbbbbbbbb'])

    def test_expiry_pruning_is_persisted_even_on_noop_mutation(self):
        store.save_notes({'scope:global':[{'id':'aaaaaaaaaaaa','text':'old','pushed':False,'expires':time.time()-1}]})
        self.assertIsNone(store.claim_next_note('missing','token',time.time()))
        self.assertNotIn('scope:global',store.load_notes())

    def test_expired_unconfirmed_requeue_clears_expiry(self):
        now=time.time()
        store.save_notes({'s':[{'id':'aaaaaaaaaaaa','text':'uncertain','pushed':False,
                                'unconfirmed':now-10,'expires':now-1}]})
        stack,error=store.toggle_note_pushed('s',note_id='aaaaaaaaaaaa')
        self.assertIsNone(error)
        self.assertTrue(stack[0]['pushed'])
        self.assertNotIn('expires',stack[0])
        store.add_note('other','write',False)
        self.assertEqual(store.load_notes()['s'][0]['id'],'aaaaaaaaaaaa')

        expires=time.time()+100
        store.save_notes({'s':[{'id':'aaaaaaaaaaaa','text':'uncertain','pushed':False,
                                'unconfirmed':1,'expires':expires}]})
        stack,error=store.toggle_note_pushed('s',note_id='aaaaaaaaaaaa')
        self.assertIsNone(error)
        self.assertEqual(stack[0]['expires'],expires)

    def test_expiry_label_uses_server_local_date(self):
        expires=time.time()+86400
        store.save_notes({'scope:global':[{'id':'aaaaaaaaaaaa','text':'reminder','pushed':False,'expires':expires}]})
        note=store.notes_for('s','',time.time())[0]
        self.assertEqual(note['expires_label'],time.strftime('%d %b',time.localtime(expires)))

    def test_relative_cwd_never_selects_a_repository_scope(self):
        old=os.getcwd()
        try:
            os.chdir(self.tmp.name)
            self.assertEqual(util.main_repo_root('main'),'')
        finally:os.chdir(old)


class TestScopedRoutes(unittest.TestCase):
    def setUp(self):
        TestScopedNotes.setUp(self)
        from aitracker import server
        self.server=server
        self.auth=mock.patch.object(config,'AUTH','');self.auth.start()
        self.srv=server.Server(('127.0.0.1',0),server.Handler)
        import threading
        self.thread=threading.Thread(target=self.srv.serve_forever,daemon=True);self.thread.start()

    def tearDown(self):
        self.srv.shutdown();self.srv.server_close();self.thread.join(3)
        self.auth.stop();TestScopedNotes.tearDown(self)

    def post(self,path,body):
        import http.client
        c=http.client.HTTPConnection('127.0.0.1',self.srv.server_address[1],timeout=5)
        try:
            c.request('POST',path,json.dumps(body),{'Content-Type':'application/json'})
            r=c.getresponse();return r.status,json.loads(r.read())
        finally:c.close()

    def test_scoped_creation_and_push_refusal(self):
        with mock.patch.object(self.server,'parse_any',return_value={'meta':{'cwd':self.work}}):
            status,reply=self.post('/api/notes',{'session':'one','text':'repo reminder','scope':'repo'})
            self.assertEqual(status,200)
            note=next(n for n in reply['notes'] if n['scope']=='repo')
            self.assertEqual(self.post('/api/notes/push',{'session':'one','scope':'repo','id':note['id']})[0],400)
            self.assertEqual(self.post('/api/notes',{'session':'one','scope':'global','text':'x','pushed':True})[0],400)
            self.assertEqual(self.post('/api/notes',{'session':'one','scope':'repo:/tmp','text':'x'})[0],400)
            self.assertEqual(self.post('/api/notes',{'session':'one','text':{'bad':1}})[0],400)
            self.assertEqual(self.post('/api/notes/send-now',{'session':'one','scope':'repo','id':note['id']})[0],400)
        self.assertEqual(store.load_notes()[self.repo_key][0]['text'],'repo reminder')

    def test_expiry_validation_and_scoped_delete_preserves_other_scopes(self):
        import datetime
        tomorrow=(datetime.date.today()+datetime.timedelta(days=1)).isoformat()
        past=(datetime.date.today()-datetime.timedelta(days=1)).isoformat()
        distant=(datetime.date.today()+datetime.timedelta(days=366)).isoformat()
        with mock.patch.object(self.server,'parse_any',return_value={'meta':{'cwd':self.work}}):
            self.assertEqual(self.post('/api/notes',{'session':'one','text':'x','expires':'bad'})[0],400)
            self.assertEqual(self.post('/api/notes',{'session':'one','text':'x','expires':past})[0],400)
            self.assertEqual(self.post('/api/notes',{'session':'one','text':'x','expires':distant})[0],400)
            self.assertEqual(self.post('/api/notes',{'session':'one','text':'personal'})[0],200)
            status,reply=self.post('/api/notes',{'session':'one','scope':'global','text':'global','expires':tomorrow})
            self.assertEqual(status,200)
            note=next(n for n in reply['notes'] if n['scope']=='global')
            self.assertIn('expires',note)
            status,reply=self.post('/api/notes/delete',{'session':'one','scope':'global','id':note['id']})
            self.assertEqual(status,200)
            self.assertEqual([(n['text'],n['scope']) for n in reply['notes']],[('personal','session')])


class TestScopedUI(unittest.TestCase):
    @unittest.skipUnless(__import__("shutil").which("node"), "node required")
    def test_scoped_reminders_and_badges(self):
        import subprocess
        web=os.path.join(os.path.dirname(os.path.dirname(__file__)),"aitracker","web")
        script=r'''const fs=require('fs'),vm=require('vm');const root=process.argv[1];
const esc=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
const app=fs.readFileSync(root+'/app.js','utf8'),html=fs.readFileSync(root+'/index.html','utf8');
if(!html.includes('id=note-scope')||!html.includes('id=note-expiry'))throw Error('classic scope composer missing');
const a=app.indexOf('const PUSH_SAYS={'),b=app.indexOf('async function addNote()',a),nodes={notes_list:{},notec:{}};
const ctx={$:k=>nodes[k],esc,md:esc,ico:()=>'',lastData:{push_when:'term',note_queue:{}}};
vm.runInNewContext(app.slice(a,b)+'\nrenderNotes([{id:"aaaaaaaaaaaa",scope:"global",text:"shared",pushed:false,expires:2000000000,expires_label:"18 May"}]);',ctx);
if(!nodes.notes_list.innerHTML.includes('scope: all')||!nodes.notes_list.innerHTML.includes('expires'))throw Error('classic scoped note labels missing');
if(nodes.notes_list.innerHTML.includes('pushNote(')||nodes.notes_list.innerHTML.includes('Send now'))throw Error('classic scoped reminder is pushable');
const cr=fs.readFileSync(root+'/ext_cr_detail.js','utf8'),c=cr.indexOf('  function renderPlan('),d=cr.indexOf('  // ---- Evidence column panels ----',c),state={output:''};
const crctx={esc,setPanelCount:()=>{},setPanelBody:(_,v)=>state.output=v,mdHtml:(_,s)=>esc(s),svgIcon:()=>'',emptyHtml:()=>''};
vm.runInNewContext(cr.slice(c,d)+'\nrenderPlan({}, {}, {push_when:"term",note_queue:{},notes:[{id:"aaaaaaaaaaaa",scope:"global",text:"shared",pushed:false,expires:2000000000,expires_label:"18 May"}]});',crctx);
if(!state.output.includes('scope: all')||!state.output.includes('expires')||!state.output.includes('crd-note-scope')||!state.output.includes('crd-note-expiry'))throw Error('control-room scoped note controls missing');
if(state.output.includes('data-act="note-now"')||state.output.includes('data-act="note-cancel"'))throw Error('control-room scoped reminder is pushable');
if(!app.includes('s.note_total == null'))throw Error('classic badge does not use server note total');
const board=fs.readFileSync(root+'/ext_cr_board.js','utf8');
const match=board.match(/function noteTotal\(s\) \{[^}]+\}/);
if(!match||(board.match(/noteTotal\(s\)/g)||[]).length<5)throw Error('control-room badges do not use server note total');
const total=vm.runInNewContext('('+match[0]+')({note_count:1,scoped_notes:2,note_total:3})');
if(total!==3)throw Error('control-room total incorrect');
console.log('both note interfaces display non-pushable scoped reminders');
'''
        result=subprocess.run(["node","-e",script,web],text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)

    @unittest.skipUnless(__import__("shutil").which("node"), "node required")
    def test_note_draft_survives_refresh_only_in_same_session(self):
        import subprocess
        web=os.path.join(os.path.dirname(os.path.dirname(__file__)),"aitracker","web")
        script=r'''const fs=require('fs'),vm=require('vm');const root=process.argv[1];
const cr=fs.readFileSync(root+'/ext_cr_detail.js','utf8'),a=cr.indexOf('  function renderPlan('),b=cr.indexOf('  // ---- Evidence column panels ----',a);
const selectors=['.crd-plan-input','.crd-note-scope','.crd-note-expiry','[data-act="note-push"]'];
const wrap={_noteDraftSid:'s',elements:{},querySelector(k){return this.elements[k]||null;}};
wrap.elements[selectors[0]]={value:'draft'};wrap.elements[selectors[1]]={value:'repo'};wrap.elements[selectors[2]]={value:'2026-12-31'};wrap.elements[selectors[3]]={disabled:true};
const ctx={esc:String,setPanelCount:()=>{},setPanelBody:(w,html)=>{w.html=html;w.elements={};for(const k of selectors)w.elements[k]={value:'',disabled:false};},mdHtml:(_,s)=>String(s),svgIcon:()=>'',emptyHtml:()=>'',wrap};
vm.runInNewContext(cr.slice(a,b)+'\nrenderPlan(wrap, {}, {id:"s",push_when:"none",notes:[]});',ctx);
if(wrap.elements[selectors[0]].value!=='draft'||wrap.elements[selectors[1]].value!=='repo'||wrap.elements[selectors[2]].value!=='2026-12-31'||!wrap.elements[selectors[3]].disabled)throw Error('same-session draft lost during refresh');
vm.runInNewContext(cr.slice(a,b)+'\nrenderPlan(wrap, {}, {id:"other",push_when:"none",notes:[]});',ctx);
if(wrap.elements[selectors[0]].value||wrap.elements[selectors[1]].value||wrap.elements[selectors[2]].value||wrap.elements[selectors[3]].disabled)throw Error('draft leaked to another session');
console.log('note draft survives same-session refresh without crossing sessions');
'''
        result=subprocess.run(["node","-e",script,web],text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)

    @unittest.skipUnless(__import__("shutil").which("node"), "node required")
    def test_note_save_result_reports_success_and_failure(self):
        import subprocess
        web=os.path.join(os.path.dirname(os.path.dirname(__file__)),"aitracker","web")
        script=r'''const fs=require('fs'),vm=require('vm');const root=process.argv[1];
(async()=>{
 const src=fs.readFileSync(root+'/ext_cr_boot.js','utf8'), a=src.indexOf("  on('cr:note-push'"),b=src.indexOf('  // Remove a queued note',a);
 if(a<0||b<0)throw Error('note event handler missing');
 const listeners={},events=[],calls=[];let ok=false;
 const ctx={on:(name,fn)=>listeners[name]=fn,emit:(name,p)=>events.push([name,p]),fetch:(url,opt)=>{calls.push([url,JSON.parse(opt.body)]);return Promise.resolve({ok});},cur:'s',poll:()=>{},loadSide:()=>{}};
 vm.runInNewContext(src.slice(a,b),ctx);
 await listeners['cr:note-push']({sessionId:'s',text:'remember',scope:'repo',expires:'2026-12-31',composer:'plan'});
 if(calls[0][1].pushed!==false||calls[0][1].scope!=='repo'||calls[0][1].expires!=='2026-12-31')throw Error('scoped reminder payload incorrect');
 let result=events.find(x=>x[0]==='cr:note-result');
 if(!result||result[1].ok!==false||result[1].text!=='remember'||result[1].composer!=='plan')throw Error('failure result missing');
 ok=true;events.length=0;
 await listeners['cr:note-push']({sessionId:'s',text:'remember',scope:'repo',composer:'plan'});
 result=events.find(x=>x[0]==='cr:note-result');
 if(!result||result[1].ok!==true)throw Error('success result missing');
 console.log('note save reports success or failure without losing draft');
})().catch(e=>{console.error(e);process.exit(1)});
'''
        result=subprocess.run(["node","-e",script,web],text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)

    @unittest.skipUnless(__import__("shutil").which("node"), "node required")
    def test_note_save_result_preserves_user_draft(self):
        import subprocess
        web=os.path.join(os.path.dirname(os.path.dirname(__file__)),"aitracker","web")
        script=r'''const fs=require('fs'),vm=require('vm');const root=process.argv[1];
const src=fs.readFileSync(root+'/ext_cr_detail.js','utf8'),a=src.indexOf('      ctx.on("cr:note-result"'),b=src.indexOf('\n      });',a);
if(a<0||b<0)throw Error('note result listener missing');
const listeners={},input={value:'draft'},button={disabled:true},ui={sid:'s'};
const ctx={ctx:{on:(name,fn)=>listeners[name]=fn},ui,node:{},qs:(_,selector)=>selector==='.crd-plan-input'?input:button};
vm.runInNewContext(src.slice(a,b+'\n      });'.length),ctx);
listeners['cr:note-result']({sessionId:'s',composer:'plan',text:'draft',ok:false});
if(input.value!=='draft'||button.disabled)throw Error('failed save lost draft or left button disabled');
input.value='newer text';button.disabled=true;
listeners['cr:note-result']({sessionId:'s',composer:'plan',text:'draft',ok:true});
if(input.value!=='newer text'||button.disabled)throw Error('success erased a newer draft');
input.value='draft';button.disabled=true;
listeners['cr:note-result']({sessionId:'other',composer:'plan',text:'draft',ok:true});
if(input.value!=='draft'||!button.disabled)throw Error('another session changed the draft');
listeners['cr:note-result']({sessionId:'s',composer:'plan',text:'draft',ok:true});
if(input.value!==''||button.disabled)throw Error('successful save did not clear matching draft');
console.log('save result preserves drafts safely');
'''
        result=subprocess.run(["node","-e",script,web],text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)


    @unittest.skipUnless(__import__('shutil').which('node'), 'node required')
    def test_queue_boundaries_ignore_scoped_reminders(self):
        import subprocess
        web=os.path.join(os.path.dirname(os.path.dirname(__file__)),'aitracker','web')
        script=r'''const fs=require('fs'),vm=require('vm');const root=process.argv[1];
(async()=>{
 const app=fs.readFileSync(root+'/app.js','utf8'),a=app.indexOf('async function queueNoteAction('),b=app.indexOf('function copyNote(',a),calls=[];
 const ctx={cur:'s',lastData:{note_queue:{},notes:[{id:'a',scope:'session'},{id:'b',scope:'session'},{id:'g',scope:'global'}]},STALE:{},sessJSON:async(p,o)=>{calls.push([p,JSON.parse(o.body)]);return {ok:true};},renderNotes:()=>{},renderSide:()=>{},poll:()=>{},toast:()=>{}};
 vm.runInNewContext(app.slice(a,b),ctx);
 await ctx.moveQueuedNote('b',1);if(calls.length)throw Error('move used scoped reminder as session boundary');
 await ctx.moveQueuedNote('b',-1);if(calls.length!==1||calls[0][1].to!==0)throw Error('session reorder target wrong');
 console.log('session queue boundaries exclude scoped reminders');
})().catch(e=>{console.error(e);process.exit(1)});
'''
        result=subprocess.run(['node','-e',script,web],text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)

    @unittest.skipUnless(__import__("shutil").which("node"),"node required")
    def test_scoped_actions_carry_scope_and_expiry(self):
        import subprocess
        web=os.path.join(os.path.dirname(os.path.dirname(__file__)),"aitracker","web")
        script=r'''const fs=require('fs'),vm=require('vm');const root=process.argv[1];
(async()=>{
 const src=fs.readFileSync(root+'/app.js','utf8'),a=src.indexOf('async function addNote()'),b=src.indexOf('async function pushNote(',a);
 if(a<0||b<0)throw Error('classic note actions missing');
 const calls=[],fields={noteinput:{value:'remember'},'note-scope':{value:'repo'},'note-expiry':{value:'2026-12-31'}};
 const ctx={cur:'s',lastData:{notes:[{id:'aaaaaaaaaaaa',text:'remember',scope:'repo',pushed:false}]},STALE:{},$:k=>fields[k],
  sessJSON:async(path,opts)=>{calls.push([path,JSON.parse(opts.body)]);return {ok:true,notes:[{id:'aaaaaaaaaaaa',text:'remember',scope:'repo',pushed:false}]}},
  renderNotes:()=>{},renderSide:()=>{},poll:()=>{},toast:()=>{},alert:()=>{}};
 vm.runInNewContext(src.slice(a,b),ctx);await ctx.addNote();await ctx.removeNote(0);
 if(calls[0][0]!=='/api/notes'||calls[0][1].scope!=='repo'||calls[0][1].expires!=='2026-12-31'||calls[0][1].pushed)throw Error('scoped add payload incorrect');
 if(calls[1][0]!=='/api/notes/delete'||calls[1][1].scope!=='repo'||calls[1][1].id!=='aaaaaaaaaaaa')throw Error('scoped delete payload incorrect');
 console.log('classic scoped note actions use server-derived scope');
})().catch(e=>{console.error(e);process.exit(1)});
'''
        result=subprocess.run(["node","-e",script,web],text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
