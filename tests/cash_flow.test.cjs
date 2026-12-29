const test = require('node:test');
const assert = require('node:assert');
const {value, valid, neededGrowth, starts, pastGrowth, warnings} = require('../web/static/cash_flow.js');
const row = (end, fcf, stock_pay = 0, operating = 200, capex = -10) => ({end, fcf, stock_pay, operating, capex, interest_moved: false});

test('steady growth matches the textbook formula', () => {
  const r = value({fcf: 100, growth: 3, terminal: 3, required: 10});
  assert.equal(r.total.toFixed(6), (103 / 0.07).toFixed(6));
});

test('the growth the price needs gives back the price', () => {
  const v = {fcf: 46.5, growth: 15, terminal: 3, required: 10};
  const need = neededGrowth(3463.83, v);
  assert.equal(need.toFixed(1), '33.6');
  assert.ok(Math.abs(value({...v, growth: need}).total - 3463.83) < 1e-6);
  assert.equal(neededGrowth(1e9, v), null);
  assert.equal(value(v).laterShare.toFixed(2), '0.58');
});

test('losses and a return below long-term growth are rejected', () => {
  const v = {fcf: 10, growth: 5, terminal: 3, required: 10};
  assert.equal(valid(v), true);
  assert.equal(valid({...v, fcf: -1}), false);
  assert.equal(valid({...v, required: 3}), false);
  assert.equal(valid({...v, growth: NaN}), false);
});

test('starting points take off stock pay only when asked', () => {
  const data = {rows: [row('2023-12-31', 60, 10), row('2024-12-31', 70, null), row('2025-12-31', 80, 20)], latest: row('2026-09-30', 20, 30)};
  assert.deepEqual(starts(data, true).map(o => o.fcf), [-10, 60, 60]);
  assert.deepEqual(starts(data, false).map(o => o.fcf), [20, 80, 70]);
});

test('past growth needs positive cash flow at both ends', () => {
  assert.equal(pastGrowth([row('2023-12-31', 100), row('2025-12-31', 144)]).toFixed(0), '20');
  assert.equal(pastGrowth([row('2023-12-31', -1), row('2025-12-31', 144)]), null);
});

test('heavy investment and cycle peaks are flagged', () => {
  const data = {rows: [row('2023-12-31', 1), row('2024-12-31', 1), row('2025-12-31', 60, 0, 200, -140)], latest: null, group: '', rate: 1};
  const text = warnings(data, [{key: 'year', fcf: 60}, {key: 'average', fcf: 20}]).join(' ');
  assert.match(text, /takes 70%/);
  assert.match(text, /cycle peak/);
  assert.match(warnings(data, [{key: 'latest', label: 'Last 12 months', fcf: -5}, {key: 'year', fcf: 60}]).join(' '), /Last 12 months is not positive/);
  assert.deepEqual(warnings({...data, rows: [row('2025-12-31', 60)]}, [{key: 'year', fcf: 60}]), []);
});
