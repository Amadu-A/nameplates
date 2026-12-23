// Состояние вкладки живёт в памяти документа. Оригиналы остаются у своего задания.
const by = id => document.getElementById(id);
const tabs = [by('tab-shields'), by('tab-docs')];
function activate(active) {
  tabs.forEach(tab => {
    const current = tab === active;
    tab.classList.toggle('active',current);
    tab.setAttribute('aria-selected',String(current));
    tab.tabIndex = current ? 0 : -1;
    by(tab.getAttribute('aria-controls')).hidden = !current;
  });
  document.title=active===tabs[0]?'Студия шильдов НЕОТЕРМ':'Оформление документации · Нео-Терм';
}
for(const tab of tabs) {
  tab.onclick = () => activate(tab);
  tab.onkeydown = e => {
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
    e.preventDefault();
    const next=e.key==='Home'?tabs[0]:e.key==='End'?tabs[1]:tabs.find(t=>t!==tab);
    activate(next);
    next.focus();
  };
}
if(location.hash==='#documentation')activate(tabs[1]);

const gost=by('prof-gost').querySelector('input'), brand=by('prof-nt').querySelector('input');
const picker=by('document-files'), pdf=by('pdf-opt'), panel=by('view-docs');
const roles={text:'Текстовая часть',drawing:'Графическая часть',spec:'Спецификация',offer:'Служебный документ',title:'Титул',register:'Ведомость'};
const api='/api/documentation';
let job=null, files=[], serial=0, revision=0, meta, values={}, units=[], edits={}, result, busy=false;
let current=1, zoom=100, pageRun=0, manualProfile=false;
const urls=new Map();
const el=(tag,text,cls)=>{
  const item=document.createElement(tag);
  if(text!=null)item.textContent=text;
  if(cls)item.className=cls;
  return item;
};
function button(text,run,cls){
  const b=el('button',text,cls);
  b.onclick=run;
  return b;
}
function input(label,value,oninput){
  const item=el('input');
  item.setAttribute('aria-label',label);
  item.type='text';
  item.value=value || '';
  item.maxLength=240;
  item.oninput=()=>{oninput(item.value);invalidate();};
  return item;
}
function notice(text,error=false,format=false){
  const target=by(format?'format-status':'document-status');
  target.classList.toggle('danger',error);
  target.textContent=text;
}
function invalidate(){
  result=null;
  pageRun++;
  by('preview').hidden=by('output').hidden=true;
  by('sheet-image').removeAttribute('src');
  by('page-strip').replaceChildren();
  by('downloads').replaceChildren();
  for(const url of urls.values())URL.revokeObjectURL(url);
  urls.clear();
  if(!busy)notice('',false,true);
}
function lock(flag){
  busy=flag;
  by('btn-run').disabled=flag||!meta;
  by('cancel-doc').hidden=!flag;
  by('discard').hidden=!files.length;
  by('discard').textContent=flag?'Отменить и удалить':'Удалить комплект';
  for(const node of panel.querySelectorAll('#form-settings input,#form-settings textarea,#form-settings select,#filelist button,#mapping button,#mapping input,#mapping select,#values input,#values select,.profile input,#btn-add,#pdf-opt'))node.disabled=flag||node.dataset.detected==='true';
}
async function request(path='',options={},target=job){
  const response=await fetch(api+(target?'/'+target.id:'')+path,{...options,cache:'no-store',
    headers:{...(target && {'X-Document-Key':target.token}),...options.headers}});
  if(!response.ok){
    const detail=(await response.json().catch(()=>({}))).detail;
    throw new Error(typeof detail==='string'?detail:'Проверьте форматы, размер файлов и длину полей.');
  }
  return response;
}
const post=(path,obj,target=job)=>request(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(obj)},target);
function dispose(t){
  if(t)request('',{method:'DELETE',keepalive:true},t).catch(()=>{});
}
const settings=by('form-settings');
settings.oninput=()=>{invalidate();syncSettings();};
function syncSettings(){
  settings.hidden=!gost.checked;
  for(const key of ['volumes','obj-type','base-code'])by(key).closest('label').hidden=by('standard').value!=='2026';
}
function profiles(){
  syncSettings();
  gost.closest('label').classList.toggle('on',gost.checked);
  brand.closest('label').classList.toggle('on',brand.checked);
  for(const box of [gost,brand]){
    box.closest('label').querySelector('.def').textContent=manualProfile?(box.checked?'вкл.':'выкл.'):'авто';
  }
  by('recommendation').textContent=!gost.checked&&!brand.checked?'Без новых форм и оформления текста. В Word останется галерея стилей.':
    !gost.checked?'Без добавления титула, содержания и штампов.':'Формы ГОСТ имеют приоритет на регламентированных листах.';
  renderValues();
}
for(const box of [gost,brand])box.onchange=()=>{manualProfile=true;invalidate();profiles();};
pdf.onchange=invalidate;
function renderValues(){
  const area=by('values');
  area.replaceChildren();
  if(!meta || !gost.checked){
    by('field-note').textContent=meta?'Для выбранного оформления дополнительные реквизиты не нужны.':'Загрузите файлы, чтобы проверить найденные сведения.';
    return;
  }
  by('field-note').textContent='Проверьте найденные значения. Можно посмотреть черновик с пропусками. '+
    (meta.directory?'Справочник проектов · '+meta.directory:'Справочник проектов не подключён.');
  const required=el('div',null,'reqgrid'), optional=el('div',null,'reqgrid');
  for(const f of meta.fields){
    const options=Object.keys(f.options);
    const noTitle=units.length===1 && units[0].standalone && by('standard').value==='2026';
    const needed=(f.required && !(noTitle && ['sro','volume','agreeOrg','agreed','agreeDate'].includes(f.key)))||options.length>1;
    const label=el('label',null,'req');
    const src=el('span');
    const refresh=()=>{
      const val=values[f.key];
      const missing=needed&&!val.trim();
      src.className='rsrc '+(missing?'need':'auto');
      label.classList.toggle('miss',missing);
      src.textContent=val?f.options[val]||'Введено вручную':options.length>1?'Расхождение источников':missing?'Нужно уточнить':'При наличии';
    };
    const field=input(f.label,values[f.key],v=>{values[f.key]=v;refresh();});
    field.dataset.record=f.key;
    field.placeholder=f.key.toLowerCase().includes('date')?'ДД.ММ.ГГ':options.length>1?'Выберите или исправьте':'Не найдено';
    if(options.length>1||f.key==='kind'){
      const list=el('datalist');
      list.id='choices-'+f.key;
      for(const value of new Set([...options,...(f.key==='kind'?['Проектная документация','Рабочая документация']:[])]))list.append(new Option(f.options[value]||value,value));
      field.setAttribute('list',list.id);
      label.append(list);
    }
    label.append(el('span',f.label,'rname'),field,src);
    refresh();
    (needed||options.length?required:optional).append(label);
  }
  area.append(required);
  if(optional.children.length){
    const details=el('details');
    details.append(el('summary','Дополнительные реквизиты'),optional);
    area.append(details);
  }
}
function fileList(){
  const list=by('filelist');
  list.replaceChildren();
  files.forEach((f,i)=>{
    const row=el('div',null,'file');
    const types=[...new Set(units.filter(u=>meta.originals[+u.id.split('_')[0]]===f).map(u=>roles[u.role]))];
    row.append(el('span',types.join(' · ')||f.name.split('.').at(-1).toUpperCase(),'ftype '+(types.includes(roles.drawing)?'gc':'tc')),el('span',f.name,'fname'));
    if(meta)for(const delta of [-1,1]){
      const move=button(delta===1?'↓':'↑',()=>{
        if(!meta)return;
        const order=files.map((_,j)=>j);
        order.splice(i+delta,0,order.splice(i,1)[0]);
        files=order.map(j=>files[j]);
        const rank=unit=>files.indexOf(meta.originals[+unit.id.split('_')[0]]);
        units.sort((a,b)=>rank(a)-rank(b));
        fileList();mapping();invalidate();
      });
      move.setAttribute('aria-label',(delta===1?'Ниже · ':'Выше · ')+f.name);
      move.disabled=!files[i+delta];
      if(!move.disabled)row.append(move);
    }
    const del=button('×',()=>submit(files.filter((_,idx)=>idx!==i)),'del');
    del.setAttribute('aria-label','Удалить '+f.name);
    row.append(del);
    list.append(row);
  });
}
function mapping(expanded=false){
  const host=by('mapping');
  host.replaceChildren();
  if(!meta)return;
  const details=el('details');
  details.append(el('summary','Уточнить тип, обозначение и номера листов'));
  details.open=expanded||units.some(u=>u.role==='drawing'&&!u.sheet&&units.length>1);
  for(const unit of units){
    const data=meta.units.find(item=>item.id===unit.id);
    const row=el('div',null,'mapping');
    const select=el('select');
    select.setAttribute('aria-label','Назначение '+data.name);
    for(const [key,name] of Object.entries(roles))select.append(new Option(name,key,false,unit.role===key));
    const code=input('Обозначение листа',unit.code,v=>unit.code=v);
    const sheet=input('Лист в штампе',unit.sheet,v=>unit.sheet=v);
    code.placeholder='Обозначение';
    sheet.placeholder='Лист';
    const caption=input('Наименование изображения',unit.caption,v=>unit.caption=v);
    caption.placeholder='Графа 4 · наименование изображения';
    caption.className='drawing-caption';
    for(const item of [code,sheet,caption])item.maxLength=120;
    const stamp=el('label',null,'existing-stamp');
    const keep=el('input');
    keep.type='checkbox';
    keep.checked=!!(unit.existing_stamp||data.stamp);
    if(data.stamp)keep.dataset.detected='true';
    keep.onchange=()=>{unit.existing_stamp=keep.checked;invalidate();};
    stamp.append(keep,document.createTextNode(data.stamp?'Исходный штамп найден и будет сохранён':'На листе уже есть штамп'));
    const options=el('details',null,'drawing-caption');
    options.append(el('summary','Обозначение, форма и изменение'));
    const kind=el('select');
    kind.setAttribute('aria-label','Вид чертежа');
    for(const [key,name] of Object.entries({drawing:'Основной комплект или ГЧ · форма 3',product:'Чертёж изделия · 4 и 6',sketch:'Эскиз · 5 и 6',identical:'Единое название и полная замена листов · 3 и 6'}))kind.append(new Option(name,key,false,unit.drawing_kind===key));
    const separate=el('label'), standalone=el('input');standalone.type='checkbox';standalone.checked=!!unit.standalone;
    standalone.onchange=()=>{unit.standalone=standalone.checked;invalidate();renderValues();};
    separate.append(standalone,document.createTextNode(' Самостоятельный документ без своего титула · 3 и 6'));
    options.append(kind,separate);
    const props=[];
    for(const [key,title] of Object.entries({change:'Номер изменения',material:'Материал',mass:'Масса',scale:'Масштаб'})){
      const control=input(title,unit[key],v=>unit[key]=v);control.placeholder=title;control.maxLength=120;
      options.append(control);if(key!=='change')props.push(control);
    }
    const toggle=()=>{
      const graphic=unit.role==='drawing';
      stamp.hidden=sheet.hidden=kind.hidden=!graphic;separate.hidden=graphic||unit.role==='offer';
      code.hidden=caption.hidden=options.hidden=unit.role==='title';
      caption.placeholder=graphic?'Наименование изображения':'Наименование документа в томе';
      for(const field of props)field.hidden=!graphic||unit.drawing_kind!=='product';
    };
    kind.onchange=()=>{unit.drawing_kind=kind.value;toggle();invalidate();};
    select.onchange=()=>{
      unit.role=select.value;
      if(!manualProfile){gost.checked=units.some(u=>meta.layers[u.role][0]);brand.checked=units.some(u=>meta.layers[u.role][1]);}
      toggle();fileList();invalidate();profiles();
    };
    toggle();
    row.append(el('span',data.name+(data.page?' · стр. '+data.page:'')+(data.sheet?' · л. '+data.sheet:'')),select,code,sheet);
    if(data.page && units.length>1){
      const actions=el('span',null,'page-order');
      const i=units.indexOf(unit);
      for(const delta of [-1,1]){
        if(!units[i+delta])continue;
        const move=button(delta===1?'↓':'↑',()=>{
          units.splice(i+delta,0,units.splice(i,1)[0]);
          invalidate();mapping(true);
        });
        move.setAttribute('aria-label',(delta===1?'Перенести ниже · ':'Перенести выше · ')+data.name+' · стр. '+data.page);
        actions.append(move);
      }
      row.firstChild.append(actions);
    }
    row.append(caption,stamp,options);
    details.append(row);
  }
  host.append(details);
}
async function poll(id,format){
  while(id===serial){
    const state=await (await request()).json();
    if(id!==serial)return;
    if(state.error)throw new Error(state.error);
    if(['ready','preview'].includes(state.state))return state;
    notice(state.step||'Документы в очереди…',false,format);
    await new Promise(resolve=>setTimeout(resolve,480));
  }
}
async function submit(next){
  const id=++serial;
  dispose(job);
  job=null;revision=0;edits={};meta=null;files=next;units=[];values={};
  current=1;
  invalidate();fileList();mapping();profiles();
  by('retry').hidden=true;
  notice('');
  lock(!!next.length);
  if(!next.length){notice('',false,true);return;}
  try{
    notice('Загружаем файлы…');
    const created=await (await post('',{files:files.map(f=>({name:f.name,size:f.size}))},null)).json();
    if(id!==serial){dispose(created);return;}
    job=created;
    await request('',{method:'PUT',body:new Blob(files)});
    if(id!==serial)return;
    const state=await poll(id,false);
    if(!state)return;
    meta=state.meta;meta.originals=files.slice();
    units=meta.units.map(({id,role,sheet,code,caption})=>({id,role,sheet,code,caption:caption||""}));
    values=Object.fromEntries(meta.fields.map(f=>[f.key,f.value]));
    if(!manualProfile){gost.checked=meta.gost;brand.checked=meta.brand;}
    notice('Комплект загружен · '+files.length+' · '+state.seconds.toFixed(1)+' с');
    fileList();mapping();profiles();
  }catch(e){
    if(id===serial){notice(e.message,true);by('retry').hidden=false;}
  }finally{if(id===serial)lock(false);}
}
by('btn-add').onclick=()=>picker.click();
picker.onchange=()=>{if(picker.files.length)submit([...files,...picker.files]);picker.value='';};
by('retry').onclick=()=>submit(files);
by('discard').onclick=()=>{manualProfile=false;by('volumes').value=by('base-code').value='';by('repair-spec').checked=false;submit([]);};
by('cancel-doc').onclick=()=>{
  const saved=files;
  submit([]);
  files=saved;fileList();lock(false);
  by('retry').hidden=false;
  notice('Обработка отменена. Для повтора отправьте файлы ещё раз.');
};
for(const name of ['dragover','drop','dragleave'])window.addEventListener(name,event=>{
  if(panel.hidden||!event.dataTransfer)return;
  event.preventDefault();
  by('drop').classList.toggle('is-dragging',name==='dragover');
  if(name==='drop'&&!busy&&event.dataTransfer.files.length)submit([...files,...event.dataTransfer.files]);
});
window.addEventListener('pagehide',event=>{if(!event.persisted)dispose(job);});

