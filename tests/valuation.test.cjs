const test = require('node:test');
const assert = require('node:assert');
const {calculate, valid} = require('../web/static/valuation.js');

test('matches the worked example', () => {
  const r = calculate({price: 173.78, eps: 8.13, growth: 12, multiple: 25, required: 17});
  assert.equal(r.ret.toFixed(2), '15.56');
  assert.equal(r.entry.toFixed(2), '163.38');
  assert.equal(r.needed.toFixed(1), '13.4');
});

test('losses are rejected', () => {
  assert.equal(valid({price: 10, eps: -1, growth: 5, multiple: 20, required: 10}), false);
});

test('EPS growth needs profits at both ends', () => {
  const {epsGrowth} = require('../web/static/valuation.js');
  assert.equal(epsGrowth([{end: '2023-12-31', eps: 4}, {end: '2025-12-31', eps: 9}]).toFixed(0), '50');
  assert.equal(epsGrowth([{end: '2023-12-31', eps: -1}, {end: '2025-12-31', eps: 9}]), null);
});

test('trailing EPS far above every full year is flagged', () => {
  const {unusualEps, median, checkLink} = require('../web/static/valuation.js');
  const alphabet = [5.8, 8.04, 10.8].map(eps => ({eps}));
  assert.equal(unusualEps(19.12, alphabet), true);
  assert.equal(unusualEps(11.5, alphabet), false);
  assert.equal(unusualEps(5, []), false);
  const micron = [-5.34, 0.7, 7.59, 74.33].map(eps => ({eps}));
  assert.equal(unusualEps(75, micron), true);
  assert.equal(median([30, 10, 20, 24]), 22);
  assert.equal(checkLink('GOOG'), 'https://stockanalysis.com/stocks/goog/financials/');
  assert.equal(checkLink('NOVO-B.CO'), 'https://stockanalysis.com/quote/cph/NOVO.B/financials/');
});
