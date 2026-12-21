"""Quick prompt library persistence, ranking and validation."""
import json, os, tempfile, unittest
from unittest import mock
from aitracker import config, store


class TestPromptLibrary(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.patch=mock.patch.object(config,'PROMPTS_FILE',os.path.join(self.tmp.name,'prompts.json'),create=True)
        self.patch.start()

    def tearDown(self):
        self.patch.stop();self.tmp.cleanup()

    def test_usage_ranking_and_persistence(self):
        store.save_prompt('c','body c');store.save_prompt('a','body a');store.save_prompt('b','body b')
        store.use_prompt('b',10);store.use_prompt('a',20);store.use_prompt('b',30)
        self.assertEqual([p['name'] for p in store.load_prompts()],['b','a','c'])
        self.assertEqual([p['uses'] for p in store.load_prompts()],[2,1,0])
        with open(config.PROMPTS_FILE) as f:self.assertIsInstance(json.load(f),list)
        store.delete_prompt('a')
        self.assertEqual([p['name'] for p in store.load_prompts()],['b','c'])

    def test_invalid_prompts_and_overlong_bodies_are_rejected(self):
        for name in ('', '../x','Bad','x'*33):
            with self.subTest(name=name), self.assertRaises(ValueError):store.save_prompt(name,'body')
        with self.assertRaises(ValueError):store.save_prompt('valid','x'*4001)
        self.assertEqual(store.load_prompts(),[])

    def test_corrupt_prompt_file_is_not_overwritten(self):
        with open(config.PROMPTS_FILE,'w') as f:f.write('{invalid')
        with self.assertRaises(ValueError):store.save_prompt('valid','body')
        with open(config.PROMPTS_FILE) as f:self.assertEqual(f.read(),'{invalid')
    def test_equal_usage_ranks_by_recent_time_then_name(self):
        store.save_prompt('z','z');store.save_prompt('a','a')
        self.assertEqual([p['name'] for p in store.load_prompts()],['a','z'])
        store.use_prompt('z',10);store.use_prompt('a',20)
        self.assertEqual([p['name'] for p in store.load_prompts()],['a','z'])
        store.use_prompt('z',20);store.use_prompt('a',20)
        self.assertEqual([p['name'] for p in store.load_prompts()],['a','z'])

    def test_prompt_library_never_exceeds_200_entries(self):
        rows=[{'name':'p%d'%i,'body':'x','uses':0,'last':0} for i in range(200)]
        store._save_json(config.PROMPTS_FILE,rows)
        with self.assertRaises(ValueError):store.save_prompt('overflow','x')
        self.assertEqual(len(store.load_prompts()),200)


class TestPromptRoutes(unittest.TestCase):
    def setUp(self):
        import threading
        from aitracker import server
        self.server=server;self.tmp=tempfile.TemporaryDirectory()
        self.patches=[mock.patch.object(config,'PROMPTS_FILE',os.path.join(self.tmp.name,'prompts.json')),
                      mock.patch.object(config,'AUTH','')]
        for p in self.patches:p.start()
        self.srv=server.Server(('127.0.0.1',0),server.Handler)
        self.thread=threading.Thread(target=self.srv.serve_forever,daemon=True);self.thread.start()

    def tearDown(self):
        self.srv.shutdown();self.srv.server_close();self.thread.join(3)
        for p in reversed(self.patches):p.stop()
        self.tmp.cleanup()

    def request(self,method,path,body=None):
        import http.client
        c=http.client.HTTPConnection('127.0.0.1',self.srv.server_address[1],timeout=5)
        try:
            c.request(method,path,json.dumps(body) if body is not None else None,{'Content-Type':'application/json'})
            r=c.getresponse();return r.status,json.loads(r.read())
        finally:c.close()

    def test_prompt_routes_round_trip_and_invalid_name(self):
        self.assertEqual(self.request('GET','/api/prompts'),(200,{'prompts':[]}))
        self.assertEqual(self.request('POST','/api/prompts',{'action':'save','name':'con','body':'continue'})[0],200)
        self.assertEqual(self.request('POST','/api/prompts',{'action':'use','name':'con'})[0],200)
        self.assertEqual(self.request('GET','/api/prompts')[1]['prompts'][0]['uses'],1)
        self.assertEqual(self.request('POST','/api/prompts',{'action':'save','name':'BAD','body':'x'})[0],400)
        self.assertEqual(self.request('POST','/api/prompts',{'action':'delete','name':'con'})[0],200)
        self.assertEqual(self.request('GET','/api/prompts')[1]['prompts'],[])

        with mock.patch.object(self.server.Handler,'_readonly',return_value=True):
            self.assertEqual(self.request('GET','/api/prompts')[0],403)


class TestPromptUI(unittest.TestCase):
    @unittest.skipUnless(__import__("shutil").which("node"), "node required")
    def test_prompt_completion_expands_only_known_names(self):
        import subprocess
        web=os.path.join(os.path.dirname(os.path.dirname(__file__)),"aitracker","web")
        script=r'''const fs=require('fs'),vm=require('vm');const root=process.argv[1];
(async()=>{
 const src=fs.readFileSync(root+'/shared.js','utf8'),a=src.indexOf('function attachPromptComplete('),b=src.indexOf('// prompt-complete end',a);
 if(a<0||b<0)throw Error('prompt completion helper missing');
 const calls=[];
 function element(tag){return {tag,children:[],style:{},handlers:{},appendChild(x){this.children.push(x);x.parentElement=this;return x;},remove(){if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(x=>x!==this);},addEventListener(n,fn){this.handlers[n]=fn;},setAttribute(){}};}
 const parent=element('div'),input=element('textarea');parent.appendChild(input);
 input.value='!!con';input.selectionStart=5;input.selectionEnd=5;input.setSelectionRange=(a,b)=>{input.selectionStart=a;input.selectionEnd=b;};input.dispatchEvent=()=>{};
 const ctx={window:{},document:{createElement:element,addEventListener:()=>{}},Event:function(t){this.type=t;},fetch:async(url,opt)=>{calls.push([url,opt]);return {ok:true,json:async()=>({prompts:[{name:'con',body:'continue, re-read CLAUDE.md'}]})};}};
 vm.runInNewContext(src.slice(a,b),ctx);ctx.attachPromptComplete(input);
 await input.handlers.input();
 const event={key:'Enter',prevented:false,preventDefault(){this.prevented=true;},stopPropagation(){}};
 input.handlers.keydown(event);
 await Promise.resolve();
 if(!event.prevented||input.value!=='continue, re-read CLAUDE.md')throw Error('known prompt did not expand');
 if(calls.filter(x=>x[0]==='/api/prompts'&&x[1]&&x[1].method==='POST').length!==1)throw Error('prompt usage was not recorded exactly once');
 input.value='!!unknown';input.selectionStart=input.value.length;input.selectionEnd=input.value.length;
 await input.handlers.input();const unknown={key:'Enter',prevented:false,preventDefault(){this.prevented=true;},stopPropagation(){}};input.handlers.keydown(unknown);
 if(unknown.prevented||input.value!=='!!unknown')throw Error('unknown prompt was changed');
 console.log('prompt completion expands known names and preserves unknown input');
})().catch(e=>{console.error(e);process.exit(1)});
'''
        result=subprocess.run(["node","-e",script,web],text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)

    @unittest.skipUnless(__import__("shutil").which("node"), "node required")
    def test_prompt_config_editor_saves(self):
        import subprocess
        web=os.path.join(os.path.dirname(os.path.dirname(__file__)),"aitracker","web")
        script=r'''const fs=require('fs'),vm=require('vm');const root=process.argv[1];
(async()=>{
 const src=fs.readFileSync(root+'/ext_cr_dialogs.js','utf8'),a=src.indexOf('  function quickPromptsBlock('),b=src.indexOf('  // quick-prompts-config end',a);
 if(a<0||b<0)throw Error('quick prompts config block missing');
 const calls=[];
 function el(tag,attrs={},children=[]){const e={tag,attrs,children:[],handlers:{},value:'',textContent:'',appendChild(x){this.children.push(x);return x;},addEventListener(n,fn){this.handlers[n]=fn;},setAttribute(k,v){this.attrs[k]=v;}};if(attrs.text)e.textContent=attrs.text;children.forEach(x=>e.appendChild(x));return e;}
 const ctx={h:el,fetch:async(url,opt)=>{calls.push([url,opt]);return {ok:true,json:async()=>({prompts:[{name:'con',body:'continue'}]})};},document:{createElement:el},console};
 vm.runInNewContext(src.slice(a,b)+'\nvar block=quickPromptsBlock();',ctx);
 await new Promise(r=>setTimeout(r,0));
 const walk=(e,fn)=>{if(fn(e))return e;for(const child of e.children||[]){if(typeof child==='object'){const v=walk(child,fn);if(v)return v;}}return null};
 const name=walk(ctx.block,e=>e.attrs&&e.attrs['aria-label']==='Prompt name'),body=walk(ctx.block,e=>e.attrs&&e.attrs['aria-label']==='Prompt body');
 const save=walk(ctx.block,e=>e.textContent==='Save prompt'),edit=walk(ctx.block,e=>e.textContent==='Edit'),del=walk(ctx.block,e=>e.textContent==='Delete');
 if(!name||!body||!save||!edit||!del)throw Error('prompt editor controls missing');
 edit.handlers.click();if(name.value!=='con'||body.value!=='continue')throw Error('prompt edit did not load content');
 await del.handlers.click();
 if(!calls.some(x=>x[1]&&x[1].method==='POST'&&JSON.parse(x[1].body).action==='delete'&&JSON.parse(x[1].body).name==='con'))throw Error('prompt delete payload incorrect');
 name.value='new';body.value='body';await save.handlers.click();
 const post=calls.find(x=>x[1]&&x[1].method==='POST'&&JSON.parse(x[1].body).action==='save');
 if(!post||JSON.parse(post[1].body).name!=='new'||JSON.parse(post[1].body).body!=='body')throw Error('prompt save payload incorrect');
 console.log('config prompt editor saves user input');
})().catch(e=>{console.error(e);process.exit(1)});
'''
        result=subprocess.run(["node","-e",script,web],text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
    def test_all_note_and_compose_inputs_share_completion(self):
        from aitracker.page import build_page
        page=build_page()
        for selector in ('#noteinput','.crd-plan-input','.crd-note-queue-input','.crd-phone-input','.compose-input'):
            self.assertIn(selector,page)
        self.assertIn('window.attachPromptComplete=attachPromptComplete',page)
