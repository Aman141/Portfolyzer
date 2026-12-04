import { day, signClass, signedPercent } from './format'

const FX_NAMES = { USD: 'US dollar', INR: 'Indian rupee' }
const level = (value, currency) =>
  value == null
    ? null
    : new Intl.NumberFormat(currency === 'INR' ? 'en-IN' : 'en-GB', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(
        Number(value),
      )

// Market context between your last two snapshots. Never compared with the portfolio.
export default function Markets({ markets }) {
  if (!markets || markets.items.length === 0) {
    return <p className="muted small">No market data in this snapshot.</p>
  }
  const comparing = markets.from != null
  return (
    <>
      <p className="muted small" style={{ marginTop: 0 }}>
        {comparing
          ? `How markets moved between your snapshots of ${day(markets.from)} and ${day(markets.to)}. Context only; not compared with your portfolio.`
          : `Levels at this snapshot. Changes appear once there is an earlier snapshot to compare with.`}
      </p>
      <div className="table-wrap">
        <table className="data">
          <thead>
            <tr>
              <th>Market</th>
              {comparing && <th className="num">{day(markets.from)}</th>}
              <th className="num">{day(markets.to)}</th>
              {comparing && <th className="num">Change</th>}
            </tr>
          </thead>
          <tbody>
            {markets.items.map((m) => (
              <tr key={m.key}>
                <td>
                  {m.name}
                  <span className="sub">
                    {m.currency} · {m.source === 'fred' ? 'FRED' : 'Yahoo Finance'}
                  </span>
                </td>
                {comparing && (
                  <td className="num">
                    {m.prev ? level(m.prev.close, m.currency) : '—'}
                    {m.prev && <span className="sub">close {day(m.prev.on)}</span>}
                  </td>
                )}
                <td className="num">
                  {m.cur ? level(m.cur.close, m.currency) : '—'}
                  {m.cur && <span className="sub">close {day(m.cur.on)}</span>}
                </td>
                {comparing && (
                  <td className={`num ${signClass(m.change_pct)}`}>{m.change_pct == null ? '—' : signedPercent(m.change_pct)}</td>
                )}
              </tr>
            ))}
            {comparing &&
              markets.fx.map((f) => (
                <tr key={f.currency}>
                  <td>
                    {FX_NAMES[f.currency] ?? f.currency} vs euro
                    <span className="sub">ECB reference rate · {f.currency} per 1 EUR</span>
                  </td>
                  <td className="num">{f.eur_rate_prev ?? '—'}</td>
                  <td className="num">{f.eur_rate_cur ?? '—'}</td>
                  <td className={`num ${signClass(f.currency_vs_eur_pct)}`}>
                    {f.currency_vs_eur_pct == null ? '—' : signedPercent(f.currency_vs_eur_pct)}
                  </td>
                </tr>
              ))}
          </tbody>
        </table>
      </div>
      <p className="muted small">
        Each value is the last close on or before the snapshot date (its date is shown). For currencies, + means it
        strengthened against the euro.
      </p>
    </>
  )
}
