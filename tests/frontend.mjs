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

import {newDraft, recordForm, restoreEdited, choose, selectPair, combined, changeAxis, blockers, changeScope, manualReview, resolveManual, selectEdition, titles} from '../static/js/drafts.js';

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

function contextNode() {
  const node=exampleNode();
  const ed=node.editions[0];
  ed.scope=['Группа ВАП','Одна ёмкость'];
  for(const [i,flow] of ed.flows.entries()) {
    flow.label='Пара '+i;
    const dn=flow.fields.inlet_dn;
    dn.value=dn.source.value=i?'65':'80';
    for(const f of Object.values(flow.fields)) f.status='auto';
  }
  for(const f of Object.values(ed.fields)) if(f.source) f.status='auto';
  return node;
}
function ready(scope='Группа ВАП') {
  const d=newDraft(contextNode(),manual);
  changeScope(d,scope);
  assert.deepEqual(blockers(d),[]);
  return d;
}
const row=(form,key)=>form.parameters.find(p=>p.id===key);
const entered=(d,key)=>row(d.form,key).value;
function typeValue(d,key,value) {
  const form=structuredClone(d.form);
  row(form,key).value=value;
  recordForm(d,form);
}
function blockedBy(d,key,value,proposal) {
  assert.equal(entered(d,key),value);
  assert.deepEqual(blockers(d),[titles[key]]);
  assert.equal(manualReview(d,key).previous,value);
  assert.equal(manualReview(d,key).proposal,proposal);
}

test('Группа ВАП → одна ёмкость. Нельзя считать групповую нагрузку проверенной',()=>{
  const d=ready();
  typeValue(d,'heat_load','0,731');
  changeScope(d,'Одна ёмкость');
  blockedBy(d,'heat_load','0,731','');
  assert.equal(entered(d,'temperatures'),'');
  assert.equal(entered(d,'inlet_dn'),'');
  resolveManual(d,'heat_load','accept');
  blockedBy(d,'heat_load','0,731','');
  typeValue(d,'heat_load','0,730');
  assert.equal(manualReview(d,'heat_load').previous,'0,731');
  assert.equal(entered(d,'heat_load'),'0,730');
  assert.deepEqual(blockers(d),[titles.heat_load]);
  resolveManual(d,'heat_load','keep');
  assert.equal(entered(d,'heat_load'),'0,731');
  assert.deepEqual(blockers(d),[]);
});

test('Одна ёмкость → группа ВАП. Новое предложение можно принять, прежнее очистить',()=>{
  const d=ready('Одна ёмкость');
  typeValue(d,'heat_load','0,88');
  typeValue(d,'inlet_dn','40');
  changeScope(d,'Группа ВАП');
  assert.deepEqual(blockers(d),[titles.heat_load,titles.inlet_dn]);
  resolveManual(d,'heat_load','accept');
  assert.equal(entered(d,'heat_load'),'3,42');
  blockedBy(d,'inlet_dn','40','80');
  resolveManual(d,'inlet_dn','clear');
  assert.equal(entered(d,'inlet_dn'),'');
  assert.deepEqual(blockers(d),[]);
  selectPair(d,1);
  assert.equal(entered(d,'heat_load'),'1,2');
});

for(const [key,value,proposal] of [
  ['heat_load','9,23','1,2'],['temperatures','90/55','78/50'],['inlet_dn','100','65'],
]) {
  test('Смена подключения требует сверить ручное поле '+key,()=>{
    const d=ready();
    typeValue(d,key,value);
    assert.deepEqual(blockers(d),[]);
    selectPair(d,1);
    blockedBy(d,key,value,proposal);
    if(key!=='temperatures') assert.equal(entered(d,'temperatures'),'78/50');
    resolveManual(d,key,'accept');
    assert.equal(entered(d,key),proposal);
    assert.deepEqual(blockers(d),[]);
    selectPair(d,0);
    assert.deepEqual(blockers(d),[]);
  });
}

test('Ручные габариты зависят от границы, выбор пары на них не влияет',()=>{
  const d=ready();
  typeValue(d,'dimensions','2400 × 900 × 1600');
  selectPair(d,1);
  assert.deepEqual(blockers(d),[]);
  changeScope(d,'Одна ёмкость');
  blockedBy(d,'dimensions','2400 × 900 × 1600','');
  resolveManual(d,'dimensions','keep');
  assert.deepEqual(blockers(d),[]);
  assert.equal(entered(d,'dimensions'),'2400 × 900 × 1600');
});

