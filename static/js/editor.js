// static/js/editor.js
/** Оркестрация единственной формы: без генерации SVG и без хранения данных. */
import {request} from './api.js';
import {PlateDocument} from './document.js';
/** Находит управляющий элемент независимо от его CSS-класса. */
const find = (hook) => document.querySelector(`[data-${hook}]`);
const form = find('form'), status = find('status'), preview = find('preview');
const output = new PlateDocument();
let catalog = [];

/** Переключает кнопки, предотвращая конкурирующие запросы и устаревший экспорт. */
function busy(value) {
  ['refresh','reset','download','print'].forEach(hook => { find(hook).disabled = value; });
  form.querySelectorAll('input').forEach(input => { input.disabled = value; });
}

/** Обновляет SVG из актуальных значений; ошибка не экспортирует старый документ. */
async function update() {
  if (!form.reportValidity()) return false;
  busy(true);
  status.textContent = 'Создаём макет…';
  try {
    const values = catalog.map((_, index) => form.elements.namedItem(`field${index}`).value);
    const blob = await request('/api/render', values);
    preview.src = output.replace(blob);
    preview.hidden = false;
    status.textContent = 'Макет готов. Проверьте данные.';
    return true;
  } catch (error) {
    output.clear(); preview.hidden = true; status.textContent = error.message;
    return false;
  } finally { busy(false); }
}

/** Заполняет форму единственным каталогом полей, полученным от сервера. */
async function initialize() {
  try {
    catalog = await request('/api/catalog');
    catalog.forEach(([caption, value], index) => {
      const label = document.createElement('label'), input = document.createElement('input');
      label.className = 'plate-form__label'; label.htmlFor = `field${index}`; label.textContent = caption;
      input.className = 'plate-form__input'; input.id = input.name = `field${index}`;
      input.value = input.defaultValue = value; input.maxLength = index === 1 ? 65 : 45; input.required = index < 2;
      find('fields').append(label, input);
    });
    await update();
  } catch (error) { status.textContent = error.message; }
}

/** Обновляет экран без перезагрузки страницы. */
async function submit(event) { event.preventDefault(); await update(); }
/** Восстанавливает только исходный пример, не удаляя серверные данные. */
async function reset() { form.reset(); await update(); }
/** Запрашивает актуальный документ перед скачиванием. */
async function download() {
  if (!await update()) return;
  const link = document.createElement('a'); link.href = output.url; link.download = 'NEOTERM-200x150.svg'; link.click();
}
/** Ждёт загрузки изображения до открытия системного диалога печати. */
async function print() {
  if (!await update()) return;
  const image = document.createElement('img'); image.className = 'print-sheet__image';
  image.alt = 'Шильд для печати'; image.src = output.url;
  find('print-sheet').replaceChildren(image);
  try { await image.decode(); window.print(); }
  catch { status.textContent = 'Не удалось подготовить печать. Скачайте SVG.'; }
}
form.addEventListener('submit', submit);
find('reset').addEventListener('click', reset);
find('download').addEventListener('click', download);
find('print').addEventListener('click', print);
window.addEventListener('pagehide', () => output.clear());
initialize();
