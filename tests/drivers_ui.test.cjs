const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
function setup() {
  const note = {};
  const ctx = vm.createContext({document:{getElementById:()=>note}});
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/static/drivers_ui.js'),'utf8'),ctx);
  return {ui:ctx.PerformanceDrivers,note};
}
test('top contributors and detractors are distinct and bounded',()=>{
  const {ui}=setup();
  const rows=Array.from({length:15},(_,i)=>({ticker:'T'+i,contribution_pp:i-7}));
  const selected=ui.selected(rows);
  assert.equal(selected.length,10);
  assert.equal(new Set(selected.map(row=>row.ticker)).size,10);
  assert.equal(selected[0].contribution_pp,7);
  assert.ok(selected.some(row=>row.contribution_pp===-7));
});
test('empty and changed selections clear stale bars and use percentage points',()=>{
  const {ui,note}=setup();let cleared=0,chart;
  const options={chartId:'chart',noteId:'note',period:'1M',draw:(...args)=>chart=args,clear:()=>cleared++};
  ui.render({drivers:[{ticker:'A',contribution_pp:1.5}],drivers_note:'Verified dates'},options);
  assert.equal(cleared,1);assert.ok(note.textContent.includes('percentage points'));
  assert.equal(chart[2].datasets[0].data[0],1.5);
  ui.render({drivers:[],drivers_note:'Unavailable'},options);
  assert.equal(cleared,2);assert.equal(note.textContent,'Unavailable');
});
test('explains which visible contributions are omitted from the price ranking', () => {
  const {ui, note} = setup();
  const options = {chartId: 'chart', noteId: 'note', period: '1M', draw() {}, clear() {}};
  const drivers = [{ticker: 'MU', contribution_pp: 1.5}, {ticker: 'ZETA', contribution_pp: -0.5}];
  ui.render({drivers, missing_tickers: ['MU', 'FPS', 'ZETA']}, options);
  assert.match(note.textContent, /Holdings history supports contribution estimates for MU, ZETA/);
  assert.doesNotMatch(note.textContent, /FPS/);
  ui.render({drivers, missing_tickers: ['FPS']}, options);
  assert.doesNotMatch(note.textContent, /omitted from the price ranking/);
});

test('waterfall keeps eight gains and four largest losses, reconciling Other to portfolio return', () => {
  const {ui} = setup();
  const drivers = [9,8,7,6,5,4,3,2,1,-1,-2,-3,-4,-5,-9].map((contribution_pp, i) =>
    ({ticker: 'T' + i, contribution_pp}));
  const {bars, grouped} = ui.waterfall({drivers, performance: [{value: 0}, {value: 21.001}], drivers_total_pp: 21});
  assert.equal(bars.length, 14);
  assert.deepEqual(Array.from(grouped, row => row.contribution_pp), [1,-1,-2]);
  assert.equal(bars.find(bar => bar.label === 'Other').value.toFixed(3), '-1.999');
  let sum = 0;
  for (const bar of bars.slice(0, -1)) {
    assert.equal(bar.start, sum);
    sum += bar.value;
    assert.equal(bar.end, sum);
  }
  assert.ok(Math.abs(sum - bars.at(-1).end) < 1e-9);
  assert.equal(bars.at(-1).start, 0);
  assert.equal(bars.at(-1).end, 21.001);
});

test('short waterfall sorts all contributors and respects a separate attribution window', () => {
  const {ui} = setup();
  const info = {
    drivers: [{ticker: 'A', contribution_pp: -4}, {ticker: 'B', contribution_pp: 1}],
    gainers_window: {from: '2026-01-02', through: '2026-01-05'},
    performance: [{date: '2026-01-02', value: 0}, {date: '2026-01-06', value: 8}],
    drivers_total_pp: -3
  };
  assert.deepEqual(Array.from(ui.waterfall(info).bars, bar => bar.value), [1,-4,-3]);
  assert.equal(ui.waterfall({...info, drivers_total_pp: 10}), null);
});
