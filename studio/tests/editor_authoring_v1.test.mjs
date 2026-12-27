// Offline, dependency-free frontend state tests: node --test studio/tests/editor_authoring_v1.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
globalThis.matchMedia = () => ({ matches: false });
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
globalThis.document = { activeElement: null };
const st = await import('../stark_studio/editor/js/state.js');
const op = await import('../stark_studio/editor/js/ops.js');
const fx = () => ({
  id: 'gear', draftVersion: 7, name: 'Стенд', stats: {},
  parts: [{id:'P1', name:'Base'}, {id:'P2', name:'Screw', tags:['fastener']}],
  hints: {ru:{H1:'Установить кожух'}, kk:{}, en:{}},
  steps: [{id:'S01', hintKey:'H1', parts:['P1'], fasteners:[{name:'Screw',qty:1,partIds:['P2'],partPaths:{}}],
    review:'Проверить зазор', partPaths:{P1:null}, insertPath:null, checks:[], tool:''}]
});
const reply = (body, status = 200) => new Response(JSON.stringify(body), {status,headers:{'content-type':'application/json'}});
test('manual geometry: Y-up millimetres, multiple segments, final assembled location', () => {
  assert.deepEqual(op.manualPath(' 0 250 -10\n0 50,5 0'), [[0,.25,-.01],[0,.0505,0],[0,0,0]]);
  assert.deepEqual(op.manualPath('5 0 0\n0 0 0'), [[.005,0,0],[0,0,0]]);
  for (const text of ['', 'x 0 0', '0 0', 'NaN 2 3', '0 0 0', '2e100 0 0', '10 20 30\n'.repeat(65)])
    assert.throws(() => op.manualPath(text));
});
test('manual fastener path invalidates signoff, preserves concern and supports undo', async () => {
  const project = fx(); project.steps[0].reviewResolution = { reviewer:'А.Б.', reason:'Сверено с чертежом' };
  st.setProject(project); assert.equal(st.issues().length, 0);
  const path = op.manualPath('0 80 0');
  op.setManualPath(st.S.steps[0], 'P2', path);
  assert.deepEqual(st.partPath(st.S.steps[0], 'P2'), path); assert.equal(st.S.steps[0].insertPath, null);
  assert.match(st.S.steps[0].review, /зазор/); assert.ok(st.issues().some((x) => x.block));
  assert.equal(st.S.steps[0].reviewResolution, undefined);
  st.undo(); assert.deepEqual(st.S.steps[0].reviewResolution, project.steps[0].reviewResolution);
  assert.deepEqual(st.S.steps[0].fasteners,project.steps[0].fasteners);
  st.setProject(fx()); // discard test debounce
});
test('flush serializes edits arriving in flight and advances the expected token', async () => {
  st.setProject(fx()); const sent = [], pending = [];
  globalThis.fetch = async (path, opts) => {
    assert.match(path,/gear\/steps$/); const body = JSON.parse(opts.body);
    sent.push(body); if (sent.length === 1) await new Promise((resolve) => pending.push(resolve));
    return reply({steps:body.steps,stats:{},draftVersion:7+sent.length});
  };
  st.change(() => {st.S.steps[0].tool = 'A';}); const saving = st.flush();
  await new Promise((r) => setTimeout(r, 1));
  st.change(() => {st.S.steps[0].tool = 'B';}); pending[0](); await saving;
  assert.deepEqual(sent.map((r)=>[r.expected_version,r.steps[0].tool]),[[7,'A'],[8,'B']]);
  assert.equal(st.S.project.draftVersion,9); assert.equal(st.isDirty(),false); st.setProject(fx());
});
test('409 retains local recovery data, blocks overwrite/retry, and does not switch projects', async () => {
  st.setProject(fx()); let count = 0; globalThis.fetch = async () => { count++; return reply({detail:'Устаревшая версия'},409); };
  st.change(() => {st.S.steps[0].tool='Несохранённое';});
  await assert.rejects(st.flush(),{status:409}); await assert.rejects(st.closeProject(),{status:409});
  assert.equal(count,1); assert.equal(st.isDirty(),true);
  assert.equal(st.draftCopy().steps[0].tool,'Несохранённое'); assert.equal(st.S.project.id,'gear');
  st.setProject(fx());
});
test('save applies server-invalidated approval without dropping later content', async () => {
  st.setProject(fx()); const step=st.S.steps[0]; step.reviewResolution={reviewer:'Q',reason:'Checked'};
  st.change(() => {step.tool='Key';});
  globalThis.fetch=async (_p,o) => {const b=JSON.parse(o.body); delete b.steps[0].reviewResolution; return reply({steps:b.steps, stats:{}, draftVersion:8});};
  await st.flush(); assert.equal(st.S.steps[0].tool,'Key'); assert.equal(st.S.steps[0].reviewResolution,undefined); assert.equal(st.issues()[0].block,true);
  st.setProject(fx());
});
test('a late transformation cannot overwrite a new local edit or another project', () => {
  st.setProject(fx()); st.change(()=>{ st.S.steps[0].tool = 'Пользовательская правка'; });
  assert.throws(()=>st.applyServer(fx(),7), {status:409});
  assert.equal(st.S.steps[0].tool,'Пользовательская правка');
  st.setProject({...fx(),id:'other'});
  assert.throws(()=>st.applyServer(fx(),7), /другой проект/); assert.equal(st.S.project.id,'other');
  st.setProject(fx());
});
