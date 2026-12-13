import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

// Inspoh Lite: the extension checks X once a day and once after Chrome starts.
function harness({local = {}, alarms = new Map()} = {}) {
  const data = {token: 'synthetic-token', knownIds: [], ...local};
  const session = {}; const tabs = new Map(); let alarmListener; let startup; let nextId = 10;
  const storage = (values) => ({get: async (d) => ({...d, ...values}), set: async (v) => Object.assign(values, v),
    remove: async (keys) => { for (const k of Array.isArray(keys) ? keys : [keys]) delete values[k]; }});
  const ctx = vm.createContext({URL, Date, crypto: {randomUUID: () => `run-${nextId}`}, AbortSignal, AbortController, setTimeout, clearTimeout,
    fetch: async () => ({ok: true, json: async () => ({state: 'running'})}),
    chrome: {storage: {local: storage(data), session: storage(session)},
      alarms: {get: async (n) => alarms.get(n), create: async (n, a) => alarms.set(n, a), onAlarm: {addListener: (fn) => { alarmListener = fn; }}},
      runtime: {onInstalled: {addListener() {}}, onStartup: {addListener: (fn) => { startup = fn; }}, onMessage: {addListener() {}}},
      tabs: {query: async () => [], create: async ({url}) => { const tab = {id: nextId++, url, status: 'complete'}; tabs.set(tab.id, tab); return tab; },
        get: async (id) => tabs.get(id), remove: async (id) => tabs.delete(id), reload: async () => {},
        onUpdated: {addListener() {}, removeListener() {}}, sendMessage: async () => ({ok: true})}}});
  vm.runInContext(fs.readFileSync(new URL('../background.js', import.meta.url), 'utf8'), ctx);
  return {alarms, tabs, startup: () => startup(), alarm: async (name) => alarmListener({name})};
}
const settle = () => new Promise((r) => setTimeout(r, 30));

test('the 30-minute alarm from older versions is replaced by a daily one', async () => {
  const h = harness({alarms: new Map([['inspoh-x-sync', {name: 'inspoh-x-sync', periodInMinutes: 30}]])});
  await settle();
  assert.equal(h.alarms.get('inspoh-x-sync').periodInMinutes, 24 * 60);
});
test('browser start schedules one check shortly after launch', async () => {
  const h = harness(); await settle(); h.startup(); await settle();
  assert.ok(h.alarms.get('inspoh-x-startup'));
  assert.equal(h.alarms.get('inspoh-x-startup').periodInMinutes, undefined);
});
test('a scheduled check is skipped when a check succeeded recently', async () => {
  const h = harness({local: {lastSyncAt: new Date().toISOString()}}); await settle();
  await h.alarm('inspoh-x-startup'); await settle();
  assert.equal(h.tabs.size, 0);
});
test('a scheduled check runs when the last success is older than a day', async () => {
  const h = harness({local: {lastSyncAt: new Date(Date.now() - 30 * 3600 * 1000).toISOString(), lastFullSuccessAt: '2026-01-01T00:00:00Z'}}); await settle();
  await h.alarm('inspoh-x-sync'); await settle();
  assert.equal(h.tabs.size, 1);
});
