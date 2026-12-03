/** Редактор данных: вся геометрия и подбор шрифтов выполняются сервером. */
import {request} from './api.js';
import {PlateDocument} from './document.js';
import {DraftState} from './state.js';

const find = hook => document.querySelector(`[data-${hook}]`);
const form = find('form'), status = find('status'), preview = find('preview');
const output = new PlateDocument(), state = new DraftState();
let template, limits, pending = 0, timer;
const actions = ['download','pdf','dxf','print','report-download'];

function controls() {
  actions.forEach(hook => { find(hook).disabled = !state.result?.svg || pending > 0; });
  find('report-download').disabled = !state.result?.report || pending > 0;
  ['reset','add'].forEach(hook => { find(hook).disabled = !template; });
  find('refresh').disabled = pending > 0;
}

function invalidate() {
  state.change(); output.clear(); preview.hidden = true; preview.removeAttribute('src');
  find('print-sheet').replaceChildren();
  find('calculation').textContent = 'Данные изменены. Требуется новый расчёт.';
  find('dimensions').textContent = 'Размеры пересчитываются…';
  status.textContent = 'Данные изменены; предыдущий макет недоступен для экспорта.';
  controls();
}

function input(labelText, value, name, parent, required = false) {
  const label = document.createElement('label'), control = document.createElement('input');
  label.className = 'plate-form__label'; label.htmlFor = name; label.textContent = labelText;
  control.className = 'plate-form__input'; control.id = control.name = name;
  control.value = value; control.maxLength = limits.text; control.required = required;
  parent.append(label, control);
  return control;
}

function parameterRow(parameter) {
  const row = document.createElement('fieldset'); row.className = 'plate-form__parameter';
  row.dataset.parameterId = parameter.id;
  const uid = crypto.randomUUID();
  input('Параметр', parameter.label, `label-${uid}`, row, true).dataset.paramLabel = '';
  const value = input('Значение', parameter.value, `value-${uid}`, row);
  value.dataset.paramValue = '';
  if (parameter.id === 'qc_stamp') { value.readOnly = true; value.title = 'Клеймо наносится при изготовлении'; }
  for (const [action, text] of [['up','↑'],['down','↓'],['remove','Удалить']]) {
    const button = document.createElement('button'); button.type = 'button'; button.className = 'button button--small';
    button.dataset.rowAction = action; button.textContent = text;
    button.setAttribute('aria-label', `${text} параметр`); row.append(button);
  }
  find('parameters').append(row);
}

/** Принимает ту же модель, которую сможет заполнить будущая реализация NEO-22. */
export function fillForm(data) {
  find('width').value = data.width;
  find('fields').replaceChildren(); find('parameters').replaceChildren(); find('contacts').replaceChildren();
  input('Обозначение изделия', data.designation, 'designation', find('fields'), true);
  input('Описание изделия', data.description, 'description', find('fields'), true);
  data.parameters.forEach(parameterRow);
  input('Телефон', data.phone, 'phone', find('contacts'));
  input('Сайт', data.website, 'website', find('contacts'));
  invalidate();
}

function command() {
  return {width:Number(find('width').value), designation:form.elements.namedItem('designation').value,
    description:form.elements.namedItem('description').value,
    parameters:[...find('parameters').children].map(row => ({id:row.dataset.parameterId,
      label:row.querySelector('[data-param-label]').value, value:row.querySelector('[data-param-value]').value})),
    phone:form.elements.namedItem('phone').value, website:form.elements.namedItem('website').value};
}

function showReport(report) {
  find('calculation').textContent = JSON.stringify(report, null, 2);
  const g = report.geometry;
  find('dimensions').textContent = `Шильд ${g.W} × ${g.V} мм`;
  status.textContent = report.valid ? (report.requires_approval ? 'Макет рассчитан; замена символов требует согласования.' : 'Макет рассчитан. Проверьте данные и пробный отпечаток.') : report.errors.join('\n');
}

