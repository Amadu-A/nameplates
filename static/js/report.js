/** Представление расчёта без технических идентификаторов и сырого JSON. */
const number = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 4});
export const formatNumber = value => number.format(value);
const mm = value => `${formatNumber(value)} мм`;

function displayErrors(errors, parameters) {
  const labels = new Map([
    ['designation', 'Обозначение изделия'], ['description', 'Описание изделия'],
    ['title_frame', 'Рамка наименования'], ['phone', 'Телефон'], ['website', 'Сайт'],
    ['logo', 'Логотип'], ['qr', 'QR-код'], ['made-in-russia', 'Знак «Сделано в России»'],
    ['eac', 'Знак EAC'],
  ]);
  for (const [index, position] of ['верхнее левое', 'верхнее правое', 'нижнее левое', 'нижнее правое'].entries()) {
    labels.set(`hole_${index}`, `Крепёжное отверстие (${position})`);
  }
  for (const {id, label} of parameters) {
    labels.set(id, label);
    labels.set(`${id}:label`, `«${label}», название`);
    labels.set(`${id}:value`, `«${label}», значение`);
    labels.set(`${id}:continued`, `«${label}», продолжение`);
    labels.set(`${id}:underline`, `«${label}», линия`);
  }
  return errors.map(error => {
    const overlap = /^Пересечение элементов: (.*?) \/ (.*)\.$/.exec(error);
    if (overlap) return `Пересекаются элементы: ${labels.get(overlap[1]) || overlap[1]} и ${labels.get(overlap[2]) || overlap[2]}.`;
    const gap = error.indexOf('): просвет между названием');
    if (gap >= 0) {
      const name = error.slice(0, gap).split(' (')[1];
      return `«${name}»: слишком мало места между названием и значением.`;
    }
    const separator = error.lastIndexOf(': ');
    const label = labels.get(error.slice(0, separator));
    return label ? `${label}: ${error.slice(separator + 2)}` : error;
  });
}

function addList(parent, values, className) {
  if (!values.length) return;
  const list = document.createElement('ul');
  list.className = className;
  for (const value of new Set(values)) {
    const item = document.createElement('li');
    item.textContent = value;
    list.append(item);
  }
  parent.append(list);
}

export function showCalculation(target, report, payload) {
  const {geometry: g} = report;
  const table = document.createElement('table');
  table.className = 'editor__table';
  const body = table.createTBody();
  const rows = [
    ['Размер шильда', `${formatNumber(g.W)} × ${formatNumber(g.V)} мм`],
    ['Исходный кегль', mm(report.initial_H)],
    ['Основной кегль', mm(report.final_H)],
    ['Кегль контактов', mm(g.H_k)],
    ['Толщина линий', mm(g.t)],
    ['Основной отступ', mm(g.a)],
    ['Шаг строк', mm(g.S)],
    ['Логотип', `${formatNumber(g.L)} × ${formatNumber(g.h_logo)} мм`],
    ['Радиусы контура и рамки', `${formatNumber(g.R)} и ${formatNumber(g.r)} мм`],
    ['Количество параметров', payload.parameters.length],
    ['Размещение', report.valid ? 'Проверка пройдена' : 'Требуются исправления'],
  ];
  for (const [label, value] of rows) {
    const row = body.insertRow();
    const title = document.createElement('th');
    title.scope = 'row';
    title.textContent = label;
    row.append(title);
    row.insertCell().textContent = value;
  }
  target.replaceChildren(table);
  addList(target, displayErrors(report.errors, payload.parameters), 'editor__issues');
  const warnings = report.warnings.filter(item => item.includes('требуется согласование'));
  if (report.valid) warnings.push('Для просмотра и редактирования DXF установите EuropeCond и Segoe UI Semibold.');
  addList(target, warnings, 'editor__warnings');
}

export function showSummary(target, report, parameterCount) {
  target.replaceChildren();
  for (const [label, value] of [
    ['Основной кегль', mm(report.final_H)],
    ['Толщина линий', mm(report.geometry.t)],
    ['Количество параметров', parameterCount],
  ]) {
    const term = document.createElement('dt');
    const description = document.createElement('dd');
    term.textContent = label;
    description.textContent = value;
    target.append(term, description);
  }
  target.hidden = !report.valid;
}
