/** Разделяет исходную форму, наблюдения, принятые значения и ручные изменения. */
export const axes = ['length', 'width', 'height'];
export const flowKeys = ['heat_load', 'temp_supply', 'temp_return', 'pipe', 'inlet_dn'];
export const titles = {
  serial:'Заводской номер', designation:'Обозначение изделия', description:'Описание изделия',
  order:'Номер заказа', scheme:'Обозначение по технологической схеме',
  dimensions:'Габариты рамы, мм', length:'Длина', width:'Ширина', height:'Высота',
  heat_load:'Тепловая нагрузка, Гкал/ч', temperatures:'Температурный график, °C',
  temp_supply:'Подача', temp_return:'Обратка', pipe:'Труба', inlet_dn:'Диаметр ввода, DN',
  coolant:'Теплоноситель', mass_actual:'Масса фактическая, кг', climate_rating:'Климатическое исполнение',
  manufacture_date:'Год изготовления', qc_stamp:'Клеймо технического контроля', standard:'Соответствие стандарту',
};
const rows = ['order','scheme','dimensions','heat_load','temperatures','inlet_dn','coolant',
  'mass_actual','climate_rating','manufacture_date','qc_stamp','standard'];
const connectionFields = ['heat_load','temperatures','inlet_dn'];
const drawingFields = [...connectionFields,'dimensions',...axes,'designation','description','coolant'];
const scopeFields = ['mass_actual','climate_rating','manufacture_date','scheme'];
const empty = () => ({value:'', status:'missing', options:[], source:null});
export const group = key => axes.includes(key) ? 'dimensions' :
  ['temp_supply','temp_return'].includes(key) ? 'temperatures' : key;
export const parts = key => key === 'dimensions' ? axes : key === 'temperatures' ?
  ['temp_supply','temp_return'] : [key];
export function combined(fields, key) {
  const values = parts(key).map(k => fields[k]?.value || '');
  if (!values.every(Boolean)) return '';
  if (key === 'dimensions') return values.every(v=>/^[1-9]\d*$/.test(v)) ? values.join(' × ') : '';
  if (key === 'temperatures') {
    const [supply, back] = values.map(v => v.split(':'));
    if (supply.length !== back.length) return '';
    return fields.temp_supply.modes ? values.join('/') : supply.map((t,i) => t+'/'+back[i]).join(' и ');
  }
  return key === 'heat_load' && !fields.heat_load?.modes ? values[0].replaceAll(':',' : ') : values[0];
}
function setValue(d, key) {
  const id = group(key);
  if (d.edits[id]) return;
  const value = combined(d.fields,id);
  if (['designation','description'].includes(id)) d.form[id] = value;
  const row = d.form.parameters.find(p => p.id === id);
  if (row) {
    row.value = value;
    if (id === 'heat_load' && !d.edits['label:'+id]) {
      row.label = 'Тепловая нагрузка, '+(d.fields[id].source?.unit || 'Гкал/ч');
    }
  }
}

// Сопоставляем ручной ввод с исходными предложениями, независимо от решений в d.fields.
const editId = key => axes.includes(key) ? 'axis:'+key : key;
const rowFor = (d,key) => d.form.parameters.find(p=>p.id===key);
function context(d,key) {
  if(scopeFields.includes(key)) return JSON.stringify([d.scope,d.boundary]);
  if(!drawingFields.includes(key)) return null;
  const ed=edition(d);
  const connected=connectionFields.includes(key);
  const flow=connected ? ed?.flows[d.pair] : null;
  const fields=connected ? flow?.fields : ed?.fields;
  const pair=flow && [flow.page,flow.supply ?? d.pair,flow.back,flow.lines,flow.label];
  const proof=parts(key).map(k=>{
    const field=fields?.[k];
    if(!field) return null;
    // Уточнения для сведения и порядок загрузки приложений не меняют основание ввода.
    const identity=v=>JSON.stringify([
      v.doc,v.revision,v.page,v.sheet,v.boxes,v.paragraph,v.raw,v.unit,v.value,v.role,v.regimes,
    ]);
    const options=field.options.filter(v=>v.status!=='context').map(identity).sort();
    return [field.value,field.source && identity(field.source),options];
  });
  return JSON.stringify([d.selected,d.scope,d.boundary,pair,proof]);
}

function manualValue(d,key) {
  if(axes.includes(key)) return d.fields[key]?.value ?? '';
  if(key==='designation' || key==='description') return d.form[key];
  return rowFor(d,key)?.value ?? '';
}

