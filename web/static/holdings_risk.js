const HoldingsRisk = (() => {
    function drawdowns(values) {
        let peak = 0;
        return values.map(value => {
            if (!Number.isFinite(value) || value < -100) return null;
            const level = 100 + value;
            peak = Math.max(peak, level);
            return peak > 0 ? 100 * (level / peak - 1) : null;
        });
    }

    function dailyReturns(values) {
        return values.slice(1).map((value, i) => (value - values[i]) / (100 + values[i]));
    }

    function metrics(portfolio, spy) {
        if (portfolio.length < 20 || portfolio.length !== spy.length) return null;
        if ([...portfolio, ...spy].some(value => !Number.isFinite(value) || value < -100)) return null;
        const returns = dailyReturns(portfolio);
        const benchmark = dailyReturns(spy);
        if (![...returns, ...benchmark].every(Number.isFinite)) return null;
        const mean = values => values.reduce((sum, value) => sum + value, 0) / values.length;
        const average = mean(returns);
        const spyAverage = mean(benchmark);
        let squares = 0, spySquares = 0, cross = 0;
        returns.forEach((value, i) => {
            const x = value - average;
            const y = benchmark[i] - spyAverage;
            squares += x * x;
            spySquares += y * y;
            cross += x * y;
        });
        const deviation = Math.sqrt(squares / (returns.length - 1));
        return {
            volatility: 100 * deviation * Math.sqrt(252),
            sharpe: deviation > Number.EPSILON ? average / deviation * Math.sqrt(252) : null,
            maxDrawdown: Math.min(...drawdowns(portfolio)),
            beta: spySquares > Number.EPSILON ? cross / spySquares : null
        };
    }

    function format(value, percent = false) {
        if (!Number.isFinite(value)) return '—';
        return percent ? value.toFixed(1) + '%' : value.toFixed(2);
    }

    function showMetrics(stats) {
        const strip = document.getElementById('risk-strip');
        strip.hidden = !stats;
        if (!stats) return;
        for (const field of strip.querySelectorAll('[data-stat]')) {
            const key = field.dataset.stat;
            field.textContent = format(stats[key], key === 'volatility' || key === 'maxDrawdown');
        }
    }

    function clear() {
        showMetrics(null);
        const controls = document.getElementById('performance-views');
        controls.hidden = true;
        controls.onclick = null;
        document.getElementById('drawdown-legend').replaceChildren();
        document.querySelector('.performance-bottom')?.removeAttribute('hidden');
    }

    function attach(chart, dates, intraday = false) {
        const controls = document.getElementById('performance-views');
        const legend = document.getElementById('drawdown-legend');
        const original = chart.data.datasets;
        const [portfolio, spy] = original.map(series => series.data);
        showMetrics(intraday ? null : metrics(portfolio, spy));

        const declines = original.map(series => ({
            ...series, data: drawdowns(series.data), tension: 0, fill: false
        }));
        const legendVisible = chart.options.plugins.legend.display;
        const tooltip = chart.options.plugins.tooltip.callbacks;
        const originalTitle = tooltip.title;
        chart.canvas.dataset.returnLabel ??= chart.canvas.getAttribute('aria-label');
        legend.replaceChildren();
        for (const series of declines) {
            const line = document.createElement('span');
            line.style.setProperty('--series', series.borderColor);
            const valid = series.data.filter(Number.isFinite);
            const worst = valid.length ? Math.min(...valid) : null;
            line.textContent = `${series.label.split(' · ')[0]} · Now ${format(series.data.at(-1), true)} · Max ${format(worst, true)}`;
            legend.append(line);
        }

        function select(view) {
            const drawdown = view === 'drawdown';
            controls.dataset.view = view;
            for (const button of controls.querySelectorAll('button')) {
                button.setAttribute('aria-pressed', String(button.dataset.view === view));
            }
            legend.hidden = !drawdown;
            const returnLegend = document.querySelector('.performance-bottom');
            if (returnLegend) returnLegend.hidden = drawdown;
            chart.data.datasets = drawdown ? declines : original;
            chart.options.plugins.legend.display = drawdown ? false : legendVisible;
            chart.options.plugins.tooltip.callbacks.title = drawdown ? items => dates[items[0].dataIndex] : originalTitle;
            chart.canvas.setAttribute('aria-label', drawdown ? 'Portfolio and SPY drawdown from peak' : chart.canvas.dataset.returnLabel);
            chart.update('none');
        }

        controls.hidden = false;
        controls.onclick = event => {
            if (event.target.dataset.view) select(event.target.dataset.view);
        };
        if (controls.dataset.view === 'drawdown') select('drawdown');
    }

    return {drawdowns, metrics, attach, clear};
})();