async function update() {
  clearTimeout(timer);
  if (!template) { await initialize(); return null; }
  if (!form.reportValidity()) { invalidate(); return null; }
  const revision = state.revision, payload = command();
  pending++; controls(); status.textContent = 'Рассчитываем и проверяем макет…';
  try {
    const result = await request('/api/layout', payload);
    if (!state.accept(revision, {...result, payload, revision})) return null;
    showReport(result.report);
    if (result.svg) { preview.src = output.replace(new Blob([result.svg], {type:'image/svg+xml'})); preview.hidden = false; }
    else { output.clear(); preview.hidden = true; }
    return state.result;
  } catch (error) {
    if (state.current(revision)) {
      state.result = null; output.clear(); preview.hidden = true;
      if (error.report) showReport(error.report);
      status.textContent = error.message;
    }
    return null;
  } finally { pending--; controls(); }
}

function save(blob, name) {
  const url = URL.createObjectURL(blob), link = document.createElement('a');
  link.href = url; link.download = name; document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function download(format) {
  const result = await update();
  if (!result?.svg) return;
  if (format === 'svg') { save(new Blob([result.svg], {type:'image/svg+xml'}), `${result.filename}.svg`); return; }
  if (format === 'json') { save(new Blob([JSON.stringify(result.report, null, 2)], {type:'application/json'}), `${result.filename}_calculation.json`); return; }
  pending++; controls();
  try {
    const blob = await request(`/api/export/${format}`, result.payload);
    if (state.current(result.revision)) save(blob, `${result.filename}.${format}`);
  } catch (error) { if (state.current(result.revision)) status.textContent = error.message; }
  finally { pending--; controls(); }
}

async function print() {
  const result = await update();
  if (!result?.svg) return;
  const {W, V} = result.report.geometry;
  const image = document.createElement('img'); image.className = 'print-sheet__image'; image.alt = 'Шильд для печати';
  image.style.width = `${W}mm`; image.style.height = `${V}mm`; image.src = output.url;
  find('print-sheet').replaceChildren(image);
  // Точная страница исключает неявное уменьшение большого шильда до A4.
  find('print-page').textContent = `@page { size: ${W}mm ${V}mm; margin: 0; }`;
  try { await image.decode(); if (state.current(result.revision)) window.print(); }
  catch { status.textContent = 'Не удалось подготовить печать. Скачайте PDF.'; }
}

async function initialize() {
  try {
    const data = await request('/api/template'); limits = data.limits;
    const {limits:unused, ...initial} = data; template = initial;
    fillForm(template); await update();
  } catch (error) { status.textContent = error.message; controls(); }
}

form.addEventListener('submit', async event => { event.preventDefault(); await update(); });
form.addEventListener('input', () => { invalidate(); clearTimeout(timer); timer = setTimeout(update, 650); });
find('reset').addEventListener('click', () => { fillForm(template); update(); });
find('add').addEventListener('click', () => {
  if (find('parameters').children.length >= limits.parameters) { status.textContent = `Не более ${limits.parameters} параметров.`; return; }
  parameterRow({id:`custom-${crypto.randomUUID()}`,label:'Новый параметр',value:''}); invalidate();
});
find('parameters').addEventListener('click', event => {
  const action = event.target.dataset.rowAction; if (!action) return;
  const row = event.target.closest('fieldset');
  if (action === 'remove') row.remove();
  if (action === 'up' && row.previousElementSibling) row.previousElementSibling.before(row);
  if (action === 'down' && row.nextElementSibling) row.nextElementSibling.after(row);
  invalidate(); update();
});
for (const [hook, format] of [['download','svg'],['pdf','pdf'],['dxf','dxf'],['report-download','json']]) {
  find(hook).addEventListener('click', () => {
    if (format === 'json' && state.result?.report) save(new Blob([JSON.stringify(state.result.report, null, 2)], {type:'application/json'}), `${state.result.filename}_calculation.json`);
    else download(format);
  });
}
find('print').addEventListener('click', print);
find('upload').addEventListener('click', () => find('files').click());
find('files').addEventListener('change', () => {
  status.textContent = `Выбрано файлов: ${find('files').files.length}. Файлы не отправлены. Автоматическое извлечение будет доступно после NEO-22 и согласования маппинга.`;
  find('files').value = '';
});
window.addEventListener('pagehide', () => { clearTimeout(timer); output.clear(); });
initialize();
