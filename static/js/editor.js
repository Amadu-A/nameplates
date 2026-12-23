/** Связывает редактируемую форму с серверным расчётом. */
import {request, RequestError} from './api.js';
import {PlateDocument} from './document.js';
import {showCalculation, showSummary, formatNumber} from './report.js';
import {importer} from './importer.js';
import {DraftState} from './state.js';

const find = hook => document.querySelector(`[data-${hook}]`);
const form = find('form');
const preview = find('preview');
const output = new PlateDocument();
const state = new DraftState();
let template, limits, timer, calculation, action;
let loading = false;
let nextRow = 0;
const drafts = importer({
  read: command, save, invalidate,
  show(data) { fillForm(data); drafts.decorate(); update(); },
  copy(data) { save(new Blob([JSON.stringify(data,null,2)], {type:'application/json'}), 'DRAFT_manual.json'); },
});

function setStatus(message, tone = '') {
  const status = find('status');
  status.textContent = message;
  status.dataset.tone = tone;
}

function controls() {
  const ready = Boolean(template);
  const busy = Boolean(calculation || action);
  find('form-fields').disabled = !ready;
  find('refresh').disabled = !ready || Boolean(calculation);
  find('retry').hidden = ready || loading;
  for (const hook of ['download', 'pdf', 'dxf', 'print', 'zoom']) {
    find(hook).disabled = busy || !state.result?.svg ||
      (hook !== 'zoom' && drafts.blocked().length > 0);
  }
  find('report-download').disabled = busy || !state.result?.report;
  const rows = [...find('parameters').children];
  rows.forEach((row, index) => {
    row.querySelector('[data-row-action=up]').disabled = index === 0;
    row.querySelector('[data-row-action=down]').disabled = index === rows.length - 1;
  });
  find('add').disabled = !ready || rows.length >= limits.parameters;
}

function invalidate() {
  clearTimeout(timer);
  state.change();
  calculation?.abort();
  action?.abort();
  calculation = action = null;
  find('zoom-dialog').close();
  find('zoom-image').removeAttribute('src');
  output.clear();
  preview.hidden = true;
  preview.removeAttribute('src');
  find('print-sheet').replaceChildren();
  find('calculation').replaceChildren();
  find('summary').hidden = true;
  find('dimensions').textContent = '—';
  find('height').value = '';
  controls();
}

function makeInput(value, name, maxLength, required = false) {
  const control = document.createElement('input');
  control.className = 'plate-form__input';
  control.id = control.name = name;
  control.value = value;
  control.maxLength = maxLength;
  control.required = required;
  return control;
}

function labeledInput(parent, caption, value, name, maxLength, required = false) {
  const label = document.createElement('label');
  label.className = 'plate-form__label';
  label.htmlFor = name;
  label.textContent = caption;
  label.append(makeInput(value, name, maxLength, required));
  parent.append(label);
}

function rowButton(actionName, symbol, caption) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'icon-button';
  button.dataset.rowAction = actionName;
  button.textContent = symbol;
  button.title = caption;
  button.setAttribute('aria-label', caption);
  return button;
}

function parameterRow(parameter, maxLength, number) {
  const row = document.createElement('div');
  row.className = 'plate-form__parameter';
  row.dataset.parameterId = parameter.id;
  const name = makeInput(parameter.label, `label-${number}`, maxLength, true);
  name.className = 'plate-form__name';
  name.dataset.paramLabel = '';
  name.setAttribute('aria-label', 'Название характеристики');
  name.title = parameter.label;
  const tools = document.createElement('div');
  tools.className = 'plate-form__tools';
  tools.append(rowButton('up', '↑', 'Переместить выше'), rowButton('down', '↓', 'Переместить ниже'),
    rowButton('remove', '×', 'Удалить характеристику'));
  const value = makeInput(parameter.value, `value-${number}`, maxLength);
  value.dataset.paramValue = '';
  value.setAttribute('aria-label', `Значение: ${parameter.label}`);
  if (parameter.id === 'qc_stamp') {
    value.readOnly = true;
    value.title = 'Клеймо наносится при изготовлении';
  }
  row.append(name, tools, value);
  return row;
}

