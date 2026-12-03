// static/js/api.js
/** Единый HTTP-клиент с ограничением ожидания; поля не пишутся в журнал. */
export async function request(path, payload, fetcher = fetch) {
  const options = {signal: AbortSignal.timeout(30000)};
  if (payload) Object.assign(options, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(Array.isArray(payload) ? {values:payload} : payload)});
  const response = await fetcher(path, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    const failure = new Error(typeof error.detail === 'string' ? error.detail : error.detail?.message || 'Не удалось выполнить запрос. Проверьте поля и повторите.');
    failure.report = error.detail?.report;
    throw failure;
  }
  return !payload || path === '/api/layout' ? response.json() : response.blob();
}