// Пока решение не принято, набор нового текста не снимает блокировку.
function markManual(d,key,value,explicit=false) {
  d.edits[editId(key)]=++d.version;
  const basis=context(d,key);
  if(basis===null) return;
  if(!explicit && pending(d,key)) return;
  if(value.trim()) d.manual[key]={basis,value,label:rowFor(d,key)?.label};
  else delete d.manual[key];
}

function pending(d,key) {
  const saved=d.manual[key];
  return !!saved && (saved.basis!==context(d,key) || saved.value!==manualValue(d,key));
}

export function manualReview(d,key) {
  if(!pending(d,key)) return null;
  const fields=axes.includes(key) ? edition(d)?.fields : d.fields;
  const proposal=combined(fields || {},key);
  const unit=key==='heat_load' ? fields?.heat_load?.source?.unit : axes.includes(key) ? 'мм' : '';
  return {previous:d.manual[key].value,current:manualValue(d,key),proposal,unit,
    label:d.manual[key].label};
}

export function resolveManual(d,key,decision) {
  const review=manualReview(d,key);
  if(!review) return;
  if(decision==='accept') {
    if(!review.proposal) return;
    delete d.manual[key];
    delete d.edits[editId(key)];
    for(const k of parts(key)) {
      if(axes.includes(k)) d.fields[k]=structuredClone(edition(d).fields[k]);
      const field=d.fields[k];
      if(field.source) choose(d,k,field.source);
    }
    setValue(d,key);
    return;
  }
  if(!['keep','clear','edited'].includes(decision)) return;
  const value=decision==='keep' ? review.previous : decision==='edited' ? review.current : '';
  if(axes.includes(key)) changeAxis(d,key,value,true);
  else {
    if(key==='designation' || key==='description') d.form[key]=value;
    else rowFor(d,key).value=value;
    markManual(d,key,value,true);
  }
}

export function recordForm(d,form) {
  const edit = key => { d.edits[key] = ++d.version; };
  for (const k of ['designation','description']) {
    if (form[k] !== d.form[k]) markManual(d,k,form[k]);
  }
  for (const k of ['width','phone','website']) {
    if (form[k] !== d.form[k]) edit(k === 'width' ? 'plateWidth' : k);
  }
  const old = d.form.parameters;
  for (const row of form.parameters) {
    const prev = old.find(p => p.id === row.id);
    if (prev?.value !== row.value) markManual(d,row.id,row.value);
    if (prev?.label !== row.label) edit('label:'+row.id);
  }
  if (old.map(p=>p.id).join() !== form.parameters.map(p=>p.id).join()) edit('orderOfRows');
  d.form = form;
}

export function choose(d,key,option) {
  if(option.status==='context' || option.excluded)return;
  const cell = d.fields[key];
  cell.source = option;
  cell.status = 'confirmed';
  cell.value = option.value;
  cell.accepted = ++d.version;
  setValue(d,key);
}

function applyFields(d,fields,keep) {
  for (const [k,v] of Object.entries(fields)) {
    const old = d.fields[k];
    const sameEvidence = opt => JSON.stringify(opt) === JSON.stringify(old?.source);
    // Новое примечание ОЛ не отзывает принятую подпись той же РД.
    const retain = keep && old?.accepted && v.options.some(sameEvidence) &&
      (v.status !== 'conflict' || v.options.every(q => q.status === 'context' ||
        old.options.some(o => JSON.stringify(o) === JSON.stringify(q))));
    if (axes.includes(k) && d.edits['axis:'+k]) {
      // Значение набрано вручную, варианты для сверки относятся к текущей редакции.
      d.fields[k] = {...structuredClone(v),value:old.value,status:'manual',source:null};
    } else {
      d.fields[k] = retain ? {...old,options:structuredClone(v.options)} : structuredClone(v);
    }
    setValue(d,k);
  }
}

export function selectPair(d,index) {
  d.pairExplicit=true;
  if(index!==d.pair) applyPair(d,index,false);
}

function applyPair(d,index,keep) {
  d.pair = index;
  const ed = edition(d);
  const flow = ed.flows[index];
  const next = {};
  for (const k of flowKeys) {
    const field = structuredClone(flow?.fields[k] || empty());
    const context = ed.fields[k].options.filter(q=>q.status==='context' && q.method !== 'справочник');
    field.options.push(...context);
    if (flow && field.status === 'auto' && (!flow.preferred || d.scope.startsWith('Только'))) {
      field.status='review';
    }
    next[k] = field;
  }
  applyFields(d,next,keep);
}

