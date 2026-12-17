const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/static/holdings_risk.js'), 'utf8'), context);
const risk = vm.runInContext('HoldingsRisk', context);
const near = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-9, actual + ' vs ' + expected);

test('drawdown uses wealth relative to each running peak and resets on recovery', () => {
  const values = [0, 25, 0, 25, 50, 35];
  const expected = [0, 0, -20, 0, 0, -10];
  risk.drawdowns(values).forEach((value, i) => near(value, expected[i]));
  const series = values.concat(Array(14).fill(50));
  near(risk.metrics(series, series).maxDrawdown, -20);
});

test('ten +2% days alternating with ten flat days give annualised sample volatility and Sharpe', () => {
  const levels = [0];
  for (let i = 1; i <= 10; i++) {
    const value = 100 * (1.02 ** i - 1);
    levels.push(value, value);
  }
  const stats = risk.metrics(levels, levels);
  const deviation = Math.sqrt(20 * 0.01 ** 2 / 19);
  near(stats.volatility, 100 * deviation * Math.sqrt(252));
  near(stats.sharpe, 0.01 / deviation * Math.sqrt(252));
  assert.equal(stats.beta.toFixed(2), '1.00');
});

test('risk requires 20 matched daily observations and guards undefined ratios', () => {
  const short = Array(19).fill(0);
  const flat = [...short, 0];
  assert.equal(risk.metrics(short, short), null);
  assert.equal(risk.metrics(flat, short), null);
  assert.equal(risk.metrics([null, ...short], flat), null);
  assert.equal(risk.metrics(flat, flat).sharpe, null);
  assert.equal(risk.metrics(flat, flat).beta, null);
});