/** Заполняет форму из модели изделия. Все поля строятся до замены текущей формы. */
export function fillForm(data, bounds = limits) {
  const fields = document.createDocumentFragment();
  const parameters = document.createDocumentFragment();
  const contacts = document.createDocumentFragment();
  labeledInput(fields, 'Обозначение изделия', data.designation, 'designation', bounds.text, true);
  labeledInput(fields, 'Описание изделия', data.description, 'description', bounds.text, true);
  for (const parameter of data.parameters) {
    parameters.append(parameterRow(parameter, bounds.text, ++nextRow));
  }
  labeledInput(contacts, 'Телефон', data.phone, 'phone', bounds.text);
  labeledInput(contacts, 'Сайт', data.website, 'website', bounds.text);

  find('width').value = data.width;
  find('fields').replaceChildren(fields);
  find('parameters').replaceChildren(parameters);
  find('contacts').replaceChildren(contacts);
  invalidate();
}

function validateTemplate(data) {
  const {parameters, limits: bounds} = data;
  if (!Number.isFinite(data.width) || data.width <= 0 ||
      !['designation', 'description', 'phone', 'website'].every(key => typeof data[key] === 'string') ||
      !Number.isInteger(bounds?.text) || bounds.text <= 0 ||
      !Number.isInteger(bounds?.parameters) || !Array.isArray(parameters) ||
      parameters.length > bounds.parameters ||
      !parameters.every(row => row && ['id', 'label', 'value'].every(key => typeof row[key] === 'string')) ||
      new Set(parameters.map(row => row.id)).size !== parameters.length) {
    throw new Error('Некорректный шаблон');
  }
}

function command() {
  const {elements} = form;
  return {
    width: elements.namedItem('width').valueAsNumber,
    designation: elements.namedItem('designation').value,
    description: elements.namedItem('description').value,
    parameters: [...find('parameters').children].map(row => ({
      id: row.dataset.parameterId,
      label: row.querySelector('[data-param-label]').value,
      value: row.querySelector('[data-param-value]').value,
    })),
    phone: elements.namedItem('phone').value,
    website: elements.namedItem('website').value,
  };
}

function schedule() {
  invalidate();
  setStatus('Ожидаем расчёт…');
  timer = setTimeout(update, 400);
}

async function update() {
  clearTimeout(timer);
  if (!template || calculation) return;
  const revision = state.revision;
  const controller = new AbortController();
  calculation = controller;
  controls();
  try {
    const payload = command();
    if (!Number.isFinite(payload.width) || payload.width <= 0) {
      invalidate();
      setStatus('Введите ширину больше нуля.', 'error');
      return;
    }
    if ((!drafts.current() && (!payload.designation.trim() || !payload.description.trim())) ||
        payload.parameters.some(row => !row.label.trim())) {
      invalidate();
      setStatus('Заполните обозначение, описание и названия характеристик.', 'error');
      return;
    }
    setStatus('Выполняется расчёт…');
    const result = await request(drafts.current() ? '/api/draft/layout' : '/api/layout', payload, fetch, controller.signal);
    if (!state.current(revision)) return;
    if (result.svg) {
      preview.src = output.replace(new Blob([result.svg], {type: 'image/svg+xml'}));
      await preview.decode();
      if (!state.current(revision)) return;
    }
    showCalculation(find('calculation'), result.report, payload);
    showSummary(find('summary'), result.report, payload.parameters.length);
    const {W, V} = result.report.geometry;
    find('height').value = formatNumber(V);
    find('dimensions').textContent = `${formatNumber(W)} × ${formatNumber(V)} мм`;
    state.accept(revision, {...result, payload, revision});
    preview.hidden = !result.svg;
    if (!result.report.valid) {
      find('details').open = true;
      setStatus('Макет не помещается. Проверьте размеры и данные.', 'error');
    } else if (drafts.current()) {
      setStatus(drafts.summary() + (result.report.requires_approval ? ' · проверьте заменённые символы' : ''), 'warning');
    } else if (result.report.requires_approval) {
      find('details').open = true;
      setStatus('Макет готов. Проверьте заменённые символы.', 'warning');
    } else {
      setStatus('✓ Макет готов', 'ready');
    }
  } catch (error) {
    if (!state.current(revision)) return;
    invalidate();
    setStatus(error instanceof RequestError ? error.message :
      'Не удалось сформировать макет. Повторите попытку.', 'error');
  } finally {
    if (calculation === controller) calculation = null;
    controls();
  }
}

