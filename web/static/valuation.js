(function (root) {
  const YEARS = 5;
  const future = (eps, growth, multiple) => eps * Math.pow(1 + growth / 100, YEARS) * multiple;
  const annual = (end, price) => (Math.pow(end / price, 1 / YEARS) - 1) * 100;
  const valid = v => [v.price, v.eps, v.multiple].every(n => Number.isFinite(n) && n > 0) &&
    [v.growth, v.required].every(n => Number.isFinite(n) && n > -100);
  function calculate(v) {
    const end = future(v.eps, v.growth, v.multiple);
    const discount = Math.pow(1 + v.required / 100, YEARS);
    return {end, ret: annual(end, v.price), entry: end / discount,
      needed: (Math.pow(v.price * discount / (v.eps * v.multiple), 1 / YEARS) - 1) * 100};
  }
  // Yearly EPS growth from the first to the last year; needs profits at both ends.
  function epsGrowth(rows) {
    if (rows.length < 2) return null;
    const first = rows[0], last = rows[rows.length - 1];
    const years = (Date.parse(last.end) - Date.parse(first.end)) / (365.25 * 864e5);
    if (!(first.eps > 0 && last.eps > 0 && years > 0.5)) return null;
    return (Math.pow(last.eps / first.eps, 1 / years) - 1) * 100;
  }
  function median(values) {
    const sorted = [...values].sort((a, b) => a - b), mid = sorted.length >> 1;
    return sorted.length ? (sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2) : null;
  }
  // Earnings far above earlier years often mean one-off gains or a cycle peak.
  function unusualEps(eps, rows) {
    const years = rows.map(r => r.eps), latest = years[years.length - 1], best = Math.max(...years);
    const before = Math.max(...years.slice(0, -1));
    if (!years.length || !(eps > 0)) return false;
    return (best > 0 && eps > 1.4 * best) || (years.length > 2 && latest > 0 && latest > 2 * Math.max(before, 0));
  }
  function checkLink(ticker) {
    if (/^[A-Z]{1,5}$/.test(ticker)) return `https://stockanalysis.com/stocks/${ticker.toLowerCase()}/financials/`;
    const danish = /^([A-Z0-9-]+)\.CO$/.exec(ticker);
    if (danish) return `https://stockanalysis.com/quote/cph/${danish[1].replace('-', '.')}/financials/`;
    return 'https://stockanalysis.com/';
  }
  if (typeof module !== 'undefined') module.exports = {calculate, valid, epsGrowth, median, unusualEps, checkLink};
  if (!root.document) return;

  const FIELDS = [
    {key: 'price', label: 'Share price', start: ''},
    {key: 'eps', label: 'EPS to start from', start: ''},
    {key: 'growth', label: 'EPS growth per year', unit: '%', start: 10, range: [-20, 50, 0.5]},
    {key: 'multiple', label: 'P/E in year 5', unit: '×', start: 20, range: [1, 60, 0.5]},
    {key: 'required', label: 'Return you want per year', unit: '%', start: 10, range: [0, 30, 0.5]}];
  const LOCAL = 'valuationViews', LOCAL_MODELS = 'valuationModels';
  const views = {};
  let ids = 0;

  function element(tag, props = {}, ...children) {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  }
  const button = (text, onclick, className = '') => element('button', {type: 'button', textContent: text, onclick, className});
  const muted = text => element('p', {className: 'valuation-muted', textContent: text});
  const round = (n, places = 1) => Number(n.toFixed(places));
  const money = n => n.toLocaleString('en-US', {minimumFractionDigits: n < 1000 ? 2 : 0, maximumFractionDigits: n < 1000 ? 2 : 0});
  const tone = (value, wanted) => value >= wanted ? 'valuation-hit' : value >= 0 ? 'valuation-near' : 'valuation-miss';
  function svg(label, height) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    node.setAttribute('viewBox', `0 0 460 ${height}`);
    node.setAttribute('role', 'img');
    node.setAttribute('aria-label', label);
    return node;
  }
  function shape(parent, name, attributes, text = '') {
    const node = document.createElementNS('http://www.w3.org/2000/svg', name);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    node.textContent = text;
    parent.append(node);
  }
  function stored(key) {
    try { return JSON.parse(localStorage.getItem(key)) || {}; } catch { return {}; }
  }
  const localViews = () => stored(LOCAL);

  function build(mode) {
    const host = document.getElementById('valuation-' + mode);
    const own = mode === 'private';
    // `company` is the ticker the price and EPS on screen belong to.
    let saved = {}, currency = '', company = '', request = 0, data = null;
    const inputs = {}, sliders = {}, hints = {}, cases = {};

    const ticker = element('input', {placeholder: 'Ticker, e.g. GOOG or NOVO-B.CO', maxLength: 20, autocomplete: 'off', spellcheck: false});
    ticker.setAttribute('aria-label', 'Ticker');
    const find = element('button', {type: 'submit', textContent: 'Look up', className: 'valuation-primary'});
    const form = element('form', {className: 'valuation-search'}, ticker, find);
    const quick = element('div', {className: 'valuation-chips'});
    const status = element('p', {className: 'valuation-status'});
    status.setAttribute('role', 'status');
    const header = element('div', {className: 'valuation-card valuation-company', hidden: true});

    const fields = element('div', {className: 'valuation-card'}, element('h3', {textContent: 'Your assumptions'}));
    for (const {key, label, unit, start, range} of FIELDS) {
      const id = `valuation-${mode}-${key}-${ids++}`;
      const input = inputs[key] = element('input', {id, type: 'number', step: 'any', inputMode: 'decimal', value: start});
      input.oninput = () => {
        if (!range) company = symbol();
        if (range) sliders[key].value = input.value;
        if (key === 'required') cash?.setRequired(input.value);
        if (key === 'price') cash?.setPrice(input.value);
        draw();
        showPreference();
      };
      hints[key] = element('div', {className: 'valuation-chips'});
      const row = element('div', {className: 'valuation-field'},
        element('label', {htmlFor: id, textContent: unit ? `${label} (${unit})` : label}), input);
      if (range) {
        const slider = sliders[key] = element('input', {type: 'range', min: range[0], max: range[1], step: range[2]});
        slider.value = start;
        slider.setAttribute('aria-label', label + ' slider');
        slider.oninput = () => {
          input.value = slider.value;
          if (key === 'required') cash?.setRequired(input.value);
          draw();
        };
        row.append(slider);
      }
      row.append(hints[key]);
      fields.append(row);
    }

    const verdict = element('p', {className: 'valuation-verdict'});
    const kpi = label => {
      const value = element('strong', {textContent: '—'});
      return [element('div', {}, element('span', {textContent: label}), value), value];
    };
    const [retBox, ret] = kpi('Return per year');
    const [entryBox, entry] = kpi('Highest price to pay');
    const [needBox, needed] = kpi('EPS growth you need');
    const chart = svg('Projected share price over five years, with the bear to bull range', 210);
    const path = muted('');
    const result = element('div', {className: 'valuation-card'}, element('h3', {textContent: 'What that gives you'}),
      verdict, element('div', {className: 'valuation-kpis'}, retBox, entryBox, needBox), chart, path);

    const scenario = element('div', {className: 'valuation-cases'});
    for (const [name, title] of [['bear', 'Bear'], ['base', 'Base'], ['bull', 'Bull']]) {
      const outcome = element('strong'), price = element('span', {className: 'valuation-muted'});
      const box = element('div', {className: 'valuation-case'}, element('h4', {textContent: title}));
      const item = cases[name] = {outcome, price, edited: false};
      for (const [key, label] of [['growth', 'Growth %'], ['multiple', 'P/E']]) {
        const input = item[key] = element('input', {type: 'number', step: 'any', disabled: name === 'base'});
        input.oninput = () => { item.edited = true; draw(); };
        box.append(element('label', {}, element('span', {textContent: label}), input));
      }
      box.append(outcome, price);
      scenario.append(box);
    }
    const scenarios = element('div', {className: 'valuation-card'}, element('h3', {textContent: 'If you are wrong, and if you are right'}),
      muted('Bear and bull start as simple offsets from your base. Change them to what you think could happen.'), scenario);

    const past = element('div', {className: 'valuation-card', hidden: true});
    const table = element('table');
    const grid = element('div', {className: 'valuation-card'}, element('h3', {textContent: 'How much the guesses matter'}),
      muted('Return per year. Green meets the return you want, amber is a gain below it, red is a loss. The outlined cell is your base.'),
      element('div', {className: 'valuation-scroll'}, table));

    const note = element('textarea', {rows: 3, maxLength: 2000, placeholder: 'Why these numbers? What would change your mind?'});
    note.setAttribute('aria-label', 'Note');
    const buttons = element('div', {className: 'valuation-actions'}, button('Save view', () => save(false), 'valuation-primary'));
    if (own) buttons.append(button('Save and alert me at the highest price to pay', () => save(true)));
    const saveStatus = element('p', {className: 'valuation-status'});
    saveStatus.setAttribute('role', 'status');
    const list = element('div', {className: 'valuation-saved'});
    const store = element('div', {className: 'valuation-card'}, element('h3', {textContent: 'Save your reasoning'}), note, buttons, saveStatus, list,
      muted(own ? 'Views and notes stay in your private data repository. A price target you add also shows on your public Watchlist.' : 'Saved in this browser only. Nobody else can see it.'));

    const earnings = element('div', {}, element('div', {className: 'valuation-columns'}, fields, result), scenarios, past, grid, store);
    const INTRO = {pe: 'What would you earn over five years if you are right? Based on earnings and P/E, without dividends. A calculator, not advice.',
      cash: 'What is the company worth today, based on the cash it makes over ten years and after? A calculator, not advice.'};
    const intro = muted(INTRO.pe);
    const cash = root.CashFlow ? root.CashFlow.build({element, button, muted, manual: !own,
      onRequired(value) { set('required', value); draw(); },
      onPrice(value) { set('price', value); company = symbol(); draw(); showPreference(); }}) : null;
    let model = 'pe', models = {};
    const picks = {pe: button('P/E', () => useModel('pe')), cash: button('Cash flow', () => useModel('cash'))};
    const prefer = button('', () => rememberModel(), 'valuation-chip');
    const modelStatus = element('span', {className: 'valuation-muted'});
    modelStatus.setAttribute('role', 'status');
    const choice = element('div', {className: 'valuation-models', hidden: !cash},
      element('div', {className: 'valuation-switch'}, picks.pe, picks.cash), prefer, modelStatus);
    choice.firstChild.setAttribute('role', 'group');
    choice.firstChild.setAttribute('aria-label', 'Valuation model');

    host.replaceChildren(element('h2', {textContent: 'Valuation'}), intro, form, quick, status, header, choice, earnings, ...(cash ? [cash.host] : []));

    const NAMES = {pe: 'P/E', cash: 'Cash flow'};
    function useModel(next) {
      model = cash ? next : 'pe';
      earnings.hidden = model !== 'pe';
      if (cash) cash.host.hidden = model !== 'cash';
      intro.textContent = INTRO[model];
      for (const name of Object.keys(picks)) picks[name].setAttribute('aria-pressed', String(name === model));
      modelStatus.textContent = '';
      showPreference();
    }
    function showPreference() {
      const mine = company && models[company];
      prefer.hidden = !company || mine === model;
      prefer.textContent = `Prefer ${NAMES[model]} for ${company}`;
      modelStatus.textContent = company && mine === model ? `Your model for ${company}` : '';
    }
    async function rememberModel() {
      const name = company, wanted = model;
      prefer.disabled = true;
      if (!own) {
        const next = {...models, [name]: wanted};
        try { localStorage.setItem(LOCAL_MODELS, JSON.stringify(next)); models = next; showPreference(); }
        catch { modelStatus.textContent = 'This browser would not save it.'; }
        prefer.disabled = false;
        return;
      }
      modelStatus.textContent = 'Saving…';
      let failed = '';
      try { models = (await root.api('/api/private/valuation-models/' + encodeURIComponent(name), {method: 'POST', body: JSON.stringify({model: wanted})})).models; }
      catch (error) { failed = error.message; }
      prefer.disabled = false;
      showPreference();
      if (failed) modelStatus.textContent = failed;
    }

    const read = () => Object.fromEntries(FIELDS.map(({key}) => [key, inputs[key].value === '' ? NaN : Number(inputs[key].value)]));
    const readCase = name => ({growth: cases[name].growth.value === '' ? NaN : Number(cases[name].growth.value), multiple: Number(cases[name].multiple.value)});
    const symbol = () => ticker.value.trim().toUpperCase();
    const priced = n => `${currency} ${money(n)}`.trim();
    function set(key, value) {
      inputs[key].value = value;
      if (sliders[key]) sliders[key].value = value;
    }

    function plot(base, bear, bull) {
      chart.replaceChildren();
      if (!base) return;
      const line = end => Array.from({length: YEARS + 1}, (_, i) => base.price * Math.pow(end / base.price, i / YEARS));
      const main = line(base.end), low = bear && line(bear), high = bull && line(bull);
      const top = Math.max(...main, ...(low || []), ...(high || [])) * 1.12;
      const x = i => 34 + i * 72, y = p => 180 - p / top * 165;
      const points = prices => prices.map((p, i) => `${x(i)},${y(p)}`);
      shape(chart, 'line', {x1: 20, x2: 440, y1: 180, y2: 180, class: 'valuation-axis'});
      if (low && high) shape(chart, 'polygon', {points: [...points(high), ...points(low).reverse()].join(' '), class: 'valuation-band'});
      shape(chart, 'polyline', {points: points(main).join(' '), class: 'valuation-line'});
      main.forEach((p, i) => {
        shape(chart, 'circle', {cx: x(i), cy: y(p), r: 3.5, class: 'valuation-dot'});
        shape(chart, 'text', {x: x(i), y: 198, 'text-anchor': 'middle'}, i ? `Year ${i}` : 'Now');
      });
      shape(chart, 'text', {x: x(0), y: y(main[0]) - 10, 'text-anchor': 'middle'}, money(main[0]));
      // Keep the end labels apart when the scenarios land close together.
      let last = Infinity;
      const ends = [[low, ''], [main, 'valuation-strong'], [high, '']].filter(([prices]) => prices)
        .map(([prices, className]) => [prices[YEARS], className]).sort((a, b) => a[0] - b[0]);
      for (const [price, className] of ends) {
        last = Math.min(y(price) + 4, last - 13);
        shape(chart, 'text', {x: x(YEARS) + 8, y: last, class: className}, price >= 1000 ? Math.round(price).toLocaleString('en-US') : price.toFixed(0));
      }
    }

    function draw() {
      const v = read(), ok = valid(v);
      table.replaceChildren();
      for (const [name, step, factor] of [['bear', -6, 0.75], ['bull', 6, 1.25]]) {
        if (cases[name].edited || !Number.isFinite(v.growth) || !(v.multiple > 0)) continue;
        cases[name].growth.value = round(Math.max(v.growth + step, -90));
        cases[name].multiple.value = round(v.multiple * factor);
      }
      cases.base.growth.value = inputs.growth.value;
      cases.base.multiple.value = inputs.multiple.value;
      const ends = {};
      scenarios.hidden = grid.hidden = !ok;
      for (const name of ['bear', 'base', 'bull']) {
        const one = {...v, ...(name === 'base' ? {} : readCase(name))};
        const fine = ok && valid(one);
        ends[name] = fine ? future(one.eps, one.growth, one.multiple) : null;
        const yearly = fine ? annual(ends[name], v.price) : null;
        cases[name].outcome.textContent = fine ? yearly.toFixed(1) + '% a year' : '—';
        cases[name].outcome.className = fine ? tone(yearly, v.required) : '';
        cases[name].price.textContent = fine ? `${priced(ends[name])} in year 5` : '';
      }
      if (!ok) {
        ret.textContent = entry.textContent = needed.textContent = '—';
        ret.className = '';
        verdict.textContent = inputs.eps.value !== '' && v.eps <= 0
          ? 'This company has no trailing profit, so a P/E method cannot value it. You could enter the EPS you expect in a normal year.'
          : 'Fill in the price and EPS to see your result.';
        path.textContent = '';
        plot(null);
        return;
      }
      const r = calculate(v);
      ret.textContent = r.ret.toFixed(1) + '%';
      ret.className = tone(r.ret, v.required);
      entry.textContent = priced(r.entry);
      needed.textContent = r.needed.toFixed(1) + '%';
      verdict.textContent = r.ret >= v.required
        ? `If you are right, ${priced(v.price)} gives you more than the ${v.required}% you want.`
        : `At ${priced(v.price)} you fall short of the ${v.required}% you want. The price would need to drop ${((1 - r.entry / v.price) * 100).toFixed(0)}%.`;
      path.textContent = `EPS would go from ${money(v.eps)} to ${money(v.eps * Math.pow(1 + v.growth / 100, YEARS))}. The line is an even path to year 5, not a forecast of each year.`;
      plot({price: v.price, end: r.end}, ends.bear, ends.bull);
      const growths = [-8, -4, 0, 4, 8].map(d => v.growth + d).filter(g => g > -100);
      const multiples = [0.6, 0.8, 1, 1.2, 1.4].map(f => f === 1 ? v.multiple : round(v.multiple * f));
      table.append(element('tr', {}, element('th', {textContent: 'Growth \\ P/E'}),
        ...multiples.map(m => element('th', {textContent: `${m}×`}))));
      for (const g of growths) table.append(element('tr', {}, element('th', {textContent: round(g) + '%'}),
        ...multiples.map((m, i) => {
          const a = annual(future(v.eps, g, m), v.price);
          return element('td', {textContent: a.toFixed(1) + '%',
            className: tone(a, v.required) + (g === v.growth && i === 2 ? ' valuation-now' : '')});
        })));
    }

    // Show where a guess could come from, next to the guess.
    function showCompany(next) {
      data = next;
      for (const key of Object.keys(hints)) hints[key].replaceChildren();
      header.hidden = past.hidden = !data;
      header.replaceChildren();
      past.replaceChildren();
      if (!data) return;
      const rows = data.history || [], warnings = [];
      const facts = [`P/E now ${data.pe ? round(data.pe) : '—'}`];
      if (data.forward_pe) facts.push(`forward P/E ${round(data.forward_pe)}`);
      // History in another currency must not be compared with, or used as, EPS.
      const same = !data.currency_warning, strange = same && unusualEps(data.eps, rows);
      if (strange) warnings.push(`EPS over the last 12 months (${round(data.eps, 2)}) is far above the company's earlier years. Check for one-off gains or a cycle peak before you grow it for five years.`);
      if (!(data.eps > 0)) warnings.push('No trailing profit, so the P/E model does not fit as it is.');
      if (data.currency_warning) warnings.push(`It trades in ${data.currency} but reports in ${data.reports_in}. Check that the EPS is in ${data.currency}. The history below is in ${data.reports_in}.`);
      if (data.pe_warning) warnings.push("Price divided by EPS does not match the provider's own P/E. Check the EPS.");
      if (data.split_warning) warnings.push('The shares were split in this period, so check that older EPS is adjusted for it.');
      if (data.old) warnings.push(`Could not refresh. These numbers are from ${String(data.fetched_at).slice(0, 10)}.`);
      if (data.snapshot) warnings.push('Live lookup failed. These are the saved watchlist numbers, with EPS worked out from price and P/E.');
      header.append(element('div', {}, element('h3', {textContent: data.name}),
        muted(`${data.ticker} · ${facts.join(' · ')} · ${data.snapshot ? 'saved watchlist data' : 'Yahoo Finance, may be delayed'}`)),
        element('strong', {textContent: priced(data.price)}),
        element('a', {href: checkLink(data.ticker), target: '_blank', rel: 'noopener noreferrer', textContent: 'Check on stockanalysis.com ↗'}));
      if (warnings.length) header.append(element('ul', {className: 'valuation-warnings'}, ...warnings.map(text => element('li', {textContent: text}))));

      const hint = (key, label, value) => hints[key].append(button(`${label}: ${value}`, () => { set(key, value); draw(); }, 'valuation-chip'));
      if (data.eps > 0) hint('eps', 'Last 12 months', data.eps);
      const profits = rows.filter(r => r.eps > 0);
      if (same && rows.length && rows[rows.length - 1].eps > 0) hint('eps', 'Last full year', rows[rows.length - 1].eps);
      if (same && rows.length >= 3 && profits.length === rows.length) hint('eps', `${rows.length}-year average`, round(rows.reduce((sum, r) => sum + r.eps, 0) / rows.length, 2));
      const growth = epsGrowth(rows), multiples = rows.map(r => r.pe).filter(n => n > 0);
      if (growth !== null) hint('growth', `${rows[0].end.slice(0, 4)} to ${rows[rows.length - 1].end.slice(0, 4)}`, round(growth));
      if (multiples.length >= 2) hint('multiple', 'Past middle', round(median(multiples)));
      if (data.pe > 0) hint('multiple', 'Now', round(data.pe));

      past.append(element('h3', {textContent: 'What has happened before'}));
      if (!rows.length) { past.append(muted('No earnings history available. Use the link above to look it up.')); return; }
      past.append(muted([growth === null ? 'EPS growth is not meaningful here, because of losses or too little history.' : `EPS grew ${round(growth)}% a year.`,
        multiples.length ? `P/E at year ends was ${Math.min(...multiples)} to ${Math.max(...multiples)}.` : ''].join(' ')));
      const bars = [...rows.map(r => ({label: r.end.slice(0, 7), eps: r.eps, pe: r.pe}))];
      if (same && Number.isFinite(data.eps)) bars.push({label: 'Last 12m', eps: round(data.eps, 2), pe: data.pe && round(data.pe), latest: true});
      const drawing = svg('EPS by year: ' + bars.map(b => `${b.label} ${b.eps}`).join(', '), 190);
      const high = Math.max(0, ...bars.map(b => b.eps)), low = Math.min(0, ...bars.map(b => b.eps));
      const y = value => 22 + (high - value) / ((high - low) || 1) * 118, width = 440 / bars.length;
      bars.forEach((bar, i) => {
        const x = 10 + i * width, middle = x + width / 2;
        shape(drawing, 'rect', {x: x + width * 0.22, width: width * 0.56, y: Math.min(y(0), y(bar.eps)), height: Math.max(1, Math.abs(y(bar.eps) - y(0))), rx: 3,
          class: bar.eps < 0 ? 'valuation-bar-loss' : bar.latest ? 'valuation-bar-latest' : 'valuation-bar'});
        shape(drawing, 'text', {x: middle, y: Math.min(y(0), y(bar.eps)) - 6, 'text-anchor': 'middle', class: 'valuation-strong'}, bar.eps);
        shape(drawing, 'text', {x: middle, y: 164, 'text-anchor': 'middle'}, bar.label);
        shape(drawing, 'text', {x: middle, y: 180, 'text-anchor': 'middle'}, bar.pe ? `P/E ${bar.pe}` : 'P/E —');
      });
      past.append(element('div', {className: 'valuation-history'}, drawing), muted(data.estimated ? 'Yearly EPS is estimated from net income and average share count, so it can differ slightly from the reported figure.' : 'Diluted EPS as reported.'));
    }

    function clear() {
      company = currency = '';
      set('price', ''); set('eps', '');
      // Guesses belong to a company; the return you want is yours and stays.
      for (const {key, start} of FIELDS) if (key === 'growth' || key === 'multiple') set(key, start);
      note.value = '';
      cases.bear.edited = cases.bull.edited = false;
      status.textContent = saveStatus.textContent = '';
      showCompany(null);
      cash?.show(null);
      useModel(model);
      draw();
    }

    function applyAssumptions(view) {
      for (const key of ['growth', 'multiple', 'required']) set(key, view[key]);
      for (const name of ['bear', 'bull']) {
        cases[name].edited = Boolean(view[name]);
        if (view[name]) for (const key of ['growth', 'multiple']) cases[name][key].value = view[name][key];
      }
      cash?.setRequired(view.required);
      note.value = view.note || '';
    }

    function open(name, view) {
      request++;
      ticker.value = name;
      clear();
      company = name;
      currency = view.currency || '';
      set('price', view.price); set('eps', view.eps);
      cash?.setPrice(view.price);
      applyAssumptions(view);
      useModel('pe'); // saved views hold P/E assumptions
      status.textContent = `Your view of ${name} from ${view.date}, with the price from that day.${find.hidden ? '' : ' Look up to compare it with today.'}`;
      draw();
      host.scrollIntoView({block: 'start'});
    }

    function render() {
      const names = Object.keys(saved).filter(name => saved[name].length).sort();
      quick.replaceChildren(...names.slice(0, 12).map(name => button(name, () => open(name, saved[name][0]), 'valuation-chip')));
      list.replaceChildren(...names.flatMap(name => saved[name].map(view => {
        const remove = button('Remove', () => {
          if (remove.textContent === 'Remove') { remove.textContent = 'Really remove?'; return; }
          drop(name, view);
        }, 'valuation-chip');
        return element('article', {}, element('div', {}, button(name, () => open(name, view), 'valuation-link'),
          element('span', {className: 'valuation-muted', textContent: view.date + (view.alert ? ' · alert set' : '')}), remove),
          element('p', {textContent: `Price ${money(view.price)}, highest to pay ${money(view.entry)}. Growth ${view.growth}%, P/E ${view.multiple}, wanted return ${view.required}%.`}),
          ...(view.note ? [element('p', {className: 'valuation-note', textContent: view.note})] : []));
      })));
    }

    // Yahoo refuses some servers, so GitHub Actions fetches the numbers instead.
    async function waitForFetch(name, url, started, current) {
      const begin = Date.now();
      while (current === request && Date.now() - begin < 180000) {
        status.textContent = `Getting ${name} through GitHub. This usually takes about a minute (${Math.round((Date.now() - begin) / 1000)} s)…`;
        await new Promise(resolve => setTimeout(resolve, 5000));
        if (current !== request) break;
        let next;
        try { next = await root.api(`${url}?since=${encodeURIComponent(started.since)}`); }
        catch (error) { if (error.status && error.status < 500) throw error; continue; }
        if (!next.pending) return next;
      }
      if (started.fallback) return started.fallback;
      throw new Error('GitHub did not answer in time. Look up again in a minute, or type the numbers in.');
    }

    async function lookup() {
      const name = symbol();
      if (!name) { status.textContent = 'Enter a ticker first.'; return; }
      const current = ++request;
      status.textContent = `Looking up ${name}…`;
      find.disabled = true;
      try {
        const url = `/api/${mode}/valuation/${encodeURIComponent(name)}`;
        let next;
        if (own) {
          next = await root.api(url);
          if (next.pending) next = await waitForFetch(name, url, next, current);
        }
        else {
          const response = await fetch(url);
          next = await response.json();
          if (!response.ok) throw new Error(next.error);
        }
        if (current !== request) return;
        const previous = saved[name]?.[0], fresh = company !== name;
        if (fresh) clear();
        if (fresh && previous) applyAssumptions(previous);
        company = name;
        currency = next.currency;
        set('price', next.price); set('eps', next.eps ?? '');
        showCompany(next);
        cash?.show(next);
        useModel(fresh ? models[name] || 'pe' : model);
        status.textContent = '';
        if (previous && next.eps > 0) {
          const change = (now, then) => `${now >= then ? '+' : ''}${((now / then - 1) * 100).toFixed(0)}%`;
          status.textContent = `Since your view on ${previous.date}: price ${change(next.price, previous.price)}. You started from EPS of ${previous.eps} growing ${previous.growth}% a year; the last 12 months are now ${round(next.eps, 2)}.`;
        }
        draw();
      } catch (error) {
        if (current === request) status.textContent = error.message || 'Lookup failed. Type the numbers in.';
      } finally { find.disabled = false; }
    }
    form.onsubmit = event => { event.preventDefault(); if (!find.hidden) lookup(); };
    ticker.oninput = () => {
      request++;
      // One company's numbers must never sit under another ticker.
      if (company && company !== symbol()) clear();
    };
    // Without a lookup, a finished ticker is enough to open the preferred model.
    ticker.onchange = () => {
      if (own || !find.hidden || !symbol() || company === symbol()) return;
      company = symbol();
      useModel(models[company] || model);
    };

    async function change(work) {
      const all = [...store.querySelectorAll('button')];
      all.forEach(b => { b.disabled = true; });
      saveStatus.textContent = 'Saving…';
      try {
        const answer = await work();
        saved = answer.saved;
        render();
        saveStatus.textContent = answer.message;
      } catch (error) { saveStatus.textContent = error.message; }
      finally { all.forEach(b => { b.disabled = false; }); }
    }
    function writeLocal(update, message) {
      const next = localViews();
      update(next);
      try { localStorage.setItem(LOCAL, JSON.stringify(next)); }
      catch { throw new Error('This browser would not save it.'); }
      return {saved: next, message};
    }
    function drop(name, view) {
      return change(async () => own
        ? root.api(`/api/private/valuations/${encodeURIComponent(name)}/${view.id}`, {method: 'DELETE'})
        : writeLocal(next => {
          next[name] = (next[name] || []).filter(item => item.id !== view.id);
          if (!next[name].length) delete next[name];
        }, 'Removed.'));
    }
    function save(alert) {
      const name = symbol(), v = read();
      if (!name || !valid(v)) { saveStatus.textContent = 'Enter a ticker, and a positive price, EPS and P/E, before saving.'; return; }
      const view = {...v, note: note.value.trim(), currency};
      for (const key of ['bear', 'bull']) if (cases[key].edited && valid({...v, ...readCase(key)})) view[key] = readCase(key);
      company = name;
      return change(async () => own
        ? root.api('/api/private/valuations/' + encodeURIComponent(name), {method: 'POST', body: JSON.stringify({...view, alert})})
        : writeLocal(next => {
          const stored = {...view, id: `${Date.now()}-${Math.random()}`, date: new Date().toISOString().slice(0, 10), entry: round(calculate(v).entry, 2)};
          next[name] = [stored, ...(next[name] || [])].slice(0, 20);
        }, `Saved ${name} in this browser.`));
    }

    if (!own) { // The server can be slow to say whether lookup is on; typing must work before that.
      find.hidden = true;
      models = stored(LOCAL_MODELS);
    }
    useModel('pe');
    draw();
    return {
      async refresh() {
        try {
          if (!own) {
            const response = await fetch('/api/public/valuation');
            const settings = response.ok ? await response.json() : {};
            find.hidden = !settings.lookup;
            if (find.hidden && !company) status.replaceChildren('Type in the numbers. You can find them on ',
              element('a', {href: 'https://stockanalysis.com/', target: '_blank', rel: 'noopener noreferrer', textContent: 'stockanalysis.com ↗'}), '.');
          }
          saved = own ? await root.api('/api/private/valuations') : localViews();
          render();
        } catch (error) { status.textContent = error.message; }
        if (!cash) return;
        if (!own) { models = stored(LOCAL_MODELS); showPreference(); return; }
        try { models = await root.api('/api/private/valuation-models'); modelStatus.textContent = ''; showPreference(); }
        catch (error) { modelStatus.textContent = error.message; }
      },
      show(name) { ticker.value = name; ticker.oninput(); return lookup(); }
    };
  }

  root.Valuation = {
    load(mode) { return (views[mode] ||= build(mode)).refresh(); },
    async show(mode, name) { await this.load(mode); return views[mode].show(name); },
    reset() {
      delete views.private;
      document.getElementById('valuation-private')?.replaceChildren();
    }
  };
})(typeof window === 'undefined' ? globalThis : window);
