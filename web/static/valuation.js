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
  // Yearly EPS growth from the first to the last year; needs profits at both ends.
  function epsGrowth(rows) {
    if (rows.length < 2) return null;
    const first = rows[0], last = rows[rows.length - 1];
    const years = (Date.parse(last.end) - Date.parse(first.end)) / (365.25 * 864e5);
    if (!(first.eps > 0 && last.eps > 0 && years > 0.5)) return null;
    return (Math.pow(last.eps / first.eps, 1 / years) - 1) * 100;
  }
  if (typeof module !== 'undefined') module.exports = {calculate, valid, epsGrowth};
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
    const chart = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    chart.setAttribute('viewBox', '0 0 440 200');
    chart.setAttribute('role', 'img');
    chart.setAttribute('aria-label', 'Projected share price over five years');
    const shape = (name, attributes, text = '') => {
      const node = document.createElementNS('http://www.w3.org/2000/svg', name);
      for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
      node.textContent = text;
      chart.append(node);
    };
    function plot(prices) {
      chart.replaceChildren();
      if (!prices.length) return;
      const top = Math.max(...prices) * 1.15, x = i => 30 + i * 76, y = p => 170 - p / top * 160;
      shape('line', {x1: 20, x2: 420, y1: 170, y2: 170, class: 'valuation-axis'});
      shape('polyline', {points: prices.map((p, i) => `${x(i)},${y(p)}`).join(' '), class: 'valuation-line'});
      prices.forEach((p, i) => {
        shape('circle', {cx: x(i), cy: y(p), r: 3.5, class: 'valuation-dot'});
        shape('text', {x: x(i), y: y(p) - 9, 'text-anchor': 'middle'}, p.toFixed(0));
        shape('text', {x: x(i), y: 188, 'text-anchor': 'middle'}, i ? `Year ${i}` : 'Now');
      });
    }
    const past = element('div', {className: 'valuation-card', hidden: true});
    function history(data) {
      past.replaceChildren();
      past.hidden = !data;
      if (!data) return;
      const rows = data.history || [];
      past.append(element('h3', {textContent: 'What has happened before'}));
      if (rows.length) {
        const growth = epsGrowth(rows), multiples = rows.map(r => r.pe).filter(n => n > 0);
        past.append(element('p', {textContent: [
          growth === null ? 'EPS growth: not meaningful (losses or too little history).' : `EPS growth: ${growth.toFixed(1)}% a year.`,
          multiples.length ? `P/E at year ends: ${Math.min(...multiples)} to ${Math.max(...multiples)}.` : 'P/E history not available.'
        ].join(' ')}));
        past.append(element('div', {className: 'valuation-scroll'}, element('table', {},
          element('tr', {}, element('th', {textContent: 'Year ended'}), element('th', {textContent: 'Diluted EPS'}), element('th', {textContent: 'P/E'})),
          ...rows.map(r => element('tr', {}, element('td', {textContent: r.end}), element('td', {textContent: r.eps}), element('td', {textContent: r.pe ?? '—'}))))));
        const latest = rows[rows.length - 1].eps, earlier = rows.slice(0, -1).map(r => r.eps);
        if (earlier.length && latest > 0 && latest > 1.5 * Math.max(...earlier)) past.append(element('p', {className: 'valuation-miss',
          textContent: 'The latest year is far above earlier years. Check for one-off gains or a cycle peak.'}));
      } else past.append(element('p', {className: 'valuation-muted', textContent: 'No earnings history from the data provider.'}));
      const us = /^[A-Z]{1,5}$/.test(data.ticker);
      past.append(element('a', {target: '_blank', rel: 'noopener noreferrer',
        href: us ? `https://stockanalysis.com/stocks/${data.ticker.toLowerCase()}/financials/` : 'https://stockanalysis.com/',
        textContent: 'Check these numbers on stockanalysis.com ↗'}));
    }
    const result = element('div', {className: 'valuation-card'}, element('h3', {textContent: 'Five year result'}),
      element('div', {className: 'valuation-kpis'}, retBox, entryBox, needBox), chart, path);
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
      form, status, element('div', {className: 'valuation-columns'}, fields, result), past, grid, store);

    const read = () => Object.fromEntries(FIELDS.map(([key]) => [key, inputs[key].value === '' ? NaN : Number(inputs[key].value)]));
    const symbol = () => ticker.value.trim().toUpperCase();

    function draw() {
      const v = read();
      table.replaceChildren();
      if (!valid(v)) {
        ret.textContent = entry.textContent = needed.textContent = '—';
        ret.className = '';
        plot([]);
        path.textContent = 'Enter a positive price, EPS and P/E to see a result.';
        return;
      }
      const r = calculate(v);
      ret.textContent = r.ret.toFixed(1) + '%';
      ret.className = r.ret >= v.required ? 'valuation-hit' : 'valuation-miss';
      entry.textContent = `${currency} ${r.entry.toFixed(2)}`.trim();
      needed.textContent = r.needed.toFixed(1) + '%';
      path.textContent = 'The line is a straight compounding path to the year 5 price, not a forecast of each year.';
      plot(Array.from({length: YEARS + 1}, (_, i) => v.price * Math.pow(1 + r.ret / 100, i)));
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
      history(null);
      status.textContent = `Showing your saved view from ${view.date}. Look up for today's price.`;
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
      history(null);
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
          (data.currency_warning ? ' Warning: it reports in another currency than it trades in. Check the EPS.' : '') +
          (data.pe_warning ? " Warning: price divided by EPS does not match the provider's P/E. Check the EPS." : '');
        history(data);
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
