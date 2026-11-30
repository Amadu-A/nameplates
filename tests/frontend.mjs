// tests/frontend.mjs
/** Проверки HTTP-ошибок, payload и освобождения файлов без браузера. */
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {request} from '../static/js/api.js';
import {PlateDocument} from '../static/js/document.js';

test('payload and success', async () => {
  const blob = new Blob(['svg']);
  const result = await request('/api/render', ['value'], async (path, options) => {
    assert.equal(path, '/api/render');
    assert.deepEqual(JSON.parse(options.body), {values:['value']});
    return {ok:true, blob:async () => blob};
  });
  assert.equal(result, blob);
});
test('expected error', async () => {
  await assert.rejects(request('/api/render', [], async () => ({ok:false, json:async () => ({detail:'Ошибка поля'})})), /Ошибка поля/);
});
test('catalog', async () => {
  assert.deepEqual(await request('/api/catalog', null, async () => ({ok:true, json:async () => [1]})), [1]);
});
test('old file is revoked', () => {
  const revoked = [];
  const file = new PlateDocument({createObjectURL:() => 'blob:test', revokeObjectURL:value => revoked.push(value)});
  file.replace(new Blob()); file.replace(new Blob()); file.clear();
  assert.deepEqual(revoked, ['blob:test','blob:test']);
  assert.equal(file.url, null);
});
