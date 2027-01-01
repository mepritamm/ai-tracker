import shutil
import unittest

from tests.test_links_liveness import _read_page, _extract_script_content, _run_node, _JS_PREAMBLE, _JS_MID


@unittest.skipUnless(shutil.which('node'), 'node not available')
class TestGrouping(unittest.TestCase):
    def run_js(self, code):
        source = '\n'.join((_JS_PREAMBLE, _extract_script_content(_read_page()), _JS_MID, code))
        rc, out, err = _run_node(source)
        self.assertEqual(rc, 0, out + err)

    def test_group_headers_preserve_case(self):
        import re
        page = _read_page()
        rule = re.search(r'\.cr\s+\.crd-link-group\s*\{([^}]*)\}', page)
        self.assertIsNotNone(rule)
        self.assertNotIn('text-transform: uppercase', rule.group(1))

    def test_phone_controls_have_touch_targets(self):
        import re
        from tests.test_page_css import _extract_media_blocks
        blocks = _extract_media_blocks(_read_page(), 'max-width: 480px')
        rules = re.findall(r'([^{}]+)\{\s*min-height:\s*44px\s*;\s*\}', '\n'.join(blocks))
        self.assertTrue(any('crd-groupbar button' in r and 'crd-copy-evidence' in r for r in rules))

    def test_link_classification_and_labels(self):
        self.run_js(r'''
const assert = require('assert');
const d = window.deriveLinks({prs:[{url:'https://github.com/o/r/pull/12',created:true}],
 files:[{path:'/w/p/reports/a.md',rel:'reports/a.md',created:true,alive:true},
        {path:'/w/p/reports/pull/12-review.md',created:true,alive:true}],
 narrative:[{text:'https://example-org.atlassian.net/browse/PROJ-1 https://x.slack.com/archives/C1/p2 http://localhost:8790/api/session https://example-org.atlassian.net/wiki/spaces/X https://github.com/o/r https://example.org/x'}]});
const all=d.generated.concat(d.worked), by=Object.fromEntries(all.map(x=>[x.kind,x]));
for(const kind of ['pr','file','jira','slack','local','confluence','github','web']) assert(by[kind],kind);
assert.equal(by.pr.label,'github.com/o/r/pull/12');
assert.equal(all.find(x=>x.url==='/w/p/reports/a.md').label,'reports/a.md');
assert.equal(by.jira.host,'example-org.atlassian.net');
assert.equal(by.local.label,'localhost:8790/api/session');
assert.equal(all.find(x=>x.url==='/w/p/reports/pull/12-review.md').kind,'file');
assert.equal(_dlKind('https://example-org.atlassian.net/browse/X-1?x=/pull/3',false),'jira');
''')

    def test_groups_rows_markup_and_defaults(self):
        self.run_js(r'''
const assert=require('assert'), I=CR.detail._internal;
const files=[{path:'/w/proj/reports/a/p.md',absolute:'/w/proj/reports/a/p.md',rel:'reports/a/p.md',dir:'reports/a',ext:'md'},
 {path:'/w/proj/x.py',absolute:'/w/proj/x.py',rel:'x.py',dir:'',ext:'py'},
 {path:'/w/proj/reports/a/q.md',rel:'reports/a/q.md',dir:'reports/a',ext:'md',agent:true},
 {path:'/h/.claude/z.md',rel:'~/.claude/z.md',dir:'~/.claude',ext:'md'}, {path:'legacy'}];
const fm=I.GROUP_MODES.files;
assert.deepEqual(I.groupRows(files.slice(0,4),fm.folder.keyOf,fm.folder.labelOf).map(g=>[g.label,g.rows.length]),[['reports/a',2],['./',1],['~/.claude',1]]);
assert.deepEqual(I.groupRows(files.slice(0,4),fm.type.keyOf,fm.type.labelOf).map(g=>[g.label,g.rows.length]),[['MD',3],['PY',1]]);
assert.deepEqual(I.groupRows(files.slice(0,4),fm.who.keyOf,fm.who.labelOf).map(g=>[g.label,g.rows.length]),[['main session',3],['background agents',1]]);
let html=I.filesHtml(files,'folder');
assert(html.includes('data-path="/w/proj/reports/a/p.md"'));
assert(html.includes('data-copy="/w/proj/reports/a/p.md"'));
assert(html.includes('>p.md</span>'));
assert(html.includes('>legacy</span>'));
assert(!html.includes('title="/w/proj/reports/a/p.md"'));
assert(html.includes('data-copy="" aria-label="Copy absolute path" disabled'));
assert(I.filesHtml([{path:'/unsafe/without-server-absolute.py',dir:'/',rel:'/unsafe/without-server-absolute.py'}],'folder').includes('data-copy="" aria-label="Copy absolute path" disabled'));
assert(I.filesHtml(files,'type').includes('>reports/a/p.md</span>'));
assert(I.filesHtml([{path:'/root.py',rel:'/root.py',dir:'/',ext:'py'}],'folder').includes('>root.py</span>'));
assert(I.filesHtml([{path:['malformed']}],'folder').includes('>malformed</span>'));
const links=window.deriveLinks({prs:[{url:'https://github.com/o/r/pull/12',created:true}],narrative:[{text:'https://x.slack.com/a'}]});
let h=I.linksHtml(links,'kind');
assert(h.includes('crd-link-group') && h.includes('>PRS</span>') && h.includes('>SLACK</span>'));
assert(h.includes('href="https://github.com/o/r/pull/12"') && h.includes('data-copy="https://github.com/o/r/pull/12"') && h.includes('>github.com/o/r/pull/12</a>'));
h=I.linksHtml(links,'source'); assert(h.includes('GENERATED HERE') && h.includes('WORKED ON') && h.includes('crd-link-footnote'));
assert(h.includes('crd-link-generated') && h.includes('crd-link-worked'));
const kinds=['web','file','local','github','slack','confluence','jira','pr'];
const sorted=I.linksHtml({worked:kinds.map(kind=>({kind,url:'https://x/'+kind,group:'worked'}))},'kind');
let last=-1; for(const label of ['PRS','JIRA','CONFLUENCE','SLACK','GITHUB','LOCALHOST','LOCAL FILES','WEB']) {let i=sorted.indexOf('>'+label+'</span>'); assert(i>last,label);last=i;}
const lm=I.GROUP_MODES.links.host;
assert.deepEqual(I.groupRows(links.generated.concat(links.worked),lm.keyOf,lm.labelOf).map(g=>g.label),['github.com','x.slack.com']);
assert.equal(I.groupMode('files',{}),'folder'); assert.equal(I.groupMode('links',{}),'kind');
localStorage.setItem('cr.groupBy.files','who'); assert.equal(I.groupMode('files',{}),'who');
localStorage.setItem('cr.groupBy.links','invalid'); assert.equal(I.groupMode('links',{}),'kind');
assert(I.groupBarHtml('files',Object.keys(fm),'folder').includes('aria-pressed="true"'));
''')

    def test_delegated_copy_and_group_clicks(self):
        # Bind the actual delegated listener inside the same production closure.
        bundle = _extract_script_content(_read_page())
        start = bundle.index('    node.addEventListener("click", function (ev) {')
        end = bundle.index('\n\n    function runSessionSearch(query)', start)
        listener = bundle[start:end]
        marker = '  window.CR.detail._internal = {'
        bundle = bundle.replace(marker, '  window.__bindDetailClick = function(node, ui, ctx) {\n' + listener + '\n  };\n' + marker, 1)
        code = r'''
const assert=require('assert'), I=CR.detail._internal;
const body={}, count={}, wrap={querySelector:s=>s==='.crd-panel-count'?count:body};
const session={files:[{path:'/w/a.md',absolute:'/w/a.md',rel:'a.md',dir:'',ext:'md'}]};
const ui={sid:'s',panels:{files:wrap},lastSession:session}, ctx={dialog:()=>{throw Error('opened diff')}};
let click; const node={addEventListener:(event,fn)=>{if(event==='click') click=fn}};
__bindDetailClick(node,ui,ctx);
let copied; Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:x=>{copied=x;return Promise.resolve()}}});
const html=I.filesHtml(session.files,'folder');
const copyTag=html.match(/<button[^>]*class="crd-copy-evidence"[^>]*>/)[0];
const attrs=Object.fromEntries([...copyTag.matchAll(/(data-[\w-]+)="([^"]*)"/g)].map(m=>[m[1],m[2]]));
const row={getAttribute:k=>k==='data-act'?'file-row':'/w/a.md'};
const button={textContent:'copy',getAttribute:k=>attrs[k]||null,closest:s=>s==='[data-act]'?(attrs['data-act']?button:row):null};
click({target:button}); assert.equal(copied,'/w/a.md');
const mode={getAttribute:k=>({'data-act':'group-by','data-panel':'files','data-mode':'type'}[k]),closest:s=>s==='[data-act]'?mode:null};
click({target:mode}); assert.equal(ui.groupBy.files,'type'); assert.equal(localStorage.getItem('cr.groupBy.files'),'type'); assert(body.innerHTML.includes('>MD</span>'));
'''
        rc, out, err = _run_node('\n'.join((_JS_PREAMBLE, bundle, _JS_MID, code)))
        self.assertEqual(rc, 0, out + err)

    def test_timeline_uses_relative_display_with_legacy_fallback(self):
        self.run_js(r'''
const assert=require('assert'), I=CR.detail._internal;
const entries=I.mergeTimeline({files:[{path:'/w/a/b.py',rel:'a/b.py'},{path:'/w/old.py'}]});
assert.deepEqual(entries.map(e=>e.target),['a/b.py','/w/old.py']);
''')

    def test_renderers_and_copy_feedback(self):
        self.run_js(r'''
const assert=require('assert'), I=CR.detail._internal;
function wrap(){const count={},body={};return {count,body,querySelector:s=>s==='.crd-panel-count'?count:body};}
const f=wrap(),l=wrap();
const session={files:[{path:'/work/a.py',absolute:'/work/a.py',rel:'a.py',dir:'',ext:'py',created:true}],prs:[]};
I.renderFiles(f,session,{}); I.renderLinks(l,session,{});
assert(f.body.innerHTML.includes('data-panel="files"') && f.body.innerHTML.includes('>a.py</span>'));
assert(l.body.innerHTML.includes('data-panel="links"') && l.body.innerHTML.includes('LOCAL FILES'));
let command, copied, button={textContent:'copy',getAttribute:()=>'/work/a.py'};
Object.defineProperty(navigator,'clipboard',{configurable:true,value:undefined});
document.createElement=()=>({tagName:'TEXTAREA',style:{},select(){},setSelectionRange(){}});
document.body.appendChild=t=>{copied=t.value}; document.body.removeChild=()=>{};
document.execCommand=c=>{command=c;return true};
I.copyEvidence(button);
assert.equal(command,'copy'); assert.equal(copied,'/work/a.py'); assert.equal(button.textContent,'copied');
''')
