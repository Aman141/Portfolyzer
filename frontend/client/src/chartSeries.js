// Series for the value-over-time chart. Pure: no formatting, no DOM, no arithmetic on amounts
// (values and changes come from the backend as decimal strings).
//
// points: snapshots oldest first, as /api/snapshots returns them.
// series: 'total_eur' (the total plus one series per account) or another single field ('net_worth_eur').
// Returns [{ key, name, colour, values, changes }]; values[i] and changes[i] line up with points[i]:
// values[i] is the decimal string or null (no value there: a gap in the line, never a zero);
// changes[i] is the change since that series' previous value, or null when there is nothing to compare.
// Colours follow the account, never its rank: accounts take --cat-2, --cat-3, … in order of first
// appearance (the total keeps --series-1).
export function chartSeries(points, series) {
  if (series !== 'total_eur') {
    return [{ key: series, name: 'Net worth', colour: 'var(--series-1)', values: points.map((p) => p[series] ?? null), changes: points.map(() => null) }]
  }
  // Order of first appearance (oldest snapshot first, ties by name): past snapshots never change, so an
  // account added later takes the next colour and never shifts the colours of the accounts before it.
  const names = [...new Set(points.flatMap((p) => Object.keys(p.accounts ?? {}).sort()))]
  return [
    {
      key: 'total',
      name: 'Total',
      colour: 'var(--series-1)',
      values: points.map((p) => p.total_eur ?? null),
      changes: points.map((p) => p.total_change_eur ?? null),
    },
    ...names.map((name, i) => ({
      key: `account:${name}`,
      name,
      colour: `var(--cat-${i + 2})`,
      values: points.map((p) => p.accounts?.[name] ?? null),
      changes: points.map((p) => p.account_changes?.[name] ?? null),
    })),
  ]
}