export const edition = d => d?.node.editions.find(e => e.id === d.selected);
export function selectEdition(d,id) {
  const keep=d.selected===id && !!id;
  const oldPair=d.pair;
  d.selected=id;
  const ed=edition(d);
  if (!keep) { d.scope=''; d.pairExplicit=false; }
  if (!ed) {
    applyFields(d,Object.fromEntries(Object.keys(d.fields).map(k=>[k,empty()])),false);
    d.pair=null;
    return;
  }
  const source=Object.fromEntries(Object.entries(ed.fields).filter(([k])=>!flowKeys.includes(k)));
  if(ed.groupOnly && d.scope==='Одна ёмкость')for(const axis of axes)source[axis]=empty();
  applyFields(d,source,keep);
  applyPair(d,d.scope==='Одна ёмкость' ? null : keep && d.pairExplicit ? oldPair : ed.chosen,keep);
}

export function newDraft(node,manual,old) {
  const d=old ? structuredClone(old) : {
    version:0, edits:{}, manual:{}, fields:{}, form:{
      designation:'', description:'', width:manual.width, phone:manual.phone, website:manual.website,
      parameters:rows.map(id=>({id,label:titles[id],value:''})),
    },
  };
  d.node=node;
  const selected=old?.explicit && node.editions.some(e=>e.id===old.selected && !e.withheld) ? old.selected : node.selected;
  if (selected !== old?.selected) d.explicit=false;
  selectEdition(d,selected);
  return d;
}

export function needs(d,key) {
  if (d.edits[group(key)]) return pending(d,group(key));
  if (d.edits['axis:'+key]) return pending(d,key);
  return ['review','conflict'].includes(d.fields[key]?.status);
}

export function blockers(d) {
  if (!d) return [];
  const ed=edition(d);
  if (!ed) return ['Выберите редакцию документа'];
  if(ed.groupOnly && d.scope==='Группа ВАП')return ['Группа ВАП только для сверки. Создайте отдельные карточки в составе поставки'];
  if(d.issues?.length)return d.issues;
  if (ed.scope.length && !d.scope) return ['Уточните границу изделия'];
  if (ed.flows.length && d.pair == null && d.scope!=='Одна ёмкость') return ['Выберите подключение'];
  const keys=['designation','description',...d.form.parameters.flatMap(p=>d.edits[p.id] ? [p.id] : parts(p.id))];
  const required=keys.filter(k=>needs(d,k)).map(k=>titles[k]);
  if (d.form.parameters.some(p => p.id==='dimensions') && axes.some(k=>d.edits['axis:'+k] && d.fields[k].value && !/^[1-9]\d*$/.test(d.fields[k].value))) {
    required.unshift('Введите размеры в целых миллиметрах');
  }
  if (!d.form.designation.trim() || !d.form.description.trim()) required.unshift('Заполните обозначение и описание');
  return required;
}

export function changeAxis(d,k,value,explicit=false) {
  markManual(d,k,value,explicit);
  d.fields[k] = {...(d.fields[k] || empty()),value,status:'manual',source:null};
  setValue(d,k);
}

export function changeScope(d,label) {
  if(d.scope===label) return;
  d.scope=label;
  const ed=edition(d);
  const perVessel=label==='Одна ёмкость';
  const fields={};
  for (const key of [...axes,'designation','description']) fields[key]=ed.fields[key];
  if(perVessel && ed.groupOnly)for(const axis of axes)fields[axis]=empty();
  applyFields(d,fields,false);
  applyPair(d,perVessel ? null : ed.chosen,false);
  d.pairExplicit=false;
}

/** При откате источника оставляем введённые позже строки и их порядок. */
export function restoreEdited(before,after) {
  const d=structuredClone(before);
  d.version=after.version;
  const isEdited = k => (after.edits[k] || 0)>before.version;
  for(const [key,version] of Object.entries(after.edits)) {
    if(!isEdited(key)) continue;
    d.edits[key]=version;
    const id=key.startsWith('axis:') ? key.slice(5) : key;
    if(after.manual[id]) d.manual[id]=structuredClone(after.manual[id]);
    else delete d.manual[id];
  }
  for (const k of ['designation','description','width','phone','website']) {
    if (isEdited(k==='width'?'plateWidth':k)) d.form[k]=after.form[k];
  }
  d.form.parameters = after.form.parameters.map(row=>{
    const prev=before.form.parameters.find(p=>p.id===row.id);
    return {id:row.id,label:!prev || isEdited('label:'+row.id)? row.label : prev.label,
      value:!prev || isEdited(row.id)? row.value : prev.value};
  });
  for (const k of axes) if(isEdited('axis:'+k)) {
    d.fields[k]={...(d.fields[k] || empty()),value:after.fields[k].value,status:'manual',source:null};
    setValue(d,k);
  }
  return d;
}