test('Ручная ось, новая редакция и её предложение проверяются отдельно от ширины шильда',()=>{
  const node=contextNode();
  const ed=structuredClone(node.editions[0]);
  ed.id='changed';
  ed.fields.width.value=ed.fields.width.source.value='1200';
  ed.fields.height={value:'1500',source:{doc:'changed',value:'1500'},options:[],status:'auto'};
  node.editions.push(ed);
  const d=newDraft(node,manual);
  changeScope(d,'Группа ВАП');
  changeAxis(d,'width','880');
  assert.equal(entered(d,'dimensions'),'');
  changeScope(d,'Одна ёмкость');
  assert.deepEqual(blockers(d),[titles.width]);
  resolveManual(d,'width','keep');
  selectEdition(d,'changed');
  changeScope(d,'Одна ёмкость');
  assert.deepEqual(blockers(d),[titles.width]);
  assert.equal(entered(d,'dimensions'),'2600 × 880 × 1500');
  assert.equal(manualReview(d,'width').proposal,'1200');
  resolveManual(d,'width','accept');
  assert.equal(entered(d,'dimensions'),'2600 × 1200 × 1500');
  assert.equal(d.form.width,224);
  assert.deepEqual(blockers(d),[]);
});

test('Тот же источник сохраняет решение, изменение применимого доказательства отзывает его',()=>{
  const d=ready();
  typeValue(d,'heat_load','2,34');
  typeValue(d,'inlet_dn','85');
  const same=contextNode();
  same.editions[0].fields.heat_load.options.push({status:'context',doc:'extra'});
  const next=newDraft(same,manual,d);
  assert.deepEqual(next.form,d.form);
  assert.deepEqual(blockers(next),[]);
  const changed=contextNode();
  changed.editions[0].flows[0].fields.heat_load.source.doc='changed';
  const review=newDraft(changed,manual,next);
  blockedBy(review,'heat_load','2,34','3,42');
  const repeat=newDraft(changed,manual,review);
  blockedBy(repeat,'heat_load','2,34','3,42');
  resolveManual(repeat,'heat_load','keep');
  assert.deepEqual(blockers(newDraft(changed,manual,repeat)),[]);
});

test('Повторная обработка сохраняет выбранную пару, открытый вопрос и последующее решение',()=>{
  const d=ready();
  typeValue(d,'heat_load','2,34');
  selectPair(d,1);
  const repeat=newDraft(contextNode(),manual,d);
  blockedBy(repeat,'heat_load','2,34','1,2');
  assert.equal(entered(repeat,'temperatures'),'78/50');
  resolveManual(repeat,'heat_load','keep');
  selectPair(repeat,1);
  const checked=newDraft(contextNode(),manual,repeat);
  assert.deepEqual(blockers(checked),[]);
  assert.equal(entered(checked,'heat_load'),'2,34');
  assert.equal(entered(checked,'temperatures'),'78/50');
});

test('Откат импорта сохраняет последующий ввод и требует проверки в восстановленной редакции',()=>{
  const d=ready();
  typeValue(d,'heat_load','9,7');
  const other=contextNode();
  other.selected=other.editions[0].id='changed';
  other.editions[0].flows[0].fields.heat_load.source.doc='changed';
  const next=newDraft(other,manual,d);
  changeScope(next,'Группа ВАП');
  blockedBy(next,'heat_load','9,7','3,42');
  const restored=restoreEdited(d,next);
  assert.equal(entered(restored,'heat_load'),'9,7');
  assert.deepEqual(blockers(restored),[]);
  typeValue(next,'heat_load','8,7');
  resolveManual(next,'heat_load','edited');
  assert.deepEqual(blockers(next),[]);
  const back=restoreEdited(d,next);
  blockedBy(back,'heat_load','8,7','3,42');
  resolveManual(back,'heat_load','clear');
  assert.equal(entered(back,'heat_load'),'');
  assert.deepEqual(blockers(back),[]);
});

test('Подписи, порядок, контакты, произвольные строки и ширина сохраняются при смене контекста',()=>{
  const d=ready();
  const form=structuredClone(d.form);
  form.phone='61';
  form.website='другой.рф';
  form.width=237;
  row(form,'heat_load').label='Нагрузка, Гкал/ч';
  row(form,'heat_load').value='2,3';
  row(form,'order').value='Проверка';
  form.parameters.reverse();
  form.parameters.push({id:'extra',label:'Новый',value:'11'});
  const labels=form.parameters.map(r=>[r.id,r.label]);
  recordForm(d,form);
  selectPair(d,1);
  blockedBy(d,'heat_load','2,3','1,2');
  resolveManual(d,'heat_load','accept');
  changeScope(d,'Одна ёмкость');
  assert.deepEqual(blockers(d),[]);
  assert.equal(d.form.phone,'61');
  assert.equal(d.form.website,'другой.рф');
  assert.equal(d.form.width,237);
  assert.equal(entered(d,'order'),'Проверка');
  assert.equal(entered(d,'extra'),'11');
  assert.deepEqual(d.form.parameters.map(r=>[r.id,r.label]),labels);
});

