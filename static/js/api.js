// static/js/api.js
/** Единый HTTP-клиент с ограничением ожидания; поля не пишутся в журнал. */
export class RequestError extends Error {}

export async function request(path, payload, fetcher = fetch, signal) {
  const timeout = AbortSignal.timeout(30000);
  const options = {signal: signal ? AbortSignal.any([signal, timeout]) : timeout};
  if (payload) Object.assign(options, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(Array.isArray(payload) ? {values:payload} : payload)});
  const response = await fetcher(path, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    const detail = response.status >= 500 ? null : error.detail;
    const failure = new RequestError(typeof detail === 'string' ? detail : detail?.message || 'Не удалось выполнить запрос. Проверьте данные и повторите.');
    failure.report = error.detail?.report;
    throw failure;
  }
  return !payload || path.endsWith('/layout') ? response.json() : response.blob();
}
