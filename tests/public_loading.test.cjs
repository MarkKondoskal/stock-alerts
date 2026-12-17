const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function dashboard() {
  const nodes = new Map();
  function node(id) {
    if (!nodes.has(id)) nodes.set(id, {hidden: false, dataset: {}, listeners: {},
      classList: {toggle() {}}, setAttribute() {}, removeAttribute() {}, replaceChildren() {}, appendChild() {},
      addEventListener(name, callback) {(this.listeners[name] ||= []).push(callback);}});
    return nodes.get(id);
  }
  const requests = [];
  const timers = [];
  const context = vm.createContext({console: {error() {}}, Date, Promise,
    setTimeout(callback) {timers.push(callback);},
    document: {getElementById: node, querySelector: node, querySelectorAll: () => [], createElement: () => node(Math.random())},

    fetch(url) {return new Promise(resolve => requests.push({url, resolve}));}
  });
  context.window = context;
  for (const file of ['holdings_risk.js', 'drivers_ui.js', 'public.js']) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/static', file), 'utf8'), context);
  }
  return {context, requests, timers, node};
}

test('holdings start without hidden watchlist; tab requests coalesce and refresh retries', async () => {
  const {context, requests, node} = dashboard();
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

const flush = () => new Promise(resolve => setImmediate(resolve));
const snapshots = requests => requests.filter(r => r.url.includes('/snapshot'));
const snapshot = {
  holdings: [{ticker: 'TEST'}],
  positions_as_of: {dk: '2026-12-08', us: '2026-11-25'},
  market_data_through: '2026-12-17'
};

test('a failed snapshot retries once and preserves the earlier performance date', async () => {
  const {requests, timers, node} = dashboard();
  snapshots(requests)[0].resolve({ok: false, status: 502});
  requests.find(r => r.url.includes('period=SINCE2026')).resolve({
    ok: true, json: async () => ({performance_through: '2026-12-16'})
  });
  await flush();
  assert.doesNotMatch(node('accountStatus').textContent, /Could not/);
  timers.shift()();
  await flush();
  assert.equal(snapshots(requests).length, 2);
  snapshots(requests)[1].resolve({ok: true, json: async () => snapshot});
  await flush();
  assert.match(node('holdingsBody').innerHTML, /TEST/);
  assert.equal(node('publicDataFreshness').textContent,
    'Holdings as of US 2026-11-25 / DK 2026-12-08 · Prices through 2026-12-17 · Performance through 2026-12-16');
});

test('second failure ends retry and an account change cancels a pending retry', async () => {
  for (const change of [true, false]) {
    const {requests, timers, node, context} = dashboard();
    snapshots(requests)[0].resolve({ok: false, status: 503});
    await flush();
    if (change) vm.runInContext('selectAccount("dk")', context);
    timers.shift()();
    await flush();
    assert.equal(snapshots(requests).length, 2);
    if (change) {
      assert.match(snapshots(requests)[1].url, /account=dk/);
    } else {
      snapshots(requests)[1].resolve({ok: false, status: 503});
      await flush();
      assert.match(node('accountStatus').textContent, /Could not load Combined/);
      assert.equal(timers.length, 0);
    }
  }
});

test('public stamps use content dates and Copenhagen fetch time across daylight saving', () => {
  const {context} = dashboard();
  assert.equal(context.window.publicUpdatedStamp(['2026-12-14', '', '2026-12-17', '2026-12-15']), 'Updated 2026-12-17');
  assert.equal(context.window.publicUpdatedStamp([]), 'Update date unavailable');
  const stamp = date => context.watchlistStamp([{market: {fetched_at: date, price_as_of: '2026-01-01'}}]);
  assert.match(stamp('2026-12-17T15:00:00Z'), /16:00.*Europe\/Copenhagen/);
  assert.match(stamp('2026-07-17T15:00:00Z'), /17:00.*Europe\/Copenhagen/);
});
