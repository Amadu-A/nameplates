/** Позиций может быть меньше или больше, чем узлов. Источники никогда не назначаются по индексу. */
import {axes, blockers, edition, flowKeys, newDraft, recordForm, titles} from './drafts.js';
import {request} from './api.js';
import {zip} from './zip.js';

const row = (draft,key)=>draft.form.parameters.find(v=>v.id===key);
const name = (pos,n)=>[pos.position,pos.name || 'Изделие','№ '+(n+1)].filter(Boolean).join(' · ');
const scoped = ['dimensions','temperatures','heat_load','inlet_dn','coolant','standard','climate_rating'];
const empty = ()=>({value:'',status:'missing',options:[],source:null});
const serial = draft=>row(draft,'serial')?.value.trim() || '';
const blank = ()=>({id:'manual',revision:'Вручную',stamp:'',scope:[],fields:Object.fromEntries(
  [...axes,...flowKeys,'designation','description','coolant'].map(k=>[k,empty()])),flows:[],chosen:null});
const valueOf = (p,id)=>id==='designation'?p.designation:id==='description'?p.name:p.order;
const roots = s=>[...s.drafts.values()].filter(d=>!d.instance);
const stamp = d=>d ? JSON.stringify([d.node.id,d.selected,d.pair,d.scope]) : null;

export function position(session, source={}) {
  const pos={id:'pos-'+(++session.sequence),position:String(session.sequence),name:'',designation:'',quantity:1,
    order:'',kind:'atp',unit:'шт',source:'Ручной ввод',links:[],items:[],confirmed:false,...source};
  session.positions.push(pos);
  return pos;
}

export function syncPosition(s,p,manual) {
  const linked=p.links.map(key=>s.drafts.get(key)).filter(Boolean);
  for (const [i,id] of p.items.entries()) {
    const old=s.drafts.get(id);
    const basis=linked[0];
    const ed=basis && edition(basis);
    // ВАП и грязевик не наследуют параметры общей линии. Договор не подтверждает технику.
    const useRD=ed && !ed.groupOnly && !['vap','filter'].includes(p.kind);
    const copy=useRD ? structuredClone(ed) : blank();
    const scope=JSON.stringify([p.kind==='atp'?s.boundary:'',p.id,p.kind,p.position,p.contract,p.revision,p.quantity,...linked.map(stamp)]);
    copy.scope=[];
    if(useRD) {
      copy.chosen=basis.pair;
      for(const field of [...Object.values(copy.fields),...copy.flows.flatMap(f=>Object.values(f.fields))]) {
        if(field.status==='auto')field.status='review';
      }
    }
    const node={id,title:name(p,i),selected:copy.id,editions:[copy]};
    const d=newDraft(node,manual,old);
    d.instance=p.id;
    d.boundary=scope;
    if(old && old.boundary!==scope) {
      for(const [k,v] of Object.entries(d.fields)) if(v.accepted) {
        v.status='review';
        delete v.accepted;
      }
    }
    if(!old) {
      if(p.kind==='filter') d.form.parameters=d.form.parameters.filter(t=>t.id==='order');
      d.form.parameters.splice(1,0,{id:'serial',label:'Заводской номер',value:p.serials?.[i]||''});
      d.marked=true;
    }
    if(old && !d.edits.serial && row(d,'serial'))row(d,'serial').value=p.serials?.[i]||'';
    for(const k of ['designation','description','order']) {
      const proposed=valueOf(p,k);
      if(d.edits[k] || (!proposed && k!=='order'))continue;
      if(k==='order') {if(row(d,k))row(d,k).value=proposed;}
      else {
        d.form[k]=proposed;
        d.fields[k]={...d.fields[k],value:proposed,status:'confirmed',source:null};
      }
    }
    s.drafts.set(id,d);
  }
  validate(s);
}

export function resize(s,p,count,manual,consent=false) {
  if(!Number.isInteger(count) || count<1 || count>100)return false;
  if(count<p.items.length && !consent)return false;
  for(const id of p.items.splice(count))s.drafts.delete(id);
  while(p.items.length<count)p.items.push('instance-'+(++s.sequence));
  p.quantity=count;
  syncPosition(s,p,manual);
  return true;
}

export function validate(s) {
  for(const p of s.positions) {
    const items=p.items.map(id=>s.drafts.get(id));
    const numbers=items.map(d=>serial(d).toLocaleUpperCase());
    for(const [index,d] of items.entries()) {
      d.issues=[];
      d.incomplete=!numbers[index];
      if(!p.confirmed)d.issues.push('Подтвердите состав поставки');
      if(!row(d,'serial'))d.issues.push('Восстановите строку заводского номера');
      if(numbers[index] && numbers.filter(n=>n===numbers[index]).length>1)d.issues.push('Заводской номер повторяется');
      if(p.links.some(id=>!edition(s.drafts.get(id))))d.issues.push('Уточните редакцию связанной РД');
    }
  }
}

