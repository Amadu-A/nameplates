// tests/frontend.mjs
/** Проверки HTTP-ошибок, payload и освобождения файлов без браузера. */
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {request} from '../static/js/api.js';
import {PlateDocument} from '../static/js/document.js';
import {DraftState} from '../static/js/state.js';

test('payload and success', async () => {
  const blob = new Blob(['svg']);
  const result = await request('/api/render', ['value'], async (path, options) => {
    assert.equal(path, '/api/render');
    assert.deepEqual(JSON.parse(options.body), {values:['value']});
    return {ok:true, blob:async () => blob};
  });
  assert.equal(result, blob);
});
test('expected error', async () => {
  await assert.rejects(request('/api/render', [], async () => ({ok:false, json:async () => ({detail:'Ошибка поля'})})), /Ошибка поля/);
});
test('catalog', async () => {
  assert.deepEqual(await request('/api/catalog', null, async () => ({ok:true, json:async () => [1]})), [1]);
});
test('old file is revoked', () => {
  const revoked = [];
  const file = new PlateDocument({createObjectURL:() => 'blob:test', revokeObjectURL:value => revoked.push(value)});
  file.replace(new Blob()); file.replace(new Blob()); file.clear();
  assert.deepEqual(revoked, ['blob:test','blob:test']);
  assert.equal(file.url, null);
});

test('explicit parameters and layout response', async () => {
  const payload = {width:100, parameters:[{id:'volume',label:'Объём',value:'16'}]};
  const result = await request('/api/layout', payload, async (_, options) => {
    assert.deepEqual(JSON.parse(options.body), payload);
    return {ok:true,json:async () => ({report:{valid:true}})};
  });
  assert.equal(result.report.valid, true);
});
test('detailed geometry error', async () => {
  await assert.rejects(request('/api/export/pdf', {}, async () => ({ok:false,json:async () => ({detail:{message:'Макет не помещается',report:{valid:false}}})})), error => error.message === 'Макет не помещается' && error.report.valid === false);
});
test('input change invalidates the document and rejects late responses', () => {
  const state = new DraftState(), first = state.revision;
  assert.equal(state.accept(first, {svg:'old'}), true);
  state.change();
  assert.equal(state.result, null);
  assert.equal(state.accept(first, {svg:'late'}), false);
  assert.equal(state.accept(state.revision, {svg:'current'}), true);
});

import {newDraft, recordForm, restoreEdited, choose, selectPair, combined, changeAxis, blockers, changeScope} from '../static/js/drafts.js';

function exampleNode() {
  const fact = (value,field='temperature') => {
    const source={value,field,doc:'first',unit:'Гкал/ч'};
    return {value,source,options:[source],status:'review'};
  };
  const flow = (q,t) => ({
    preferred:true, warnings:[],
    fields:{heat_load:fact(q),temp_supply:fact(t),temp_return:fact('50'),pipe:fact('120×7'),inlet_dn:fact('100')},
  });
  const flows = [flow('3,42','85'),flow('1,2','78')];
  const fields={designation:fact('Проверка'),description:fact('Модуль'),
    length:fact('2600'),width:fact('900'),height:{value:'',status:'missing',options:[]}, ...flows[0].fields};
  return {id:'item',title:'Проверка',selected:'rd',editions:[{id:'rd',scope:[],fields,flows,chosen:0}]};
}
const manual={width:224,phone:'55',website:'localhost',parameters:[{id:'volume',value:'42'}]};
test('Независимые формы, порядок осей и черновые режимы',()=>{
  const a=newDraft(exampleNode(),manual), b=newDraft(exampleNode(),manual);
  assert.equal(a.form.width,224);
  assert.equal(a.form.phone,'55');
  assert.equal(a.form.parameters.length,12);
  assert.ok(!a.form.parameters.some(x=>x.id==='volume'));
  assert.equal(combined(a.fields,'dimensions'),'');
  changeAxis(a,'height','1500');
  assert.equal(combined(a.fields,'dimensions'),'2600 × 900 × 1500');
  assert.equal(combined(b.fields,'dimensions'),'');
  assert.equal(combined({temp_supply:{value:'90:62'},temp_return:{value:'66:37'}},'temperatures'),'90/66 и 62/37');
  assert.equal(combined({temp_supply:{value:'90:62'},temp_return:{value:'66'}},'temperatures'),'');
  assert.ok(blockers(a).length>0);
});
test('Замена пары и повторный анализ не переносят значения поверх ввода и удаления',()=>{
  const d=newDraft(exampleNode(),manual);
  const form=structuredClone(d.form);
  form.parameters.find(r=>r.id==='heat_load').value='Своя';
  form.parameters.splice(form.parameters.findIndex(r=>r.id==='inlet_dn'),1);
  recordForm(d,form);
  selectPair(d,1);
  const reloaded=newDraft(exampleNode(),manual,d);
  assert.equal(reloaded.form.parameters.find(r=>r.id==='heat_load').value,'Своя');
  assert.equal(d.form.parameters.find(r=>r.id==='temperatures').value,'78/50');
  assert.ok(!reloaded.form.parameters.some(r=>r.id==='inlet_dn'));
});
test('Сверка сохраняется, отзыв зависит от источника и границы, откат сохраняет правки',()=>{
  const d=newDraft(exampleNode(),manual);
  choose(d,'heat_load',d.fields.heat_load.source);
  const later=newDraft(exampleNode(),manual,d);
  assert.equal(later.fields.heat_load.status,'confirmed');
  const changed=exampleNode();
  changed.editions[0].flows[0].fields.heat_load.source.doc='replacement';
  assert.equal(newDraft(changed,manual,later).fields.heat_load.status,'review');
  changeScope(later,'Одна ёмкость');
  assert.equal(later.fields.heat_load.value,'');
  const form=structuredClone(later.form);
  form.phone='33';
  form.parameters.reverse();
  form.parameters.push({id:'extra',label:'Новая',value:'текст'});
  recordForm(later,form);
  const restored=restoreEdited(d,later);
  assert.equal(restored.form.phone,'33');
  assert.equal(restored.form.parameters.at(-1).value,'текст');
  assert.equal(restored.fields.heat_load.status,'confirmed');
});

test('Ручной размер переживает смену редакции, фрагмент обновляется вместе с источником',()=>{
  const first=newDraft(exampleNode(),manual);
  changeAxis(first,'length','2710');
  choose(first,'designation',first.fields.designation.source);
  changeScope(first,'Весь узел');
  assert.equal(first.fields.designation.status,'review');
  const other=exampleNode();
  other.selected=other.editions[0].id='other';
  other.editions[0].fields.length.source.doc='other';
  const updated=newDraft(other,manual,first);
  assert.equal(updated.fields.length.value,'2710');
  assert.equal(updated.fields.length.options[0].doc,'other');
  assert.equal(updated.fields.length.source,null);
});
