// static/js/document.js
/** Управляет только ссылкой на готовый SVG; пользовательский текст не вставляется в HTML. */
export class PlateDocument {
  /** Принимает браузерный URL API; подмена нужна для автоматических тестов. */
  constructor(urls = URL) { this.urls = urls; this.url = null; }
  /** Заменяет документ и освобождает память предыдущего файла. */
  replace(blob) { this.clear(); this.url = this.urls.createObjectURL(blob); return this.url; }
  /** Освобождает ссылку при закрытии страницы. */
  clear() { if (this.url) this.urls.revokeObjectURL(this.url); this.url = null; }
}