export function reconcile(s,prior,manual) {
  s.boundary=prior.boundary;
  s.sequence=prior.sequence;
  s.positions=structuredClone(prior.positions);
  s.seen=structuredClone(prior.seen);
  for(const p of s.positions) {
    for(const id of p.items)s.drafts.set(id,structuredClone(prior.drafts.get(id)));
  }
  for(const q of s.data.positions||[]) {
    const identity=JSON.stringify([q.document,q.table,q.row,q.position,q.page,q.contract,q.revision]);
    if(s.seen.has(identity))continue;
    s.seen.add(identity);
    const match=s.positions.find(p=>p.position===q.position && p.order===q.order && p.contract===q.contract);
    if(match) {
      if(['quantity','designation','name','revision','kind','serials'].some(k=>JSON.stringify(match[k])!==JSON.stringify(q[k]))) {
        match.confirmed=false;
        (match.conflicts??=[]).push(q);
      }
    } else position(s,q);
  }
  for(const p of s.positions) {
    const changed=p.links.some(id=>!s.drafts.has(id)||stamp(prior.drafts.get(id))!==stamp(s.drafts.get(id)));
    if(changed) {p.confirmed=false;p.warning='Изменилась редакция или подключение. Сверьте привязку.';}
    syncPosition(s,p,manual);
  }
}

export function previewTransfer(s,from,targets,fields) {
  const changes=[];
  for(const id of targets) {
    const d=s.drafts.get(id);
    if(!d?.instance || from===d)continue;
    for(const key of fields) {
      const item=row(from,key);
      const target=row(d,key);
      if(blockers(from).includes(titles[key])||!scoped.includes(key)||!item?.value || !target || d.edits[key] ||
         key==='dimensions' && axes.some(a=>d.edits['axis:'+a]) ||
         item.label!==target.label || target.value===item.value)continue;
      if(from.node.editions.some(e=>e.groupOnly) && ['heat_load','inlet_dn','dimensions','temperatures'].includes(key)) continue;
      changes.push({id,key,before:target.value,value:item.value,label:item.label,source:stamp(from)});
    }
  }
  return changes;
}
export function transfer(s,changes) {
  for(const edit of changes) {
    const d=s.drafts.get(edit.id);
    if(!d || d.edits[edit.key] || !scoped.includes(edit.key) || row(d,edit.key)?.value!==edit.before)continue;
    const updated=structuredClone(d.form);
    updated.parameters.find(t=>t.id===edit.key).value=edit.value;
    recordForm(d,updated);
    (d.transfers??=[]).push(edit);
  }
}

export async function archive(drafts,format) {
  const entries=[], report=[];
  for(const [index,d] of structuredClone(drafts).entries()) {
    const message=d.node.title;
    try {
      const issues=blockers(d);
      if(issues.length)throw Error(issues.join(', '));
      const info=await request('/api/layout',d.form);
      if(info.report.requires_approval)throw Error("Подтвердите замену символов при одиночной выгрузке");
      if(!info.svg||!info.report.valid)throw Error('Макет не помещается');
      const data=format==='svg'?new TextEncoder().encode(info.svg):
        new Uint8Array(await (await request('/api/export/'+format,d.form)).arrayBuffer());
      if(!data.length)throw Error('Пустой результат');
      const serialPart=serial(d).replace(/[^а-яА-ЯёЁa-zA-Z0-9_-]/g,'_').slice(0,40);
      const file='DRAFT_'+String(index+1).padStart(3,'0')+'_'+(serialPart||'без-номера')+'_'+info.filename+'.'+format;
      entries.push([file,data]);
      report.push(message+' → '+file+(d.incomplete?' · нет заводского номера':'')+(info.report.requires_approval?' · проверьте замену символов':''));
    } catch(e) {report.push(message+' · не включено · '+e.message);}
  }
  const bytes=new TextEncoder().encode('Черновики для проверки\n'+report.join('\n'));
  return {blob:entries.length?zip([...entries,['Состав.txt',bytes]]):null,report};
}

