const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function load(context, file) {
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/static', file), 'utf8'), context);
}

test('CAGR compounds matched portfolio growth and hides partial years and short selections', () => {
  const context = vm.createContext({});
  load(context, 'cagr.js');
  const label = {};
  const history = [{date: '2025-12-31', value: 0}, {date: '2027-12-31', value: 21}];
  context.renderCagr(label, 'ALL', history);
  assert.equal(label.hidden, false);
  assert.equal(label.textContent, 'CAGR +10.0% per year');
  for (const period of ['1D', '1W', '1M', '3M', '6M']) {
    context.renderCagr(label, period, history);
    assert.equal(label.hidden, true);
    assert.equal(label.textContent, '');
  }
  for (const period of ['SINCE2026', '1Y', '3Y']) {
    context.renderCagr(label, period, [history[0], {date: '2026-12-30', value: -5}]);
    assert.equal(label.hidden, true);
    context.renderCagr(label, period, [history[0], {date: '2026-12-31', value: -5}]);
    assert.equal(label.textContent, 'CAGR -5.0% per year');
  }
  context.renderCagr(label, 'ALL', [{date:'2023-03-01',value:0}, {date:'2024-02-29',value:10}]);
  assert.equal(label.hidden, true);
});

function privateDashboard() {
  const nodes = new Map();
  function node(selector) {
    if (selector.includes('details[open]')) return null;
    if (!nodes.has(selector)) nodes.set(selector, {
      classList: {toggle() {}, add() {}}, addEventListener() {}, querySelector() {return null;}
    });
    return nodes.get(selector);
  }
  const tabs = ['overview', 'watchlist'].map(tab => ({...node(tab), dataset: {tab}}));
  const pending = [];
  const context = vm.createContext({
    sessionStorage: {getItem() {}, removeItem() {}}, setTimeout() {},
    document: {querySelector: node, querySelectorAll: selector => selector === '.tab' ? tabs : []},
    fetch(url) {
      if (url === '/api/watchlist') return new Promise(resolve => pending.push(resolve));
      return response({events: []});
    }
  });
  context.window = context;
  load(context, 'watchlist_ui.js');
  load(context, 'app.js');
  vm.runInContext('authenticated = true', context);
  return {node, tabs, pending};
}

function response(data, revision) {
  return {ok: true, headers: {get: () => revision}, json: async () => data};
}

test('private watchlist displays cached rows before refresh and drops late data after logout', async () => {
  const {node, tabs, pending} = privateDashboard();
  const rows = node('#watchlist-rows');
  const first = tabs[1].onclick();
  assert.match(rows.innerHTML, /Loading watchlist/);
  pending.shift()(response({FIRST: {}}, 'first'));
  await first;
  assert.match(rows.innerHTML, /FIRST/);
  await tabs[0].onclick();
  const refresh = tabs[1].onclick();
  assert.equal(pending.length, 1);
  assert.match(rows.innerHTML, /FIRST/);
  pending.shift()(response({SECOND: {}}, 'second'));
  await refresh;
  assert.match(rows.innerHTML, /SECOND/);
  assert.match(node('#watchlist-status').textContent, /refreshed/);
  const late = tabs[1].onclick();
  node('#logout').onclick();
  pending.shift()(response({LATE: {}}, 'late'));
  await late;
  assert.doesNotMatch(rows.innerHTML, /FIRST|SECOND|LATE/);
  assert.equal(node('#watchlist-status').textContent, '');
});