async function generate(change=null){
  if(busy||!meta)return;
  const id=++serial;
  const next=structuredClone({revision,units,values,gost:gost.checked,brand:brand.checked,pdf:pdf.checked,edits,standard:by('standard').value,objectType:by('obj-type').value,repairSpec:by('repair-spec').checked,volumes:by('volumes').value,baseCode:by('base-code').value});
  if(change){
    const [key,value]=change;
    (Object.hasOwn(values,key)?next.values:next.edits)[key]=value;
  }
  const old=result;
  lock(true);
  invalidate();
  notice('Подготовка документа…',false,true);
  try{
    await post('/format',next);
    if(id!==serial)return;
    const state=await poll(id,true);
    if(!state)return;
    revision=state.revision;
    edits=next.edits;values=next.values;
    result=state.result;
    renderValues();
    notice('Готово · '+result.timing,false,true);
    showPreview();
  }catch(e){
    if(id!==serial)return;
    notice(e.message+(old?' Правка не применена. Доступна предыдущая версия.':''),true,true);
    if(old){result=old;showPreview();}
  }finally{if(id===serial)lock(false);}
}
by('btn-run').onclick=()=>generate();
function showPreview(){
  by('preview').hidden=false;
  by('preview-info').textContent=`Страниц · ${result.pages.length}    Записей в протоколе · ${result.count}. Нажмите на текст для правки.`;
  const issues=by('document-issues');
  issues.replaceChildren();
  const report=el('details');
  report.append(el('summary','Сходимость листов и разделов'));
  for(const p of result.pages)report.append(el('p',`${p.source} · стр. ${p.page} · исходный лист ${p.sheet||'—'} · расчёт ${p.expected} · штамп ${p.stamp} · ведомость ${p.registered||'—'} · содержание ${p.toc.join(', ')||'—'}`));
  for(const item of result.outline||[])report.append(el('p',[item.key,item.basis,item.status,item.evidence].filter(Boolean).join(' · ')));
  issues.append(report);
  if(result.blocked)issues.append(el('p','Выдача заблокирована. Исправьте отмеченные сведения и оформите заново.','danger'));
  for(const item of result.issues){
    const link=button(`Стр. ${item.page} · ${item.place}. ${item.reason}`,()=>showPage(item.page));
    if(item.level==='блокирует выпуск')link.classList.add('stop');
    issues.append(link);
  }
  const strip=by('page-strip');
  strip.replaceChildren();
  const select=by('page-select');
  select.replaceChildren();
  const first=new Set();
  for(const p of result.pages){
    const caption=p.page+' · '+(roles[p.role]||p.caption);
    select.append(new Option(caption,p.page));
    if(first.has(p.role)&&!result.issues.some(e=>e.page===p.page))continue;
    first.add(p.role);
    const thumb=button('',()=>showPage(p.page));
    const image=el('img');
    image.alt=caption;
    thumb.dataset.page=p.page;
    thumb.append(image,el('span',caption));
    strip.append(thumb);
    if(strip.children.length<=12)pageURL(p.page).then(url=>{if(url)image.src=url;}).catch(fail);
    else image.remove();
  }
  by('accept').disabled=result.blocked;
  showPage(Math.min(current,result.pages.length));
  if(!panel.hidden)by('preview').scrollIntoView({block:'start'});
}
function fail(e){notice(e.message,true,true);}
async function pageURL(num){
  const version=revision, task=job;
  if(!urls.has(num)){
    const blob=await (await request(`/${version}/page/${num}`)).blob();
    if(job!==task||version!==revision||!result)return;
    if(!urls.has(num))urls.set(num,URL.createObjectURL(blob));
  }
  return urls.get(num);
}
async function showPage(num){
  const id=++pageRun;
  current=num;
  const p=result.pages[num-1];
  by('page-select').value=String(num);
  by('prev-page').disabled=num===1;
  by('next-page').disabled=num===result.pages.length;
  by('edit-text').disabled=!p.blocks.length;
  for(const tab of by('page-strip').children)tab.classList.toggle('current',+tab.dataset.page===num);
  const area=by('sheet-area');
  const img=by('sheet-image');
  img.removeAttribute('src');
  area.replaceChildren(img);
  try{
    const url=await pageURL(num);
    if(!url||id!==pageRun)return;
    img.src=url;
    area.parentElement.scrollTop=0;
    for(const [i,b] of p.blocks.entries()){
      if(!b.box.length)continue;
      const pos=button('',()=>openEdit(i),'edit-spot');
      pos.setAttribute('aria-label','Изменить · '+b.label);
      pos.title=b.label;
      const [x,y,u,v]=b.box;
      Object.assign(pos.style,{left:100*x/p.width+'%',top:100*y/p.height+'%',width:100*(u-x)/p.width+'%',height:100*(v-y)/p.height+'%'});
      area.append(pos);
    }
  }catch(e){if(id===pageRun)fail(e);}
}
by('page-select').onchange=e=>showPage(+e.target.value);
by('prev-page').onclick=()=>showPage(current-1);
by('next-page').onclick=()=>showPage(current+1);
for(const [id,diff] of [['zoom-in',25],['zoom-out',-25]])by(id).onclick=()=>{
  zoom=Math.min(300,Math.max(50,zoom+diff));
  by('sheet-area').style.width=zoom+'%';
  by('zoom-label').textContent=zoom+'%';
};
function openEdit(index){
  const list=by('edit-block');
  const blocks=result.pages[current-1].blocks;
  list.replaceChildren();
  blocks.forEach((b,i)=>list.append(new Option(b.label+' · '+b.value.slice(0,55),i,false,i===index)));
  list.onchange=()=>{by('edit-value').value=blocks[+list.value].value;};
  list.onchange();
  by('edit-window').showModal();
  by('edit-value').focus();
}
by('edit-text').onclick=()=>openEdit(0);
by('close-edit').onclick=()=>by('edit-window').close();
by('apply-edit').onclick=()=>{
  const b=result.pages[current-1].blocks[+by('edit-block').value];
  by('edit-window').close();
  if(b.value!==by('edit-value').value)generate([b.key,by('edit-value').value]);
};
async function artifact(kind,preview=false){
  const task=job,version=revision;
  try{
    const blob=await (await request(`/${revision}/file/${kind}`)).blob();
    if(task!==job||version!==revision||!result)return;
    if(preview){
      by('protocol-window').querySelector('iframe').srcdoc=await blob.text();
      by('protocol-window').showModal();
      return;
    }
    const a=el('a');
    a.href=URL.createObjectURL(blob);
    a.download=kind==='protocol'?'Протокол оформления.html':'Документ.'+kind;
    a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
  }catch(e){fail(e);}
}
by('view-report').onclick=()=>artifact('protocol',true);
by('close-report').onclick=()=>by('protocol-window').close();
by('download-report').onclick=()=>artifact('protocol');
by('accept').onclick=async()=>{
  const task=job,version=revision;
  by('accept').disabled=true;
  try{
    await post('/'+revision+'/accept',{});
    if(task!==job||version!==revision||!result)return;
    const area=by('downloads');
    area.replaceChildren();
    for(const kind of ['docx',...(result.pdf?['pdf']:[]),'protocol']){
      const card=el('div',null,'rescard'+(kind==='docx'?' primary':''));
      card.append(el('strong',kind==='protocol'?'Протокол изменений':kind.toUpperCase()),el('div',({docx:'Редактируемый документ',pdf:'Ссылки и закладки',protocol:'Изменения и проверка листов'})[kind],'rdesc'),
        button('Скачать',()=>artifact(kind),'btn-primary'),button('Предпросмотр',()=>{
          if(kind==='protocol')artifact(kind,true);
          else by('preview').scrollIntoView();
        },'btn-ghost'));
      area.append(card);
    }
    by('output').hidden=false;
    by('output').scrollIntoView();
  }catch(e){fail(e);}finally{by('accept').disabled=!!result?.blocked;}
};
