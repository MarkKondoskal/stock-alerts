const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

test('holdings start without hidden watchlist; tab requests coalesce and refresh retries', async () => {
  const nodes = new Map();
  function node(id) {
    if (!nodes.has(id)) nodes.set(id, {hidden: false, dataset: {}, listeners: {},
      classList: {toggle() {}}, setAttribute() {}, replaceChildren() {}, appendChild() {},
      addEventListener(name, callback) {(this.listeners[name] ||= []).push(callback);}});
    return nodes.get(id);
  }
  const requests = [];
  const context = vm.createContext({console, Date, Promise,
    document: {getElementById: node, querySelector: node, querySelectorAll: () => [], createElement: () => node(Math.random())},
    window: {},
    fetch(url) {return new Promise(resolve => requests.push({url, resolve}));}
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/static/public.js'), 'utf8'), context);
  assert.ok(requests.some(r => r.url.startsWith('/api/public/analytics/snapshot')));
  assert.ok(requests.some(r => r.url.startsWith('/api/public/analytics?')));
  assert.equal(requests.filter(r => r.url.includes('watchlist')).length, 0);
  vm.runInContext('activateTab("watchlist"); activateTab("watchlist");', context);
  assert.equal(requests.filter(r => r.url.includes('watchlist')).length, 1);
  requests.find(r => r.url.includes('watchlist')).resolve({ok: true, json: async () => ({})});
  await vm.runInContext('loadDashboard()', context);
  vm.runInContext('activateTab("holdings"); activateTab("watchlist");', context);
  assert.equal(requests.filter(r => r.url.includes('watchlist')).length, 1);
  const before = requests.filter(r => r.url.includes('analytics')).length;
  node('refreshPublic').listeners.click.forEach(fn => fn());
  assert.equal(requests.filter(r => r.url.includes('watchlist')).length, 2);
  assert.equal(requests.filter(r => r.url.includes('analytics')).length, before);
});
