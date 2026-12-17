const HoldingsRisk = (() => {
    function maxDrawdown(values) {
        let peak = 0, worst = 0;
        for (const value of values) {
            const level = 100 + value;
            peak = Math.max(peak, level);
            worst = Math.min(worst, 100 * (level / peak - 1));
        }
        return worst;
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
            maxDrawdown: maxDrawdown(portfolio),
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

    function render(aligned, spy) {
        showMetrics(metrics(aligned.map(p => p.value), aligned.map(p => spy.get(p.date))));
    }

    return {metrics, render, clear: () => showMetrics(null)};
})();
