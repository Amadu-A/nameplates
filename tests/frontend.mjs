// tests/frontend.mjs
/** Проверки HTTP-ошибок, payload и освобождения файлов без браузера. */
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {request} from '../static/js/api.js';
import {PlateDocument} from '../static/js/document.js';
import {DraftState} from '../static/js/state.js';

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

test('explicit parameters and layout response', async () => {
  const payload = {width:100, parameters:[{id:'volume',label:'Объём',value:'16'}]};
  const result = await request('/api/layout', payload, async (_, options) => {
    assert.deepEqual(JSON.parse(options.body), payload);
    return {ok:true,json:async () => ({report:{valid:true}})};
  });
  assert.equal(result.report.valid, true);
});
test('detailed geometry error', async () => {
  await assert.rejects(request('/api/export/pdf', {}, async () => ({ok:false,json:async () => ({detail:{message:'Макет не помещается',report:{valid:false}}})})), error => error.message === 'Макет не помещается' && error.report.valid === false);
});
test('input change invalidates the document and rejects late responses', () => {
  const state = new DraftState(), first = state.revision;
  assert.equal(state.accept(first, {svg:'old'}), true);
  state.change();
  assert.equal(state.result, null);
  assert.equal(state.accept(first, {svg:'late'}), false);
  assert.equal(state.accept(state.revision, {svg:'current'}), true);
});
