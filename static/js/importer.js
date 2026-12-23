/** Загрузка, переключение черновиков и проверка источников в правой колонке. */
import {axes, blockers, changeAxis, changeScope, choose, edition, group, manualReview, needs, newDraft,
  parts, recordForm, resolveManual, restoreEdited, selectEdition, selectPair, titles} from './drafts.js';

import {supplyPanel, reconcile, syncPosition, validate} from './supply.js';
const hook = key => document.querySelector(`[data-${key}]`);
const el = (tag,text,cls) => {
  const item=document.createElement(tag);
  if(text!=null) item.textContent=text;
  if(cls) item.className=cls;
  return item;
};
function button(text,run,cls='button button--plain') {
  const b=el('button',text,cls);
  b.type='button';
  b.addEventListener('click',run);
  return b;
}
function select(title,options,value,run,hint) {
  const input=el('select');
  input.setAttribute('aria-label',title);
  if(hint) input.add(new Option(hint,''));
  for(const [id,caption,disabled] of options) {
    const opt=new Option(caption,id);
    opt.disabled=!!disabled;
    input.add(opt);
  }
  input.value=value ?? '';
  input.onchange=()=>run(input.value);
  if(hint && !input.value) input.classList.add('needs-check');
  return input;
}
const pause = ms => new Promise(resolve=>setTimeout(resolve,ms));
async function api(job,path='',options={}) {
  const url='/api/imports'+(job ? '/'+job.id : '')+path;
  const response=await fetch(url,{...options,headers:{
    ...(job && {'X-Import-Key':job.token}),...options.headers
  }});
  if(!response.ok) {
    const data=await response.json().catch(()=>({}));
    throw new Error(typeof data.detail==='string' ? data.detail : 'Ошибка обработки документов.');
  }
  return response;
}
const dispose = job => { if(job) api(job,'',{method:'DELETE',keepalive:true}).catch(()=>{}); };
// Вложенные папки передают только признак выдачи. Пути клиента остаются в браузере.
const withheld = new WeakSet();
async function dropped(items, files) {
  const entries = items.map(i => i.webkitGetAsEntry?.());
  if (!entries.some(e => e?.isDirectory)) return files;
  const docs = [];
  async function visit(entry, excluded, depth) {
    if (!entry || depth>16 || docs.length>=48) throw new Error('Проверьте папку. До 48 файлов в комплекте.');
    excluded ||= /не\s*выдан/i.test(entry.name);
    if (entry.isFile) {
      const file=await new Promise((ok,fail)=>entry.file(ok,fail));
      if(excluded) withheld.add(file);
      docs.push(file);
      return;
    }
    const reader=entry.createReader();
    for (;;) {
      const batch=await new Promise((ok,fail)=>reader.readEntries(ok,fail));
      if(!batch.length) return;
      for(const child of batch) await visit(child,excluded,depth+1);
    }
  }
  for(const entry of entries) await visit(entry,false,0);
  return docs;
}

const stage = () => ({positions:[],seen:new Set(),sequence:0,boundary:'',files:[],drafts:new Map(),active:null,data:null,job:null});

