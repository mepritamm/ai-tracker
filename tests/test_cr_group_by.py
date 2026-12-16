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

    def test_link_classification_and_labels(self):
        self.run_js(r'''
const assert = require('assert');
const d = window.deriveLinks({prs:[{url:'https://github.com/o/r/pull/12',created:true}],
 files:[{path:'/w/p/reports/a.md',rel:'reports/a.md',created:true,alive:true}],
 narrative:[{text:'https://advisor360.atlassian.net/browse/AIO-1 https://x.slack.com/archives/C1/p2 http://localhost:8790/api/session https://advisor360.atlassian.net/wiki/spaces/X https://github.com/o/r https://example.org/x'}]});
const all=d.generated.concat(d.worked), by=Object.fromEntries(all.map(x=>[x.kind,x]));
for(const kind of ['pr','file','jira','slack','local','confluence','github','web']) assert(by[kind],kind);
assert.equal(by.pr.label,'github.com/o/r/pull/12');
assert.equal(by.file.label,'reports/a.md');
assert.equal(by.jira.host,'advisor360.atlassian.net');
assert.equal(by.local.label,'localhost:8790/api/session');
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
assert(I.filesHtml(files,'type').includes('>reports/a/p.md</span>'));
assert(I.filesHtml([{path:'/root.py',rel:'/root.py',dir:'/',ext:'py'}],'folder').includes('>root.py</span>'));
assert(I.filesHtml([{path:['malformed']}],'folder').includes('>malformed</span>'));
const links=window.deriveLinks({prs:[{url:'https://github.com/o/r/pull/12',created:true}],narrative:[{text:'https://x.slack.com/a'}]});
let h=I.linksHtml(links,'kind');
assert(h.includes('crd-link-group') && h.includes('>PRS</span>') && h.includes('>SLACK</span>'));
assert(h.includes('href="https://github.com/o/r/pull/12"') && h.includes('data-copy="https://github.com/o/r/pull/12"') && h.includes('>github.com/o/r/pull/12</a>'));
h=I.linksHtml(links,'source'); assert(h.includes('GENERATED HERE') && h.includes('WORKED ON') && h.includes('crd-link-footnote'));
const lm=I.GROUP_MODES.links.host;
assert.deepEqual(I.groupRows(links.generated.concat(links.worked),lm.keyOf,lm.labelOf).map(g=>g.label),['github.com','x.slack.com']);
assert.equal(I.groupMode('files',{}),'folder'); assert.equal(I.groupMode('links',{}),'kind');
localStorage.setItem('cr.groupBy.files','who'); assert.equal(I.groupMode('files',{}),'who');
localStorage.setItem('cr.groupBy.links','invalid'); assert.equal(I.groupMode('links',{}),'kind');
assert(I.groupBarHtml('files',Object.keys(fm),'folder').includes('aria-pressed="true"'));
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
let copied, button={textContent:'copy',getAttribute:()=>'/work/a.py'};
Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:x=>{copied=x;return Promise.resolve();}}});
let stopped=false;
I.copyEvidenceClick({stopPropagation:()=>{stopped=true;}},button);
assert(stopped, 'copy click must not reach the file row');
Promise.resolve().then(()=>{assert.equal(copied,'/work/a.py');assert.equal(button.textContent,'copied');}).catch(e=>{console.error(e);process.exitCode=1;});
''')
