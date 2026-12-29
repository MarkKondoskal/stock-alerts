// The cash flow model inside the Valuation tab.
(function (root) {
  const YEARS = 10, FULL = 5; // your growth for five years, then it slows to the long-term rate
  function growthIn(year, growth, terminal) {
    return year <= FULL ? growth : growth + (terminal - growth) * (year - FULL) / (YEARS - FULL);
  }
  // Free cash flow is after interest, so this is the value of the shares: debt is not subtracted again.
  function value({fcf, growth, terminal, required}) {
    const r = required / 100, t = terminal / 100;
    let flow = fcf, early = 0;
    for (let year = 1; year <= YEARS; year++) {
      flow *= 1 + growthIn(year, growth, terminal) / 100;
      early += flow / Math.pow(1 + r, year);
    }
    const later = flow * (1 + t) / (r - t) / Math.pow(1 + r, YEARS);
    return {total: early + later, laterShare: later / (early + later)};
  }
  const valid = v => [v.fcf, v.growth, v.terminal, v.required].every(Number.isFinite) &&
    v.fcf > 0 && v.growth > -100 && v.terminal > -100 && v.required > v.terminal;
  // The growth in years 1 to 5 at which the business is worth `target`. Null outside -50% to 200%.
  function neededGrowth(target, v) {
    let low = -50, high = 200;
    if (!(target > 0) || value({...v, growth: low}).total > target || value({...v, growth: high}).total < target) return null;
    for (let i = 0; i < 60; i++) {
      const middle = (low + high) / 2;
      if (value({...v, growth: middle}).total < target) low = middle; else high = middle;
    }
    return (low + high) / 2;
  }
  // Places to start from, with stock pay taken off when asked.
  function starts(data, afterStockPay) {
    const net = row => row.fcf - (afterStockPay ? row.stock_pay || 0 : 0);
    const rows = data.rows, last = rows[rows.length - 1], list = [];
    if (data.latest) list.push({key: 'latest', label: 'Last 12 months', fcf: net(data.latest)});
    if (last) list.push({key: 'year', label: 'Last full year', fcf: net(last)});
    if (rows.length >= 3) list.push({key: 'average', label: `${rows.length}-year average`, fcf: rows.reduce((sum, r) => sum + net(r), 0) / rows.length});
    return list;
  }
  function pastGrowth(rows) {
    if (rows.length < 2) return null;
    const first = rows[0], last = rows[rows.length - 1];
    const years = (Date.parse(last.end) - Date.parse(first.end)) / (365.25 * 864e5);
    if (!(first.fcf > 0 && last.fcf > 0 && years > 0.5)) return null;
    return (Math.pow(last.fcf / first.fcf, 1 / years) - 1) * 100;
  }
  function warnings(data, options) {
    const list = [], recent = data.latest || data.rows[data.rows.length - 1];
    const start = options[0], average = options.find(o => o.key === 'average');
    if (data.group === 'check') list.push('This is a financial or property company. For lenders and property funds, free cash flow says little and P/E is usually the better model. For card networks it works fine.');
    if (recent.operating > 0 && -recent.capex > recent.operating / 2) list.push(`Investment takes ${Math.round(-recent.capex / recent.operating * 100)}% of operating cash flow right now, so free cash flow may be far from normal. Consider the average, or type in what you expect in a normal year.`);
    if (start && start.fcf <= 0 && options.some(o => o.fcf > 0)) list.push(`${start.label} is not positive after stock pay, so this starts from another period.`);
    if (start && average && average.fcf > 0 && start.fcf > 2 * average.fcf) list.push('Free cash flow now is more than twice the average of earlier years. Check for a cycle peak before you grow it.');
    if ([...data.rows, data.latest].some(r => r && r.stock_pay === null)) list.push('Yahoo is missing stock pay for one or more periods, so it is not taken off there.');
    if (data.rate !== 1) list.push(`Reported in ${data.reports_in}, converted to ${data.currency} at today's rate, also for earlier years.`);
    if ([...data.rows, data.latest].some(r => r && r.interest_moved)) list.push('This company books interest outside operating cash flow. It is included here, so free cash flow differs slightly from other sites.');
    return list;
  }
  if (typeof module !== 'undefined') module.exports = {value, valid, neededGrowth, starts, pastGrowth, warnings};
  if (!root.document) return;

  let ids = 0;
  // With `manual`, visitors can type in the figures a lookup would have loaded.
  function build({element, button, muted, onRequired, onPrice, manual = false}) {
    const round = (n, places = 1) => Number(n.toFixed(places));
    let data = null, price = 0, currency = '', scale = 1e9, chosen = null, typed = false;
    const inputs = {}, sliders = {}, cases = {}, rows = {};

    const notice = element('ul', {className: 'valuation-warnings', hidden: true});
    const empty = muted('');
    empty.classList.add('valuation-hint');
    const fields = element('div', {className: 'valuation-card'}, element('h3', {textContent: 'Your assumptions'}));
    const chips = element('div', {className: 'valuation-chips'});
    const growthChips = element('div', {className: 'valuation-chips'});
    const labels = {};
    for (const [key, label, start, range] of [['price', 'Share price', ''], ['shares', 'Shares outstanding (billion)', ''], ['fcf', 'Free cash flow to start from', ''],
      ['growth', 'Growth per year, years 1 to 5 (%)', 10, [-20, 50, 0.5]],
      ['terminal', 'Growth per year after year 10 (%)', 3, [0, 5, 0.25]],
      ['required', 'Return you want per year (%)', 10, [0, 30, 0.5]]]) {
      const id = `cash-flow-${key}-${ids++}`;
      const input = inputs[key] = element('input', {id, type: 'number', step: 'any', inputMode: 'decimal', value: start});
      const changed = () => {
        if (key === 'fcf') chosen = 'own';
        if (key === 'required') onRequired(input.value);
        if (key === 'price') onPrice?.(input.value);
        draw();
      };
      input.oninput = () => { if (range) sliders[key].value = input.value; changed(); };
      labels[key] = element('label', {htmlFor: id, textContent: label});
      const row = rows[key] = element('div', {className: 'valuation-field'}, labels[key], input);
      if (range) {
        const slider = sliders[key] = element('input', {type: 'range', min: range[0], max: range[1], step: range[2]});
        slider.value = start;
        slider.setAttribute('aria-label', label + ' slider');
        slider.oninput = () => { input.value = slider.value; changed(); };
        row.append(slider);
      }
      if (key === 'fcf') row.append(chips);
      if (key === 'growth') row.append(growthChips);
      fields.append(row);
    }
    const stockPay = element('input', {type: 'checkbox', checked: true});
    stockPay.onchange = () => { choose(chosen); draw(); };
    const stockPayRow = element('label', {className: 'valuation-check'}, stockPay, 'Count stock pay as a cost');
    chips.after(stockPayRow);

    const verdict = element('p', {className: 'valuation-verdict'});
    const kpi = label => {
      const node = element('strong', {textContent: '—'});
      return [element('div', {}, element('span', {textContent: label}), node), node];
    };
    const [worthBox, worth] = kpi('Worth per share today');
    const [needBox, needed] = kpi('Growth the price needs');
    const [laterBox, later] = kpi('Value from after year 10');
    const reverse = muted(''), balance = muted('');
    const result = element('div', {className: 'valuation-card'}, element('h3', {textContent: 'What that gives you'}), verdict,
      element('div', {className: 'valuation-kpis'}, worthBox, needBox, laterBox), element('div', {className: 'valuation-notes'}, reverse, balance));

    const scenario = element('div', {className: 'valuation-cases'});
    for (const [name, title] of [['bear', 'Bear'], ['base', 'Base'], ['bull', 'Bull']]) {
      const outcome = element('strong'), detail = element('span', {className: 'valuation-muted'});
      const input = element('input', {type: 'number', step: 'any', disabled: name === 'base'});
      const item = cases[name] = {input, outcome, detail, edited: false};
      input.oninput = () => { item.edited = true; draw(); };
      scenario.append(element('div', {className: 'valuation-case'}, element('h4', {textContent: title}),
        element('label', {}, element('span', {textContent: 'Growth %, years 1 to 5'}), input), outcome, detail));
    }
    const scenarios = element('div', {className: 'valuation-card'}, element('h3', {textContent: 'If you are wrong, and if you are right'}),
      muted('Bear and bull start 6 points below and above your base. Change them to what you think could happen.'), scenario);

    const table = element('table', {className: 'valuation-flows'});
    const pastText = muted('');
    const past = element('div', {className: 'valuation-card'}, element('h3', {textContent: 'Where the cash went'}), pastText,
      element('div', {className: 'valuation-scroll'}, table));
    const body = element('div', {}, element('div', {className: 'valuation-columns'}, fields, result), scenarios, past);
    const host = element('div', {}, notice, empty, body);

    const number = key => inputs[key].value === '' ? NaN : Number(inputs[key].value);
    const read = () => ({fcf: number('fcf') * scale, growth: number('growth'), terminal: number('terminal'), required: number('required')});
    const money = n => `${currency} ${n.toLocaleString('en-US', {minimumFractionDigits: n < 1000 ? 2 : 0, maximumFractionDigits: n < 1000 ? 2 : 0})}`.trim();
    const unit = () => `${data.currency} ${scale === 1e9 ? 'billion' : 'million'}`;
    const amount = n => (n / scale).toLocaleString('en-US', {minimumFractionDigits: 1, maximumFractionDigits: 1});
    const perShare = total => total / data.shares * data.unit;

    function set(key, next) {
      inputs[key].value = next;
      if (sliders[key]) sliders[key].value = next;
    }
    function choose(key) {
      const options = starts(data, stockPay.checked);
      const pick = options.find(o => o.key === key);
      if (pick) { chosen = key; inputs.fcf.value = round(pick.fcf / scale, 2); }
      chips.replaceChildren(...options.map(o => {
        const chip = button(`${o.label}: ${amount(o.fcf)}`, () => { choose(o.key); draw(); }, 'valuation-chip');
        chip.setAttribute('aria-pressed', String(o.key === chosen));
        return chip;
      }));
    }

    function draw() {
      if (!data || data.group === 'blocked') return;
      for (const chip of chips.children) if (chosen === 'own') chip.setAttribute('aria-pressed', 'false');
      if (typed) { price = number('price'); data.shares = number('shares') * scale; }
      const v = read(), ok = valid(v) && price > 0 && data.shares > 0;
      for (const [name, step] of [['bear', -6], ['bull', 6]]) {
        if (!cases[name].edited && Number.isFinite(v.growth)) cases[name].input.value = round(Math.max(v.growth + step, -90));
      }
      cases.base.input.value = inputs.growth.value;
      scenarios.hidden = !ok;
      reverse.textContent = '';
      if (!ok) {
        worth.textContent = needed.textContent = later.textContent = '—';
        worth.className = '';
        verdict.textContent = v.fcf <= 0
          ? 'Free cash flow is not positive here, so there is nothing to grow. Pick another starting point, type in what you expect in a normal year, or use P/E.'
          : v.required <= v.terminal ? 'The return you want must be higher than the growth after year 10.' : `Fill in ${typed ? 'the numbers' : 'all four numbers'} to see your result.`;
        return;
      }
      const r = value(v), each = perShare(r.total), need = neededGrowth(price / data.unit * data.shares, v);
      worth.textContent = money(each);
      worth.className = each >= price ? 'valuation-hit' : 'valuation-miss';
      later.textContent = Math.round(r.laterShare * 100) + '%';
      needed.textContent = need === null ? 'Out of range' : need.toFixed(1) + '%';
      const gap = Math.abs(each / price - 1) * 100;
      verdict.textContent = each >= price
        ? `If you are right, it is worth ${gap.toFixed(0)}% more than the price of ${money(price)}.`
        : `If you are right, it is worth ${gap.toFixed(0)}% less than the price of ${money(price)}.`;
      reverse.textContent = need === null ? 'No growth rate between -50% and 200% matches today\'s price from this starting point.'
        : `Today's price needs free cash flow to grow ${need.toFixed(1)}% a year for five years, then slow to ${v.terminal}% by year 10. You assume ${v.growth}%.`;
      for (const name of ['bear', 'base', 'bull']) {
        const one = {...v, growth: cases[name].input.value === '' ? NaN : Number(cases[name].input.value)}, fine = valid(one);
        const at = fine ? perShare(value(one).total) : null;
        cases[name].outcome.textContent = fine ? money(at) : '—';
        cases[name].outcome.className = fine ? (at >= price ? 'valuation-hit' : 'valuation-miss') : '';
        cases[name].detail.textContent = fine ? `${at >= price ? '+' : ''}${((at / price - 1) * 100).toFixed(0)}% against the price` : '';
      }
    }

    function showTyped(next) {
      data = {shares: NaN, currency: '', unit: 1, group: ''};
      scale = 1e9;
      currency = next?.currency || '';
      set('price', next?.price ?? ''); set('shares', ''); set('fcf', ''); set('growth', 10); set('terminal', 3);
      labels.fcf.textContent = 'Free cash flow to start from (billion)';
      cases.bear.edited = cases.bull.edited = false;
      growthChips.replaceChildren();
      balance.textContent = '';
      empty.textContent = 'Use the same currency everywhere, and count every share class. Millions work too, if you use them for both shares and free cash flow. This model does not suit banks and insurers.';
      body.hidden = false;
      draw();
    }

    function show(next) {
      data = next?.cash_flow || null;
      notice.hidden = true;
      typed = manual && !data;
      rows.price.hidden = rows.shares.hidden = !typed;
      stockPayRow.hidden = chips.hidden = past.hidden = typed;
      if (typed) { showTyped(next); return; }
      const reason = !next ? 'Look up a company to use its cash flow.'
        : !data ? 'There are no cash flow figures in this lookup. Use P/E, or look it up again later.'
          : data.group === 'blocked' ? 'Banks and insurers handle other people\'s money, so free cash flow does not show what they earn. Use P/E for this one.' : '';
      empty.textContent = reason;
      body.hidden = Boolean(reason);
      if (reason) return;
      price = next.price;
      currency = next.currency;
      const all = [...data.rows, ...(data.latest ? [data.latest] : [])];
      scale = Math.max(...all.map(r => Math.abs(r.fcf))) >= 1e9 ? 1e9 : 1e6;
      labels.fcf.textContent = `Free cash flow to start from (${unit()})`;
      set('growth', 10); set('terminal', 3);
      cases.bear.edited = cases.bull.edited = false;
      stockPay.checked = true;
      const options = starts(data, true);
      choose((options.find(o => o.fcf > 0) || options[0]).key);
      const growth = pastGrowth(data.rows);
      growthChips.replaceChildren(...(growth === null ? [] : [button(`${data.rows[0].end.slice(0, 4)} to ${data.rows[data.rows.length - 1].end.slice(0, 4)}: ${round(growth)}`,
        () => { set('growth', round(growth)); draw(); }, 'valuation-chip')]));
      const list = warnings(data, options);
      notice.replaceChildren(...list.map(text => element('li', {textContent: text})));
      notice.hidden = !list.length;
      balance.textContent = data.cash === null || data.debt === null ? ''
        : `Cash ${amount(data.cash)}, debt ${amount(data.debt)} (${unit()}). Not added or subtracted, because free cash flow is already after interest.`;
      pastText.textContent = `In ${unit()}, by the year the accounts end. ` + (growth === null ? 'Past growth is not meaningful here, because of negative years or too little history.' : `Free cash flow grew ${round(growth)}% a year.`);
      const line = (label, pick, strong) => element('tr', {className: strong ? 'valuation-total' : ''}, element('th', {textContent: label}), ...all.map(r => {
        const n = pick(r);
        return element('td', {textContent: n === null ? '—' : amount(n), className: strong && n < 0 ? 'valuation-loss' : ''});
      }));
      table.replaceChildren(element('tr', {}, element('th'), ...all.map(r => element('th', {textContent: r === data.latest ? 'Last 12m' : r.end.slice(0, 4)}))),
        line('Operating cash flow', r => r.operating), line('Investment (capex)', r => r.capex), line('Free cash flow', r => r.fcf, true),
        line('Stock pay', r => r.stock_pay === null ? null : -r.stock_pay), line('After stock pay', r => r.fcf - (r.stock_pay || 0), true));
      draw();
    }
    show(null);
    return {host, show, setRequired(next) { set('required', next); draw(); },
      setPrice(next) { if (typed) { set('price', next); draw(); } }};
  }
  root.CashFlow = {build};
})(typeof window === 'undefined' ? globalThis : window);