export function importer(editor) {
  const transfer=hook('transfer'), panel=hook('project'), proof=hook('proof'), picker=hook('files');
  let session=stage(), previous, reverted, manual, processing, failed, ready=false;
  let focus=null, imageURL, imageRequest;
  const current=()=>session.drafts.get(session.active);
  const documents=()=>session.data?.documents || [];
  const docFor=id=>documents().find(d=>d.id===id);
  const saveForm=()=>{
    if(!ready) return;
    if(current()) recordForm(current(),editor.read());
    else manual=editor.read();
  };
  function closeDetail() {
    imageRequest?.abort();
    if(imageURL) URL.revokeObjectURL(imageURL);
    imageURL=null;
    proof.replaceChildren();
    focus=null;
  }
  function show(id,refresh=true) {
    if(!manual && ready)manual=editor.read();
    for(const pos of session.positions)if(pos.links.includes(id) && pos.items.length) {
      const d=session.drafts.get(pos.items[0]);
      const old=d.boundary;
      syncPosition(session,pos,manual);
      if(old!==session.drafts.get(pos.items[0]).boundary)pos.confirmed=false;
    }
    validate(session);
    const scroll=hook('parameters').scrollTop;
    const same=id===session.active;
    closeDetail();
    session.active=id;
    if(refresh) editor.show(current()?.form || manual);
    hook('parameters').scrollTop=same ? scroll : 0;
    render();
  }
  function navigate(id) {
    saveForm();
    if(processing) processing.stay=true;
    show(id);
  }
  function render() {
    hook('upload').disabled=hook('more').disabled=!ready || !!processing;
    hook('drop').hidden=!!session.data || !!processing;
    hook('more').hidden=!session.data;
    hook('back').hidden=!session.data && !session.positions.length;
    hook('manual').disabled=!current();
    hook('undo').disabled=!previous || !!processing;
    panel.replaceChildren();
    validate(session);
    hook('supply').inert=!ready || !!processing;
    supplyPanel(hook('supply'),session,{el,button,select,show,manual:manual||(ready?editor.read():{}),docFor,save:editor.save,invalidate:editor.invalidate});
    if(!session.data && !session.positions.length) return;
    const docs=documents(), errors=docs.filter(d=>d.error);
    const list=el('details');
    list.append(el('summary',`Файлов — ${session.files.length} · Найдено узлов — ${session.data?.nodes.length||0}`));
    const ul=el('ul');
    for (const doc of docs) ul.append(el('li',doc.names.join(', ')+' · '+(doc.error ||
      [doc.role,doc.stamp,doc.revision!==doc.role && doc.revision,doc.raster?.length && 'Схема без текста, проверьте вручную'].filter(Boolean).join(' · '))));
    list.append(ul);
    panel.append(list);
    if(errors.length) {
      panel.append(el('p',`Пропущено документов — ${errors.length}. Подробности в списке файлов.`,'notice'),
        button('Повторить разбор',()=>submit(session.files)));
      if(!session.drafts.size) list.open=true;
    }
    if(!session.drafts.size) {
      if(!session.positions.length)panel.append(el('p','Применимая РД со штампом не найдена. Добавьте цифровой PDF с общими данными или продолжите вручную.','notice'));
      return;
    }
    panel.append(select('Изделие', [...session.drafts.values()].map(d=>[d.node.id,d.node.title]),
      session.active,value=>navigate(value||null),'Выберите изделие'));
    const d=current();
    if(!d) return;
    const ed=edition(d);
    if(d.instance)panel.append(el('p',d.issues.length ? d.issues.join(' · ') : d.incomplete?'Черновик · нет заводского номера':'Индивидуальный черновик','notice'));
    if(!d.instance && (d.node.editions.length>1 || !d.node.selected)) {
      panel.append(select('Редакция',d.node.editions.map(e=>[e.id,
        [e.stamp,e.revision,docFor(e.id).names[0]].join(' · '),e.withheld]),d.selected,
        id=>{d.explicit=!!id; selectEdition(d,id||null);show(session.active);},'Выберите редакцию'));
    }
    if(!ed) {
      panel.append(el('p','Проверьте редакцию и статус выдачи. Не выданные комплекты исключены.','notice'));
      return;
    }
    const changes=docFor(ed.id)?.changes || [];
    if(changes.length) {
      const info=el('details');
      info.append(el('summary',ed.stamp+' · '+ed.revision));
      for(const change of changes) info.append(el('p','Разрешение, стр. '+change.page+' PDF · '+change.changes));
      panel.append(info);
    }
    if(ed.scope.length) panel.append(select('Граница изделия', ed.scope.map(s=>[s,s]), d.scope,
      label=>{changeScope(d,label);show(session.active);},'Уточните границу изделия'));
    const controls=el('div','', 'documents__actions');
    if(d.scope==='Одна ёмкость') panel.append(el('p','На схеме показан общий ввод группы. Подтвердите параметры одной ёмкости вручную.','notice'));
    else if(ed.flows.length) controls.append(button(d.pair==null ? 'Выбрать подключение' : 'Подключение · '+ed.flows[d.pair].label,
      ()=>detail('connection')));
    if(d.fields.pipe?.options.length) controls.append(button('Труба '+d.fields.pipe.value,()=>detail('pipe')));
    panel.append(controls);
    if(ed.scope.length && !d.scope) {
      panel.append(el('small','Уточните состав поставки перед выгрузкой.'));
    }
    if(!ed.flows.length && !d.instance) panel.append(el('p','Пара линий не установлена. Проверьте схему и заполните вручную.','notice'));
    if(ed.groupOnly)panel.append(el('p','Группа ВАП служит для сверки. Заводские номера указываются отдельно в составе поставки.','notice'));
    for(const mode of d.fields.heat_load?.modes || []) {
      const t=mode.sources;
      panel.append(el('p',mode.label+' · '+t.heat_load.value+' '+t.heat_load.unit+' · '+t.temp_supply.value+'/'+t.temp_return.value+' °C · стр. '+t.heat_load.page));
    }
    if(!focus) {
      const manualKey=['designation','description',...d.form.parameters.map(row=>row.id)]
        .flatMap(key=>d.edits[key] ? [key] : parts(key)).find(key=>manualReview(d,key));
      if(manualKey) {
        const card=el('div',null,'review review--check');
        reviewManual(card,manualKey,true);
        proof.replaceChildren(card);
        return;
      }
      const first=['heat_load','inlet_dn','temperatures','dimensions','designation','description','coolant'].find(key=>
        parts(key).some(k=>needs(d,k)) && (key in d.form || d.form.parameters.some(t=>t.id===key)));
      if(first) quick(first);
    }
  }

  function progress(task,text,n,total) {
    if(task!==processing) return;
    const bar=el('progress');
    bar.max=Math.max(total,1);
    bar.value=n;
    const files=el('details');
    files.open=transfer.querySelector('details')?.open ?? true;
    const names=el('ul');
    for(const f of task.files) names.append(el('li',f.name));
    files.append(el('summary',text),names);
    transfer.replaceChildren(files,bar,button('Отменить разбор',()=>cancel(true)));
  }
  function cancel(announce=false) {
    const task=processing;
    if(!task)return;
    processing=null;
    task.controller.abort();
    dispose(task.job);
    if(announce) error('Загрузка отменена.',task.files);
    render();
  }
  function error(message,files) {
    failed=files;
    transfer.replaceChildren(el('p',message,'notice'),button('Повторить',()=>submit(failed)));
  }
  async function submit(files) {
    if(!ready || processing || !files.length) return;
    if(files.length>48 || files.some(f=>f.size>32*1024**2) || files.reduce((total,f)=>total+f.size,0)>128*1024**2) {
      transfer.replaceChildren(el('p','Выберите до 48 файлов по 32 МБ, не более 128 МБ на комплект.','notice'));
      return;
    }
    saveForm();
    const task={files,controller:new AbortController(),stay:false};
    processing=task;
    render();
    const options={signal:AbortSignal.any([task.controller.signal,AbortSignal.timeout(420000)])};
    try {
      progress(task,'Загружаем файлы…',0,1);
      const manifest=files.map(f=>({name:f.name,size:f.size,withheld:withheld.has(f) || /не\s*выдан/i.test(f.webkitRelativePath || f.name)}));
      task.job=await (await api(null,'',{...options,method:'POST',body:JSON.stringify({files:manifest})})).json();
      if(task!==processing){dispose(task.job);return;}
      await api(task.job,'',{...options,method:'PUT',body:new Blob(files)});
      while(processing===task) {
        const status=await (await api(task.job,'',options)).json();
        if(processing!==task) return;
        if(status.state==='error') throw new Error(status.error);
        if(status.state==='done') {
          saveForm();
          const next=stage();
          next.files=files;
          next.job=task.job;
          next.data=status.result;
          for(const node of next.data.nodes) next.drafts.set(node.id,newDraft(node,manual,session.drafts.get(node.id)));
          reconcile(next,session,manual);
          const active=next.drafts.has(session.active) ? session.active :
            (!task.stay && !session.drafts.size && next.drafts.size===1 ? next.drafts.keys().next().value : null);
          dispose(reverted?.job);
          reverted=null;
          dispose(previous?.job);
          previous=session;
          session=next;
          processing=failed=null;
          transfer.replaceChildren();
          show(active,!!active || !!previous.active);
          return;
        }
        progress(task,`Разбор документов · ${status.done} из ${status.count}`,status.done,status.count);
        await pause(450);
      }
    } catch(e) {
      if(processing!==task)return;
      processing=null;
      dispose(task.job);
      error(e.name==='Error'?e.message:'Не удалось загрузить документы. Проверьте соединение.',files);
      render();
    }
  }

  function undo() {
    if(!previous || processing)return;
    saveForm();
    const after=session;
    session=previous;
    previous=null;
    for(const [id,d]of session.drafts) if(after.drafts.has(id)) session.drafts.set(id,restoreEdited(d,after.drafts.get(id)));
    transfer.replaceChildren();
    const extras=[...after.drafts.values()].filter(d=>!session.drafts.has(d.node.id) && d.version>0);
    if(extras.length) {
      // Новые карточки не могут быть слиты с исходным ручным шильдом.
      const copies=extras.map(d=>structuredClone(d.form));
      reverted=after;
      transfer.append(el('p','Заполнение отменено. Рабочие копии с правками сохранены в этой вкладке.'),
        button('Вернуть черновики с правками',()=>{
          if(processing || !reverted)return;
          saveForm();
          previous=session;
          session=reverted;
          reverted=null;
          transfer.replaceChildren();
          show(session.active);
        }));
      copies.forEach(form=>transfer.append(button('Сохранить правки · '+form.designation,()=>editor.copy(form))));
    }
    if(!extras.length) dispose(after.job);
    show(session.active);
  }

  function confirm(keys) {
    const d=current();
    for(const k of keys) {
      const field=d.fields[k];
      if(field?.source && needs(d,k)) choose(d,k,field.source);
    }
    show(session.active);
  }

  function reviewManual(card,key,compact=false) {
    const d=current();
    const check=manualReview(d,key);
    card.classList.add('review--check');
    const caption=axes.includes(key) ? titles[key]+', мм' : check.label || titles[key];
    card.append(el('strong',caption+' · изменились условия'),
      el('p','Ранее введено вручную'),el('b',check.previous));
    const changed=check.current.trim() && check.current!==check.previous;
    if(changed) card.append(el('p','Сейчас в форме'),el('b',check.current));
    if(check.proposal) {
      card.append(el('p','Новое предложение'),el('b',[check.proposal,check.unit].filter(Boolean).join(' ')));
    } else card.append(el('p','Однозначного предложения нет. Проверьте применимость значения.'));
    const actions=el('div',null,'documents__actions');
    const action=(title,decision)=>{
      const b=button(title,()=>{
        resolveManual(d,key,decision);
        show(d.node.id);
      });
      b.dataset.resolve=decision;
      actions.append(b);
    };
    action('Оставить прежнее','keep');
    if(changed) action('Подтвердить ввод','edited');
    if(check.proposal) action('Принять предложение','accept');
    action('Очистить поле','clear');
    card.append(actions);
    if(compact && parts(key).some(k=>d.fields[k]?.options.length)) {
      card.append(button('Сверить источник',()=>detail(group(key),axes.includes(key)?key:null)));
    }
  }

  function quick(key) {
    const d=current();
    const keys=parts(key).filter(k=>needs(d,k));
    const cell=d.fields[keys[0]];
    const s=cell.source;
    const card=el('div',null,'review review--check');
    const caption=axes.includes(keys[0]) ? titles[keys[0]]+' · проверить' : key==='heat_load' && s?.regimes.length>1 ? 'Тепловая нагрузка · два режима' : titles[key]+' · проверить';
    card.append(el('strong',caption));
    card.append(el('p',!s && cell.options[0]?.role==='Подача ГВС, выход' ? cell.options[0].reason : s ? [docFor(s.doc).role,s.page && 'стр. '+s.page+' PDF',s.reason].filter(Boolean).join(' · ') :
      'Есть разные варианты. Сверьте источник или заполните поле вручную.'));
    if(s) card.append(el('b',keys.map(k=>d.fields[k].value).filter(Boolean).join(' × ').replaceAll(':',' и ')+' '+s.unit));
    const actions=el('div',null,'documents__actions');
    actions.append(button(s?.page ? 'Открыть фрагмент' : 'Выбрать значение',()=>detail(key)));
    if((key!=='dimensions' || keys.length===1) && keys.every(k=>d.fields[k].source)) actions.append(button('Подтвердить',()=>confirm(keys),'button'));
    card.append(actions);
    proof.replaceChildren(card);
  }

  async function image(card,s,full=false,i=0) {
    imageRequest?.abort();
    if(imageURL) URL.revokeObjectURL(imageURL);
    const req=new AbortController();
    imageRequest=req;
    card.replaceChildren(el('p','Загружаем фрагмент…'));
    try {
      const response=await api(session.job,'/fragment',{method:'POST',headers:{'Content-Type':'application/json'},
        signal:req.signal,body:JSON.stringify({doc:s.doc,n:s.page,box:s.boxes[i],full,traces:[s.dimension_line,...(s.extensions||[])].filter(Boolean)})});
      const blob=await response.blob();
      if(req.signal.aborted || !card.isConnected) return;
      imageURL=URL.createObjectURL(blob);
      const figure=el('figure'), img=el('img');
      img.alt=s.raw;
      img.src=imageURL;
      figure.append(img);
      const zoom=button('Увеличить',()=>{zoom.textContent=figure.classList.toggle('large')?'Уменьшить':'Увеличить';});
      const toolbar=el('div',null,'documents__actions');
      toolbar.append(button(full?'К фрагменту':'Открыть лист целиком',()=>image(card,s,!full,i)),zoom);
      if(s.boxes.length>1) toolbar.append(button(s.marks?'Другая отметка':'Другой режим',()=>image(card,s,full,(i+1)%s.boxes.length)));
      card.replaceChildren(figure,toolbar);
      await img.decode();
      if (!req.signal.aborted && window.innerWidth>720) {
        const pane=card.closest('.editor__result');
        pane.scrollTop+=card.closest('.review').getBoundingClientRect().top-pane.getBoundingClientRect().top-15;
      }
    } catch(e) {
      if(!req.signal.aborted)card.replaceChildren(el('p',e.message,'notice'));
    }
  }

  function evidence(card,s) {
    const doc=docFor(s.doc);
    const sheet=s.page && doc.pages[s.page-1];
    const changed=sheet?.modified ? ' · лист в перечне изменений' : '';
    const where=s.page ? 'Страница PDF '+s.page+' · лист по штампу '+(s.sheet || 'не определён')+changed : 'Абзац или ячейка '+s.paragraph;
    card.append(el('p',[doc.names.join(', '),doc.stamp,s.revision,where].filter(Boolean).join(' · ')),
      el('b',s.raw),el('p',s.reason));
    if(s.extensions) {
      card.append(el('small','Вид '+s.view+' · '+titles[s.field]+'. Красный — размер, синий — найденные выносные линии ('+s.extensions.filter(Boolean).length+' из 2). Совпадающие проекции: '+s.projections.join(', ')+'.'));
      const lines=[s.boxes[0],s.dimension_line,...s.extensions].filter(Boolean);
      s={...s,boxes:[[0,1,2,3].map(i=>Math[i<2?'min':'max'](...lines.map(b=>b[i])))]};
    }
    if(s.marks) {
      s={...s,boxes:[...s.boxes,...s.marks]};
    }
    if(s.page && s.boxes.length) {
      const pic=el('div');
      card.append(pic);
      image(pic,s);
    }
  }
  function detail(key,part,index) {
    closeDetail();
    const d=current();
    const ed=edition(d);
    if(!ed)return;
    focus=key;
    const card=el('section',null,'review');
    const top=el('div',null,'editor__heading');
    top.append(el('strong',titles[key] || 'Подключение'),button('Закрыть',()=>{closeDetail();render();}));
    card.append(top);
    proof.append(card);
    if(key==='connection') {
      const idx=index ?? d.pair ?? 0;
      const f=ed.flows[idx];
      card.append(select('Пара линий',ed.flows.map((flow,i)=>[i,flow.label+' · стр. '+flow.page]),idx,val=>detail(key,0,+val)));
      const v=f.fields;
      const tubes=f.pipes?.filter(Boolean).join(' / ') || v.pipe.value;
      const labels=f.lines?.join(' / ') || 'Т1 / Т2';
      const showPair=el('div');
      const target=f.proofs[part || 0];
      card.append(el('p',`Q ${v.heat_load.value || 'нет подписи'} ${v.heat_load.source?.unit || ''} · ${labels} ${v.temp_supply.value || '?'} / ${v.temp_return.value || '?'} °C · ${tubes || '?'} мм · DN ${v.inlet_dn.value || '?'}`),
        el('p',[f.role==='downstream' && 'Другое подключение, проверьте границу.',...f.warnings].filter(Boolean).join('. '),'notice'),
        button('Подача',()=>detail(key,0,idx)),button('Обратка',()=>detail(key,1,idx)),showPair);
      evidence(showPair,target);
      card.append(button('Выбрать пару',()=>{
        selectPair(d,idx);
        show(d.node.id);
      },'button'));
    } else {
      const keys=parts(key);
      const k=part || keys.find(q=>manualReview(d,q)) || keys.find(q=>needs(d,q)) || keys[0];
      const reviewKey=manualReview(d,key) ? key : manualReview(d,k) ? k : null;
      if(reviewKey) reviewManual(card,reviewKey);
      if(keys.length>1) card.append(select('Компонент',keys.map(id=>[id,titles[id]]),k,val=>detail(key,val)));
      const cell=d.fields[k];
      const opts=cell?.options || [];
      if(opts.length) {
        const idx=index ?? Math.max(0,opts.findIndex(v=>JSON.stringify(v)===JSON.stringify(cell.source)));
        const s=opts[idx];
        if(opts.length>1) card.append(select('Вариант значения',opts.map((v,i)=>[i,
          `${v.value || 'Уточнить'} ${v.unit} · ${docFor(v.doc).role} · ${v.raw}${v.status==='context'?' · для сверки':''}`]),idx,val=>detail(key,k,+val)));
        evidence(card,s);
        if(!reviewKey && s.status!=='context' && !d.edits[key] && !d.edits['axis:'+k] && key!=='pipe') {
          card.append(button(s.role==='Подача ГВС, выход' ? 'Сверено с ТЗ · принять '+s.value : s.value===cell.value ? 'Подтвердить':'Выбрать '+s.value,()=>{
            choose(d,k,s);
            show(d.node.id);
          },'button'));
        } else card.append(el('small',s.status==='context'?'Для сопоставления. При необходимости введите проверенное значение вручную.':'Исходное наблюдение сохранено.'));
      } else if(!reviewKey) card.append(el('p','Прямой подписи нет. Заполните вручную.'));
      if(!reviewKey && cell?.status==='review' && !cell.source && !d.edits[key])
        card.append(button('Проверено · оставить пустым',()=>{
          cell.status='skipped';
          show(session.active);
        }));
      if(['heat_load','inlet_dn','temperatures','pipe'].includes(key) && ed.flows.length && d.scope!=='Одна ёмкость')
        card.append(button('Проверить подключение',()=>detail('connection')));
    }
    const pane=hook('preview').closest('.editor__result');
    if(window.innerWidth<=720) card.scrollIntoView({block:'start'});
    else pane.scrollTop+=card.getBoundingClientRect().top-pane.getBoundingClientRect().top-15;
  }

  function decorate() {
    const d=current();
    if(!d || !edition(d))return;
    const nodes=[...hook('parameters').children].map(row=>[row.dataset.parameterId,row.querySelector('[data-param-value]'),row.querySelector('.plate-form__tools')]);
    for(const id of ['designation','description']) {
      const input=document.getElementById(id);
      nodes.push([id,input,input.parentElement]);
    }
    for(const [key,input,target] of nodes) {
      const ks=parts(key);
      const pending=ks.some(k=>needs(d,k));
      if(pending || ks.some(k=>d.fields[k]?.options.length)) {
        const b=button(pending?'Проверить':'Источник',()=>detail(key),'button button--plain source'+(pending?' source--check':''));
        b.dataset.source=key;
        b.setAttribute('aria-label',(pending?'Проверить · ':'Источник · ')+titles[key]);
        if(input.parentElement===target) target.insertBefore(b,input);
        else target.prepend(b);
        input.classList.toggle('needs-check',pending);
      }
      if(key==='dimensions' && !d.edits.dimensions && (axes.some(k=>!d.fields[k]?.value) || axes.some(k=>d.edits['axis:'+k]))) {
        input.hidden=true;
        const split=el('div',null,'axes');
        for(const k of axes) {
          const label=el('label',titles[k]+', мм');
          const axis=el('input',null,'plate-form__input'+(needs(d,k)?' needs-check':''));
          axis.dataset.axis=k;
          axis.value=d.fields[k]?.value || '';
          axis.inputMode='decimal';
          axis.maxLength=10;
          axis.oninput=()=>{
            changeAxis(d,k,axis.value);
            input.value=d.form.parameters.find(p=>p.id===key).value;
          };
          label.append(axis);
          split.append(label);
        }
        input.after(split);
      }
    }
  }

  function edit(event) {
    saveForm();
    const d=current();
    if(!d)return;
    const field=event?.target;
    if(field) {
      const id=field.closest('[data-parameter-id]')?.dataset.parameterId || field.id;
      const source=hook('form').querySelector(`[data-source="${CSS.escape(id)}"]`);
      if(!('paramLabel' in field.dataset)) {
        const keys=field.dataset.axis ? [field.dataset.axis] : parts(id);
        field.classList.toggle('needs-check',keys.some(k=>needs(d,k)));
      }
      if(source && !parts(id).some(k=>needs(d,k))) {
        source.textContent='Источник';
        source.classList.remove('source--check');
        source.setAttribute('aria-label','Источник · '+titles[id]);
      }
    }
    closeDetail();
    render();
  }

  function reset() {
    cancel();
    dispose(session.job);
    dispose(previous?.job);
    dispose(reverted?.job);
    manual=previous=reverted=failed=null;
    session=stage();
    transfer.replaceChildren();
    closeDetail();
    render();
  }

  hook('manual').onclick=()=>navigate(null);
  hook('undo').onclick=undo;
  hook('upload').onclick=hook('more').onclick=()=>{picker.value='';picker.click();};
  picker.onchange=()=>{if(picker.files.length)submit([...session.files,...picker.files]);};
  for(const type of ['dragover','drop','dragleave']) window.addEventListener(type,event=>{
    if(document.getElementById('plates')?.hidden) return;
    if(!event.dataTransfer?.types.includes('Files') && type!=='dragleave')return;
    event.preventDefault();
    hook('drop').parentElement.classList.toggle('is-over',type==='dragover');
    if(type==='drop' && !processing) {
      const initial=session;
      dropped([...event.dataTransfer.items],[...event.dataTransfer.files]).then(files=>{
        if(initial===session && files.length) submit([...session.files,...files]);
      }).catch(()=>{transfer.replaceChildren(el('p','Не удалось прочитать папку. Выберите до 48 файлов.','notice'));});
    }
  });
  window.addEventListener('pagehide',event=>{if(!event.persisted)reset();});
  return {current,decorate,edit,reset,enable(){ready=true;render();},
    blocked:()=>blockers(current()),
    summary:()=>{
      const issues=blockers(current());
      return issues.length ? 'Черновик · '+(issues.length===1 && issues[0].includes(' ') && !Object.values(titles).includes(issues[0]) ?
        issues[0] : 'Проверьте поля · '+issues.length) :
        'Черновик · проверочная выгрузка доступна';
    }};
}