export function supplyPanel(host,s,ui) {
  const {el,button,select,show,manual,save,docFor}=ui;
  const refresh=(id=s.active)=>{s.open=true;show(s.drafts.has(id)?id:null);};
  const items=()=>s.positions.flatMap(q=>q.items.map(id=>s.drafts.get(id)));
  const check=(text,on,fn)=>{
    const label=el('label'), box=el('input');
    box.type='checkbox';box.checked=on;box.onchange=()=>fn(box.checked);
    label.append(box,' '+text);return label;
  };
  host.replaceChildren();
  const details=el('details',null,'supply');
  details.open=!!s.open;
  details.ontoggle=()=>{if(details.isConnected)s.open=details.open;};
  details.append(el('summary','Состав поставки · позиций '+s.positions.length+' · экземпляров '+items().length));
  const options=roots(s);
  details.append(el('small','Сверьте с действующей спецификацией договора. Узел РД не определяет количество изделий.'),
    select('Граница АТП',['Одно изделие','Отдельные блоки'].map(v=>[v,v]),s.boundary,v=>{
      s.boundary=v;
      for(const p of s.positions.filter(p=>p.kind==='atp')){p.confirmed=false;syncPosition(s,p,manual);}
      refresh();
    },'Определите состав АТП'));
  details.append(button('＋ Добавить позицию',()=>{s.openPos=position(s).id;refresh();}));
  if(s.conflict)details.append(el('p',s.conflict,'notice'));
  for(const p of s.positions) {
    const wrap=el('details');
    wrap.open=s.openPos===p.id;
    wrap.ontoggle=()=>{if(wrap.isConnected && wrap.open)s.openPos=p.id;};
    const issue=msg=>wrap.append(el('p',msg,'notice'));
    wrap.append(el('summary',p.position+' · '+(p.name||'Новая позиция')+' × '+p.quantity+' '+p.unit+(p.confirmed?' ✓':' · проверить')),
      el('small',[p.source,docFor(p.document)?.names[0],p.contract,p.revision,p.page&&'стр. '+p.page,p.table&&'таблица '+p.table,p.row&&'строка '+p.row,p.raw].filter(Boolean).join(' · ')));
    if(p.warning)issue(p.warning);
    for(const alt of p.conflicts||[]) {
      issue('Другая запись · '+[alt.name,alt.designation,alt.quantity+' '+alt.unit,alt.revision,alt.serials?.length&&'№ '+alt.serials.join(', '),docFor(alt.document)?.names[0]].filter(Boolean).join(' · '));
      wrap.append(button('Использовать эту запись',()=>{
        if(alt.quantity<p.items.length && !confirm('Сократить количество с удалением последних карточек и их правок?'))return;
        Object.assign(p,alt,{confirmed:false,conflicts:[]});
        resize(s,p,p.quantity,manual,true);refresh();
      }));
    }
    const grid=el('div',null,'supply__grid');
    for(const [key,label] of Object.entries({order:'Заказ',position:'Позиция',name:'Наименование',designation:'Обозначение',quantity:'Количество'})) {
      const field=el('label',label),input=el('input');
      input.className='plate-form__input';input.value=p[key]||'';input.maxLength=200;
      if(key==='quantity'){input.type='number';input.min=1;input.max=100;}
      input.oninput=()=>{p.confirmed=false;validate(s);ui.invalidate();};
      input.onchange=()=>{
        if(key==='quantity') {
          const n=input.valueAsNumber;
          if(!Number.isInteger(n)||n<1||n>100){input.value=p.quantity;issue('Укажите от 1 до 100.');return;}
          if(n<p.items.length && !confirm('Будут удалены последние карточки, включая номера и правки. Продолжить?')){input.value=p.quantity;return;}
          if(p.items.length)resize(s,p,n,manual,true);
          p.quantity=n;
        } else {p[key]=input.value.trim(); return;}
        p.confirmed=false;
        syncPosition(s,p,manual);refresh();
      };
      field.append(input);grid.append(field);
    }
    const typePicker=select('Вид изделия',[['atp','АТП'],['vap','Ёмкость ВАП'],['filter','Грязевик'],['other','Другое изделие']],p.kind,v=>{
      p.kind=v;p.confirmed=false;refresh();
    });
    typePicker.disabled=!!p.items.length;
    if(p.items.length)typePicker.title='Для другого вида добавьте новую позицию';
    grid.append(typePicker);
    wrap.append(grid);
    if(options.length)wrap.append(el('p','Привязка РД. Первый выбранный узел — основной, остальные для сверки.'));
    for(const d of options) {
      wrap.append(check([d.node.title,edition(d)?.stamp,edition(d)?.revision,docFor(d.selected)?.names[0]].filter(Boolean).join(' · '),p.links.includes(d.node.id),on=>{
        p.links=on?[...p.links,d.node.id]:p.links.filter(x=>x!==d.node.id);
        p.confirmed=false;syncPosition(s,p,manual);refresh();
      }));
    }
    if(p.links.length>1)wrap.append(select('Основной узел',p.links.map(id=>[id,s.drafts.get(id)?.node.title]),p.links[0],id=>{
      p.links=[id,...p.links.filter(x=>x!==id)];p.confirmed=false;syncPosition(s,p,manual);refresh();
    }));
    const actions=el('div',null,'documents__actions');
    actions.append(button(p.items.length?'Подтвердить позицию':'Создать карточки',()=>{
      if(!p.name || !p.position)return issue('Укажите наименование и позицию.');
      if(p.kind==='atp' && !s.boundary)return issue('Выберите границу АТП.');
      if(p.kind==='atp' && s.boundary==='Одно изделие' && (p.quantity!==1 || s.positions.some(q=>q!==p && q.confirmed && q.kind==='atp')))return issue('Для единого АТП нужна одна позиция с одним экземпляром.');
      if(p.links.some(id=>!edition(s.drafts.get(id))))return issue('Сначала выберите редакцию РД.');
      if(p.conflicts?.length&&!confirm('Оставить текущую запись после сверки с другой редакцией?'))return;
      p.conflicts=[];p.warning='';p.confirmed=true;
      resize(s,p,p.quantity,manual,true);
      refresh(p.items.includes(s.active)?s.active:p.items[0]);
    },'button'),button('Удалить позицию',()=>{
      if(!confirm('Удалить позицию и все её карточки с правками?'))return;
      s.positions=s.positions.filter(q=>q!==p);
      p.items.forEach(id=>s.drafts.delete(id));refresh();
    }));
    wrap.append(actions);
    for(const id of p.items) {
      const d=s.drafts.get(id);
      const box=el('div',null,'documents__actions');
      box.append(check('Включить',d.marked,v=>{d.marked=v;}),button((id===s.active?'✓ ':'')+d.node.title+' · '+(serial(d)||'нет номера'),()=>refresh(id)));
      if(d.issues.length)box.append(el('small',d.issues.join(' · '),'notice'));
      wrap.append(box);
    }
    if(p.items.some(id=>!row(s.drafts.get(id),'serial')))wrap.append(button('Восстановить строку номера',()=>{
      for(const id of p.items) {
        const d=s.drafts.get(id);
        if(!row(d,'serial'))d.form.parameters.unshift({id:'serial',label:'Заводской номер',value:''});
      }
      validate(s);refresh();
    }));
    details.append(wrap);
  }
  if(items().length) {
    details.append(check('Отметить все',items().every(d=>d.marked),v=>{items().forEach(d=>d.marked=v);refresh();}));
    const from=s.drafts.get(s.active);
    const chosen=()=>items().filter(d=>d.marked);
    if(from) {
      const common=el('details'),result=el('div'),fields=new Set();
      common.append(el('summary','Общие характеристики с текущей карточки'));
      for(const k of scoped) {
        const r=row(from,k);
        if(r?.value && !blockers(from).includes(titles[k]) && !(edition(from)?.groupOnly && !['coolant','standard','climate_rating'].includes(k)))
          common.append(check(r.label+' · '+r.value,false,v=>{v?fields.add(k):fields.delete(k);result.replaceChildren();}));
      }
      common.append(button('Показать перенос',()=>{
        const plan=()=>previewTransfer(s,from,chosen().map(d=>d.node.id),fields);
        const changes=plan();
        result.replaceChildren(el('p','Изменений '+changes.length+'. Ручные и индивидуальные данные исключены.'));
        for(const c of changes)result.append(el('p',s.drafts.get(c.id).node.title+' · '+c.label+' · '+(c.before||'—')+' → '+c.value));
        if(changes.length)result.append(button('Подтвердить применимость и перенести',()=>{
          if(JSON.stringify(plan())!==JSON.stringify(changes)){result.replaceChildren(el('p','Выбор изменился. Повторите проверку.'));return;}
          transfer(s,changes);refresh();
        },'button'));
      }),result);details.append(common);
    }
    const fmt=select('Формат архива',['svg','pdf','dxf'].map(k=>[k,k.toUpperCase()]),'svg',()=>{});
    const message=el('div');
    const download=button('Скачать отмеченные шильды ZIP',async()=>{
      download.disabled=true;message.replaceChildren(el('p','Проверяем карточки…'));
      const jobs=chosen(),snapshot=JSON.stringify(jobs);
      try {
        const {blob,report}=await archive(jobs,fmt.value);
        if(!details.isConnected || snapshot!==JSON.stringify(chosen()))return;
        message.replaceChildren(...(report.length?report:['Отметьте экземпляры.']).map(x=>el('p',x)));
        if(blob)save(blob,'DRAFT_nameplates.zip');
      } catch(e) {message.replaceChildren(el('p',e.message));}
      finally {download.disabled=false;}
    },'button');
    details.append(fmt,download,message);
  }
  host.append(details);
}
