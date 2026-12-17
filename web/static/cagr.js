// Returns are already rebased to zero on the first matched observation.
function renderCagr(element, period, points) {
    element.hidden = true;
    element.textContent = '';
    if (['1D', '1W', '1M', '3M', '6M'].includes(period) || points.length < 2) return;

    const first = new Date(points[0].date);
    const last = points[points.length - 1];
    const end = new Date(last.date);
    const anniversary = new Date(first);
    anniversary.setUTCFullYear(first.getUTCFullYear() + 1);
    if (!(end >= anniversary) || !Number.isFinite(last.value) || last.value < -100) return;

    // Use whole calendar years plus the fraction of the current anniversary year.
    let wholeYears = end.getUTCFullYear() - first.getUTCFullYear();
    const previous = new Date(first);
    previous.setUTCFullYear(first.getUTCFullYear() + wholeYears);
    if (previous > end) {
        wholeYears--;
        previous.setUTCFullYear(first.getUTCFullYear() + wholeYears, first.getUTCMonth(), first.getUTCDate());
    }
    const next = new Date(first);
    next.setUTCFullYear(first.getUTCFullYear() + wholeYears + 1);
    const years = wholeYears + (end - previous) / (next - previous);
    const annual = 100 * (Math.pow(1 + last.value / 100, 1 / years) - 1);
    if (!Number.isFinite(annual)) return;
    element.textContent = `CAGR ${annual > 0 ? '+' : ''}${annual.toFixed(1)}% per year`;
    element.hidden = false;
}