import {position,resize,validate,previewTransfer,transfer,reconcile,syncPosition} from '../static/js/supply.js';
const orderSession=()=>({drafts:new Map(),positions:[],sequence:0,boundary:'',seen:new Set(),data:{positions:[]}});
const product={position:'01',order:'0001',kind:'vap',name:'Ёмкость',designation:'УЧ-01',confirmed:true};
const property=(d,key)=>d.form.parameters.find(p=>p.id===key);
function fillValue(d,key,value){
  const form=structuredClone(d.form);
  form.parameters.find(p=>p.id===key).value=value;
  recordForm(d,form);
}
for (const n of [1,2,6,20]) test('Состав поставки, количество '+n,()=>{
  const s=orderSession(),p=position(s,product);
  assert.ok(resize(s,p,n,manual));
  assert.equal(new Set(p.items).size,n);
  const items=p.items.map(id=>s.drafts.get(id));
  assert.ok(items.every(d=>d.incomplete && !property(d,'serial').value));
  items.forEach((d,i)=>fillValue(d,'serial',String(i+1).padStart(4,'0')));
  validate(s);
  assert.equal(property(items[0],'serial').value,'0001');
  assert.ok(items.every(d=>!d.incomplete && !blockers(d).length));
  if(n>1){
    fillValue(items[1],'serial','0001');validate(s);
    assert.ok(blockers(items[0]).length && blockers(items[1]).length);
    assert.equal(resize(s,p,1,manual),false);
    assert.equal(s.drafts.size,n);
    assert.ok(resize(s,p,1,manual,true));
    assert.deepEqual(blockers(s.drafts.get(p.items[0])),[]);
  }
});

test('Перенос общих свойств только по явному списку и без замены индивидуальных фактов',()=>{
 const s=orderSession(),p=position(s,product);
 resize(s,p,3,manual);
 const [one,two,three]=p.items.map(id=>s.drafts.get(id));
 for (const [k,v]of Object.entries({serial:'005',mass_actual:'5',heat_load:'0,206',coolant:'Вода'}))fillValue(one,k,v);
 fillValue(two,'coolant','Раствор');
 const plan=previewTransfer(s,one,[p.items[1]],['serial','mass_actual','heat_load','coolant']);
 assert.deepEqual(plan.map(t=>t.key),['heat_load']);
 assert.equal(property(two,'heat_load').value,'');
 transfer(s,plan);
 assert.equal(property(two,'heat_load').value,'0,206');
 assert.equal(property(two,'coolant').value,'Раствор');
 assert.equal(property(three,'heat_load').value,'');
 assert.equal(property(two,'mass_actual').value,'');
 const filter=position(s,{...product,kind:'filter'});
 resize(s,filter,1,manual);
 assert.deepEqual(s.drafts.get(filter.items[0]).form.parameters.map(p=>p.id),['order','serial']);
});
test('Конфликт позиций, прежние значения и независимые черновики',()=>{
 const s=orderSession(),p=position(s,{...product,contract:'1',revision:'a'});
 resize(s,p,1,manual);
 const item=p.items[0];
 fillValue(s.drafts.get(item),'inlet_dn','15');
 const next=orderSession();next.data.positions=[{...product,contract:'1',revision:'b',quantity:2}];
 reconcile(next,s,manual);
 const v=next.positions[0];
 assert.equal(v.conflicts.length,1);
 assert.ok(blockers(next.drafts.get(item)).length);
 assert.equal(property(next.drafts.get(item),'inlet_dn').value,'15');
 v.revision='b';v.confirmed=true;syncPosition(next,v,manual);
 assert.ok(blockers(next.drafts.get(item)).includes(titles.inlet_dn));
 assert.deepEqual(blockers(s.drafts.get(item)),[]);
});
test('Для группы блокируется выпуск и копирование общего ввода',()=>{
 const n=exampleNode();
 Object.assign(n.editions[0],{groupOnly:true,scope:['Группа ВАП','Одна ёмкость']});
 const d=newDraft(n,manual);changeScope(d,'Группа ВАП');
 assert.match(blockers(d).join(),/только для сверки/);
 const s=orderSession(),p=position(s,product);resize(s,p,1,manual);
 assert.deepEqual(previewTransfer(s,d,p.items,['temperatures','heat_load','inlet_dn']),[]);
});
test('Порядок связанных режимов при печати',()=>{
 const f={temp_supply:{value:'120:74',modes:[{},{}]},temp_return:{value:'69:41'},heat_load:{value:'12,013:0,206',modes:[{},{}]}};
 assert.equal(combined(f,'temperatures'),'120:74/69:41');
 assert.equal(combined(f,'heat_load'),'12,013:0,206');
});
