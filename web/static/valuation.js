(function (root) {
  const YEARS = 5;
  const future = (eps, growth, multiple) => eps * Math.pow(1 + growth / 100, YEARS) * multiple;
  const annual = (end, price) => (Math.pow(end / price, 1 / YEARS) - 1) * 100;
  const valid = v => [v.price, v.eps, v.multiple].every(n => n > 0) && v.growth > -100 && v.required > -100;
  function calculate(v) {
    const end = future(v.eps, v.growth, v.multiple);
    const discount = Math.pow(1 + v.required / 100, YEARS);
    return {end, ret: annual(end, v.price), entry: end / discount,
      needed: (Math.pow(v.price * discount / (v.eps * v.multiple), 1 / YEARS) - 1) * 100};
  }
  if (typeof module !== 'undefined') module.exports = {calculate, valid};
  if (!root.document) return;

  const FIELDS = [['price', 'Share price', ''], ['eps', 'EPS, last 12 months', ''],
    ['growth', 'EPS growth per year (%)', '10'], ['multiple', 'P/E in year 5', '20'],
    ['required', 'Return you want per year (%)', '10']];
  const LOCAL = 'valuationViews';
  const views = {};

  function element(tag, props = {}, ...children) {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  }
  function localViews() {
    try { return JSON.parse(localStorage.getItem(LOCAL)) || {}; } catch { return {}; }
  }

  function build(mode) {
    const host = document.getElementById('valuation-' + mode);
    const own = mode === 'private';
    let saved = {}, currency = '', quoteRequest = 0;
    const inputs = {};
    const ticker = element('input', {placeholder: 'Ticker, e.g. GOOG', maxLength: 20});
    ticker.setAttribute('aria-label', 'Ticker');
    const status = element('p', {className: 'valuation-status'});
    status.setAttribute('role', 'status');
    const form = element('form', {className: 'valuation-search'}, ticker,
      element('button', {type: 'submit', textContent: 'Look up'}));
    const fields = element('div', {className: 'valuation-card'}, element('h3', {textContent: 'Assumptions'}));
    for (const [key, label, start] of FIELDS) {
      inputs[key] = element('input', {type: 'number', step: 'any', value: start});
      inputs[key].oninput = draw;
      fields.append(element('label', {}, element('span', {textContent: label}), inputs[key]));
    }
    const kpi = label => {
      const value = element('strong', {textContent: '—'});
      return [element('div', {}, element('span', {textContent: label}), value), value];
    };
    const [retBox, ret] = kpi('Return per year');
    const [entryBox, entry] = kpi('Entry price for your return');
    const [needBox, needed] = kpi("Growth needed at today's price");
    const path = element('p', {className: 'valuation-muted'});
    const result = element('div', {className: 'valuation-card'}, element('h3', {textContent: 'Five year result'}),
      element('div', {className: 'valuation-kpis'}, retBox, entryBox, needBox), path);
    const table = element('table');
    const grid = element('div', {className: 'valuation-card'},
      element('h3', {textContent: 'How much the guesses matter'}),
      element('p', {className: 'valuation-muted', textContent: 'Return per year. Green meets your wanted return. The outlined cell is your case.'}),
      element('div', {className: 'valuation-scroll'}, table));
    const note = element('textarea', {rows: 3, maxLength: 2000, placeholder: 'Why these numbers? What would change your mind?'});
    note.setAttribute('aria-label', 'Note');
    const buttons = element('div', {className: 'valuation-actions'},
      element('button', {type: 'button', textContent: 'Save view', onclick: () => save(false)}));
    if (own) buttons.append(element('button', {type: 'button', textContent: 'Save and alert me at entry price', onclick: () => save(true)}));
    const list = element('ul');
    const store = element('div', {className: 'valuation-card'}, element('h3', {textContent: 'Saved views'}), note, buttons,
      element('p', {className: 'valuation-muted', textContent: own ? 'Saved in your private data repository.' : 'Saved in this browser only.'}), list);
    host.replaceChildren(
      element('h2', {textContent: 'Valuation'}),
      element('p', {className: 'valuation-muted', textContent: 'A calculator, not advice. Earnings and P/E only, no dividends. It does not work for companies with losses.'}),
      form, status, element('div', {className: 'valuation-columns'}, fields, result), grid, store);

    const read = () => Object.fromEntries(FIELDS.map(([key]) => [key, inputs[key].value === '' ? NaN : Number(inputs[key].value)]));
    const symbol = () => ticker.value.trim().toUpperCase();

    function draw() {
      const v = read();
      table.replaceChildren();
      if (!valid(v)) {
        ret.textContent = entry.textContent = needed.textContent = '—';
        ret.className = '';
        path.textContent = 'Enter a positive price, EPS and P/E to see a result.';
        return;
      }
      const r = calculate(v);
      ret.textContent = r.ret.toFixed(1) + '%';
      ret.className = r.ret >= v.required ? 'valuation-hit' : 'valuation-miss';
      entry.textContent = `${currency} ${r.entry.toFixed(2)}`.trim();
      needed.textContent = r.needed.toFixed(1) + '%';
      path.textContent = 'Projected price by year: ' + Array.from({length: YEARS}, (_, i) =>
        (v.price * Math.pow(1 + r.ret / 100, i + 1)).toFixed(0)).join(' → ');
      const growths = [-8, -4, 0, 4, 8].map(d => v.growth + d).filter(g => g > -100);
      const multiples = [-10, -5, 0, 5, 10].map(d => v.multiple + d).filter(m => m > 0);
      table.append(element('tr', {}, element('th', {textContent: 'Growth \\ P/E'}),
        ...multiples.map(m => element('th', {textContent: +m.toFixed(1) + 'x'}))));
      for (const g of growths) table.append(element('tr', {}, element('th', {textContent: g.toFixed(1) + '%'}),
        ...multiples.map(m => {
          const a = annual(future(v.eps, g, m), v.price);
          return element('td', {textContent: a.toFixed(1) + '%',
            className: (a >= v.required ? 'valuation-hit' : 'valuation-miss') + (g === v.growth && m === v.multiple ? ' valuation-now' : '')});
        })));
    }

    function open(name, view) {
      ticker.value = name;
      currency = view.currency || '';
      for (const [key] of FIELDS) inputs[key].value = view[key];
      note.value = view.note || '';
      draw();
    }

    function render() {
      list.replaceChildren(...Object.keys(saved).sort().flatMap(name => saved[name].slice(0, 5).map(view =>
        element('li', {}, element('button', {type: 'button', className: 'valuation-link', textContent: name, onclick: () => open(name, view)}),
          ` ${view.date} · price ${view.price} · growth ${view.growth}% · P/E ${view.multiple} · entry ${view.entry}${view.alert ? ' · alert added' : ''}${view.note ? ' · ' + view.note : ''}`))));
    }

    form.onsubmit = async event => {
      event.preventDefault();
      const name = symbol(), current = ++quoteRequest;
      if (!name) return;
      // Never leave the previous company's numbers under a new ticker.
      inputs.price.value = inputs.eps.value = note.value = '';
      currency = '';
      for (const [key, , start] of FIELDS.slice(2)) inputs[key].value = saved[name]?.[0]?.[key] ?? start;
      draw();
      status.textContent = 'Looking up…';
      try {
        const url = `/api/${mode}/valuation/${encodeURIComponent(name)}`;
        let data;
        if (own) data = await root.api(url);
        else {
          const response = await fetch(url);
          data = await response.json();
          if (!response.ok) throw new Error(data.error);
        }
        if (current !== quoteRequest) return;
        currency = data.currency;
        inputs.price.value = data.price;
        inputs.eps.value = data.eps ?? '';
        status.textContent = `${data.name} · price and EPS from Yahoo Finance, may be delayed.` +
          (data.eps > 0 ? '' : ' No positive EPS, so this method does not fit.') +
          (data.currency_warning ? ' Warning: it reports in another currency than it trades in. Check the EPS.' : '');
        draw();
      } catch (error) {
        if (current === quoteRequest) status.textContent = error.message || 'Lookup failed. Type the numbers in.';
      }
    };

    async function save(alert) {
      const name = symbol(), v = read();
      if (!name || !valid(v)) { status.textContent = 'Enter a ticker and valid numbers before saving.'; return; }
      const view = {...v, note: note.value.trim(), currency};
      if (!own) {
        saved = localViews();
        const stored = {...view, date: new Date().toISOString().slice(0, 10), entry: Number(calculate(v).entry.toFixed(2))};
        saved[name] = [stored, ...(saved[name] || [])].slice(0, 20);
        try { localStorage.setItem(LOCAL, JSON.stringify(saved)); status.textContent = 'Saved in this browser.'; }
        catch { status.textContent = 'This browser would not save it.'; }
        render();
        return;
      }
      buttons.querySelectorAll('button').forEach(b => b.disabled = true);
      status.textContent = 'Saving…';
      try {
        const data = await root.api('/api/private/valuations/' + encodeURIComponent(name),
          {method: 'POST', body: JSON.stringify({...view, alert})});
        saved = data.saved;
        status.textContent = data.message;
        render();
      } catch (error) { status.textContent = error.message; }
      finally { buttons.querySelectorAll('button').forEach(b => b.disabled = false); }
    }

    draw();
    return async function refresh() {
      try { saved = own ? await root.api('/api/private/valuations') : localViews(); render(); }
      catch (error) { status.textContent = error.message; }
    };
  }

  root.Valuation = {load(mode) { return (views[mode] ||= build(mode))(); }};
})(typeof window === 'undefined' ? globalThis : window);
