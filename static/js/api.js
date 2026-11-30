// static/js/api.js
/** Единый HTTP-клиент с ограничением ожидания; поля не пишутся в журнал. */
export async function request(path, values, fetcher = fetch) {
  const options = {signal: AbortSignal.timeout(15000)};
  if (values) Object.assign(options, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({values})});
  const response = await fetcher(path, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === 'string' ? error.detail : 'Не удалось выполнить запрос. Проверьте поля и повторите.');
  }
  return values ? response.blob() : response.json();
}
