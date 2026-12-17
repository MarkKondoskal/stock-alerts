(function (root) {
  function selected(rows) {
    const valid = rows.filter(row => typeof row.ticker === 'string' && Number.isFinite(row.contribution_pp));
    const gains = valid.filter(row => row.contribution_pp > 0).sort((a,b) => b.contribution_pp-a.contribution_pp).slice(0,5);
    const losses = valid.filter(row => row.contribution_pp < 0).sort((a,b) => a.contribution_pp-b.contribution_pp).slice(0,5);
    return [...gains, ...losses.sort((a,b) => b.contribution_pp-a.contribution_pp)];
  }
  function waterfall(info) {
    const rows = info.drivers || [];
    if (!rows.length || rows.some(row => typeof row.ticker !== 'string' || !Number.isFinite(row.contribution_pp))) return null;
    // The attribution window can end at an earlier, better-covered market close.
    const points = info.performance || [];
    const window = info.gainers_window;
    const sameWindow = !window || (window.from === points[0]?.date && window.through === points.at(-1)?.date);
    const total = sameWindow && points.length >= 2 ? points.at(-1).value : info.drivers_total_pp;
    if (!Number.isFinite(total)) return null;
    const sum = rows.reduce((value, row) => value + row.contribution_pp, 0);
    // Do not turn a different period or incomplete attribution into "Other".
    if (Math.abs(sum - total) > 0.050001) return null;

    let ordered = [...rows].sort((a, b) => b.contribution_pp - a.contribution_pp);
    let grouped = [];
    if (rows.length > 12) {
      const positive = ordered.filter(row => row.contribution_pp > 0).slice(0, 8);
      const negative = ordered.filter(row => row.contribution_pp < 0).slice(-4);
      const kept = [...positive, ...negative];
      grouped = ordered.filter(row => !kept.includes(row));
      const other = total - kept.reduce((value, row) => value + row.contribution_pp, 0);
      ordered = [...kept, {ticker: 'Other', contribution_pp: other}]
        .sort((a, b) => b.contribution_pp - a.contribution_pp);
    }
    let balance = 0;
    const bars = ordered.map(row => {
      const start = balance;
      balance += row.contribution_pp;
      return {label: row.ticker, start, end: balance, value: row.contribution_pp};
    });
    bars.push({label: 'Total', start: 0, end: total, value: total, total: true});
    return {bars, grouped};
  }

  function pp(value) {
    const rounded = Number(value.toFixed(3));
    return (rounded > 0 ? '+' : '') + rounded.toFixed(3) + ' pp';
  }

  function showWaterfall(container, result) {
    const {bars, grouped} = result;
    const min = Math.min(0, ...bars.map(bar => bar.end));
    const max = Math.max(0, ...bars.map(bar => bar.end));
    const scale = 100 / (max - min || 1);
    const position = value => (value - min) * scale + '%';
    container.style.setProperty('--zero', position(0));
    for (const bar of bars) {
      const row = document.createElement('div');
      row.className = 'driver-step';
      if (bar.total) row.classList.add('driver-total');
      const name = document.createElement('span');
      name.textContent = bar.label;
      const track = document.createElement('div');
      track.className = 'driver-track';
      const block = document.createElement('span');
      block.style.left = position(Math.min(bar.start, bar.end));
      block.style.width = Math.abs(bar.value) * scale + '%';
      track.style.setProperty('--end', position(bar.end));
      track.append(block);
      const amount = document.createElement('span');
      amount.textContent = pp(bar.value);
      row.dataset.sign = bar.value > 0 ? 'gain' : bar.value < 0 ? 'loss' : 'flat';
      row.append(name, track, amount);
      container.append(row);
    }
    if (grouped.length) {
      const details = document.createElement('details');
      const summary = document.createElement('summary');
      summary.textContent = `Other · ${grouped.length} contributors and rounding`;
      details.append(summary);
      for (const row of grouped) {
        const item = document.createElement('div');
        item.textContent = row.ticker + '  ' + pp(row.contribution_pp);
        details.append(item);
      }
      container.append(details);
    }
  }

  function resetWaterfall(chartId) {
    const frame = document.getElementById(chartId).parentElement;
    if (!frame) return;
    frame.hidden = false;
    const previous = frame.previousElementSibling;
    if (previous?.classList.contains('drivers-waterfall')) previous.remove();
  }

  function render(info, {chartId, noteId, draw, clear, period}) {
    const note = document.getElementById(noteId);
    const result = waterfall(info);
    const shown = result ? info.drivers : selected(info.drivers || []);
    clear(chartId);
    if (!shown.length) {
      note.textContent = info.drivers?.length ? 'No positive or negative contributions in this period.' : (info.drivers_note || 'Contribution data is not prepared yet. Refresh after the next dashboard preparation.');
      return;
    }
    if (result) {
      const frame = document.getElementById(chartId).parentElement;
      const container = document.createElement('div');
      container.className = 'drivers-waterfall';
      showWaterfall(container, result);
      frame.before(container);
      frame.hidden = true;
    } else {
      draw(chartId, 'bar', {
        labels: shown.map(row => row.ticker),
        datasets: [{label: 'Portfolio contribution', data: shown.map(row => row.contribution_pp),
          backgroundColor: shown.map(row => row.contribution_pp > 0 ? '#34d399' : '#fb7185'), borderRadius: 4}]
      }, {indexAxis: 'y', plugins: {legend: {display: false}, tooltip: {callbacks: {
        label: context => `${context.parsed.x > 0 ? '+' : ''}${context.parsed.x.toFixed(3)} percentage points`
      }}}, scales: {x: {ticks: {color: '#aaa', callback: value => value+' pp'}, grid: {color: '#ffffff14'}},
        y: {ticks: {color: '#bbb'}, grid: {display: false}}}});
    }
    const omitted = new Set(info.missing_tickers || []);
    const shownWithoutMatchedCloses = shown.filter(row => omitted.has(row.ticker)).map(row => row.ticker);
    const explanation = shownWithoutMatchedCloses.length
      ? ` Holdings history supports contribution estimates for ${shownWithoutMatchedCloses.join(', ')}, even though they are omitted from the price ranking.`
      : '';
    const caption = result ? 'Cumulative contribution from zero' : 'Up to five contributors and five detractors';
    note.textContent = `${period} · ${caption}, measured in percentage points of portfolio return. ${info.drivers_note || ''}${explanation}`;
  }
  root.PerformanceDrivers = {render, selected, waterfall, resetWaterfall};
})(typeof window === 'undefined' ? globalThis : window);
