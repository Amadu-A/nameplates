/** Разделяет исходную форму, наблюдения, принятые значения и ручные изменения. */
export const axes = ['length', 'width', 'height'];
export const flowKeys = ['heat_load', 'temp_supply', 'temp_return', 'pipe', 'inlet_dn'];
export const titles = {
  designation:'Обозначение изделия', description:'Описание изделия',
  order:'Номер заказа', scheme:'Обозначение по технологической схеме',
  dimensions:'Габариты рамы, мм', length:'Длина', width:'Ширина', height:'Высота',
  heat_load:'Тепловая нагрузка, Гкал/ч', temperatures:'Температурный график, °C',
  temp_supply:'Подача', temp_return:'Обратка', pipe:'Труба', inlet_dn:'Диаметр ввода, DN',
  coolant:'Теплоноситель', mass_actual:'Масса фактическая, кг', climate_rating:'Климатическое исполнение',
  manufacture_date:'Год изготовления', qc_stamp:'Клеймо технического контроля', standard:'Соответствие стандарту',
};
const rows = ['order','scheme','dimensions','heat_load','temperatures','inlet_dn','coolant',
  'mass_actual','climate_rating','manufacture_date','qc_stamp','standard'];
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
    return supply.map((t,i) => t+'/'+back[i]).join(' и ');
  }
  return key === 'heat_load' ? values[0].replaceAll(':',' : ') : values[0];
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

export function recordForm(d,form) {
  const edit = key => { d.edits[key] = ++d.version; };
  for (const k of ['designation','description','width','phone','website']) {
    if (form[k] !== d.form[k]) edit(k === 'width' ? 'plateWidth' : k);
  }
  const old = d.form.parameters;
  for (const row of form.parameters) {
    const prev = old.find(p => p.id === row.id);
    if (prev?.value !== row.value) edit(row.id);
    if (prev?.label !== row.label) edit('label:'+row.id);
  }
  if (old.map(p=>p.id).join() !== form.parameters.map(p=>p.id).join()) edit('orderOfRows');
  d.form = form;
}

export function choose(d,key,option) {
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

export function selectPair(d,index,keep=false) {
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
export function selectEdition(d,id,keep=false) {
  const oldPair=d.pair;
  d.selected=id;
  const ed=edition(d);
  if (!keep) { d.scope=''; d.pairExplicit=false; }
  if (!ed) {
    applyFields(d,Object.fromEntries(Object.keys(d.fields).map(k=>[k,empty()])),false);
    d.pair=null;
    return;
  }
  applyFields(d,Object.fromEntries(Object.entries(ed.fields).filter(([k])=>!flowKeys.includes(k))),keep);
  selectPair(d,d.scope==='Одна ёмкость' ? null : keep && d.pairExplicit ? oldPair : ed.chosen,keep);
}

export function newDraft(node,manual,old) {
  const d=old ? structuredClone(old) : {
    version:0, edits:{}, fields:{}, form:{
      designation:'', description:'', width:manual.width, phone:manual.phone, website:manual.website,
      parameters:rows.map(id=>({id,label:titles[id],value:''})),
    },
  };
  d.node=node;
  const selected=old?.explicit && node.editions.some(e=>e.id===old.selected && !e.withheld) ? old.selected : node.selected;
  if (selected !== old?.selected) d.explicit=false;
  selectEdition(d,selected,!!old && selected === old.selected);
  return d;
}

export function needs(d,key) {
  if (d.edits[group(key)] || d.edits['axis:'+key]) return false;
  return ['review','conflict'].includes(d.fields[key]?.status);
}

export function blockers(d) {
  if (!d) return [];
  const ed=edition(d);
  if (!ed) return ['Выберите редакцию документа'];
  if (ed.scope.length && !d.scope) return ['Уточните границу изделия'];
  if (ed.flows.length && d.pair == null && d.scope!=='Одна ёмкость') return ['Выберите подключение'];
  const keys=['designation','description',...d.form.parameters.flatMap(p=>parts(p.id))];
  const required=keys.filter(k=>needs(d,k)).map(k=>titles[k]);
  if (d.form.parameters.some(p => p.id==='dimensions') && axes.some(k=>d.edits['axis:'+k] && d.fields[k].value && !/^[1-9]\d*$/.test(d.fields[k].value))) {
    required.unshift('Введите размеры в целых миллиметрах');
  }
  if (!d.form.designation.trim() || !d.form.description.trim()) required.unshift('Заполните обозначение и описание');
  return required;
}

export function changeAxis(d,k,value) {
  d.fields[k] = {...(d.fields[k] || empty()),value,status:'manual'};
  d.edits['axis:'+k]=++d.version;
  setValue(d,k);
}

export function changeScope(d,label) {
  d.scope=label;
  const ed=edition(d);
  const perVessel=label==='Одна ёмкость';
  const fields={};
  for (const key of [...axes,'designation','description']) fields[key]=ed.fields[key];
  applyFields(d,fields,false);
  selectPair(d,perVessel ? null : ed.chosen);
  d.pairExplicit=false;
}

/** При откате источника оставляем введённые позже строки и их порядок. */
export function restoreEdited(before,after) {
  const d=structuredClone(before);
  d.edits={...after.edits};
  d.version=after.version;
  const isEdited = k => (after.edits[k] || 0)>before.version;
  for (const k of ['designation','description','width','phone','website']) {
    if (isEdited(k==='width'?'plateWidth':k)) d.form[k]=after.form[k];
  }
  d.form.parameters = after.form.parameters.map(row=>{
    const prev=before.form.parameters.find(p=>p.id===row.id);
    return {id:row.id,label:!prev || isEdited('label:'+row.id)? row.label : prev.label,
      value:!prev || isEdited(row.id)? row.value : prev.value};
  });
  for (const k of axes) if(isEdited('axis:'+k)) changeAxis(d,k,after.fields[k].value);
  return d;
}