function save(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.append(link);
  try { link.click(); }
  finally {
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}

async function useDocument(format) {
  const result = state.result;
  if (action || calculation || !result?.svg || drafts.blocked().length) return;
  if (format==='print' && drafts.current() && !window.confirm('Печать проверочного черновика. Продолжить?')) return;
  const controller = new AbortController();
  action = controller;
  controls();
  try {
    if (format === 'print') {
      await print(result);
    } else {
      const blob = format === 'svg'
        ? new Blob([result.svg], {type: 'image/svg+xml'})
        : await request(`/api/export/${format}`, result.payload, fetch, controller.signal);
      if (!blob.size) throw new Error('Пустой файл');
      if (state.current(result.revision)) {
        save(blob, `${drafts.current()?.instance ? "DRAFT_"+drafts.current().node.id+"_" : ""}${result.filename}.${format}`);
        if (!drafts.current() && !result.report.requires_approval) setStatus('✓ Макет готов', 'ready');
      }
    }
  } catch (error) {
    if (state.current(result.revision)) {
      setStatus(format === 'print' ? 'Не удалось подготовить печать. Скачайте PDF.' :
        'Не удалось скачать файл. Повторите попытку.', 'error');
    }
  } finally {
    if (action === controller) action = null;
    controls();
  }
}

async function print(result) {
  const {W, V} = result.report.geometry;
  const image = document.createElement('img');
  image.className = 'print-sheet__image';
  image.alt = 'Шильд для печати';
  image.style.width = `${W}mm`;
  image.style.height = `${V}mm`;
  image.src = output.url;
  find('print-sheet').replaceChildren(image);
  find('print-page').textContent = `@page { size: ${W}mm ${V}mm; margin: 0; }`;
  await image.decode();
  if (state.current(result.revision)) window.print();
}

async function initialize() {
  if (loading || template) return;
  loading = true;
  controls();
  setStatus('Загружаем пример…');
  try {
    const data = await request('/api/template');
    validateTemplate(data);
    fillForm(data, data.limits);
    limits = data.limits;
    template = data;
    drafts.enable();
    controls();
    await update();
  } catch (error) {
    setStatus('Не удалось загрузить пример. Попробуйте ещё раз.', 'error');
  } finally {
    loading = false;
    controls();
  }
}

form.addEventListener('submit', event => {
  event.preventDefault();
  update();
});
form.addEventListener('input', event => {
  if (!template) return;
  if ('paramLabel' in event.target.dataset) {
    event.target.title = event.target.value;
    event.target.closest('[data-parameter-id]').querySelector('[data-param-value]')
      .setAttribute('aria-label', `Значение: ${event.target.value}`);
  }
  drafts.edit(event);
  schedule();
});
find('retry').addEventListener('click', initialize);
find('reset').addEventListener('click', () => {
  if (!template) return;
  drafts.reset();
  fillForm(template);
  update();
  find('reset').focus();
});
find('add').addEventListener('click', () => {
  if (!template || find('parameters').children.length >= limits.parameters) return;
  const number = ++nextRow;
  const row = parameterRow({id: `custom-${number}`, label: 'Новая характеристика', value: ''}, limits.text, number);
  find('parameters').append(row);
  row.querySelector('[data-param-label]').select();
  drafts.edit();
  schedule();
});
find('parameters').addEventListener('click', event => {
  const button = event.target.closest('[data-row-action]');
  if (!template || !button) return;
  const row = button.closest('[data-parameter-id]');
  const {previousElementSibling: previous, nextElementSibling: next} = row;
  const kind = button.dataset.rowAction;
  if (kind === 'up' && previous) previous.before(row);
  if (kind === 'down' && next) next.after(row);
  if (kind === 'remove') {
    row.remove();
    ((next || previous)?.querySelector('[data-param-label]') || find('add')).focus();
  }
  drafts.edit();
  schedule();
});
for (const [hook, format] of [['download', 'svg'], ['pdf', 'pdf'], ['dxf', 'dxf'], ['print', 'print']]) {
  find(hook).addEventListener('click', () => useDocument(format));
}
find('report-download').addEventListener('click', () => {
  const result = state.result;
  if (!result?.report) return;
  save(new Blob([JSON.stringify(result.report, null, 2)], {type: 'application/json'}),
    `${result.filename}_calculation.json`);
});
find('zoom').addEventListener('click', () => {
  if (!state.result?.svg) return;
  find('zoom-image').src = output.url;
  find('zoom-dialog').showModal();
});
window.addEventListener('pagehide', invalidate);
window.addEventListener('pageshow', event => {
  if (event.persisted) template ? update() : initialize();
});
initialize();
