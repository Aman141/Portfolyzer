import { useFormat } from './privacy'

function fee(pct) {
  // Two decimals, or three when the fee has them (0.075%), so a fee is never rounded to a different one.
  return pct == null ? '—' : `${Number(pct).toLocaleString('en-GB', { minimumFractionDigits: 2, maximumFractionDigits: 3 })}%`
}

export default function FundCosts({ costs }) {
  const { money } = useFormat()
  if (!costs) return null
  if (costs.lines.length === 0 && costs.missing.length === 0) {
    return (
      <p className="muted small" style={{ margin: 0 }}>
        No funds found: fees show for holdings marked <code>fund: true</code> in instruments.yaml.
      </p>
    )
  }
  return (
    <>
      <p className="muted small" style={{ marginTop: 0 }}>
        What your funds charge each year (TER), estimated at today's value. The fee comes out of the fund's price, so
        it never shows up as a bill. Trading costs and Trading 212's currency fee are not included.
      </p>
      {costs.lines.length > 0 && (
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr>
                <th>Fund</th>
                <th className="num">Fee a year</th>
                <th className="num">Value</th>
                <th className="num">Yearly cost</th>
              </tr>
            </thead>
            <tbody>
              {costs.lines.map((l) => (
                <tr key={l.isin}>
                  <td>{l.name}</td>
                  <td className="num">{fee(l.ter_pct)}</td>
                  <td className="num">{money(l.eur_value, 'EUR')}</td>
                  <td className="num">{money(l.yearly_eur, 'EUR')}</td>
                </tr>
              ))}
              <tr>
                <td>
                  <strong>Total</strong>
                </td>
                <td />
                <td className="num">
                  <strong>{money(costs.funds_eur, 'EUR')}</strong>
                </td>
                <td className="num">
                  <strong>{money(costs.yearly_eur, 'EUR')}</strong>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      )}
      {costs.lines.length > 0 && (
        <p className="small">
          Blended fee: <strong>{fee(costs.blended_funds_pct)}</strong> a year on the money in these funds ·{' '}
          {costs.blended_total_pct == null ? (
            <>the rate on your whole portfolio shows once every fund below has a fee.</>
          ) : (
            <>
              <strong>{fee(costs.blended_total_pct)}</strong> on your whole portfolio (shares held directly and cash
              cost nothing here).
            </>
          )}
        </p>
      )}
      {costs.missing.length > 0 && (
        <p className="small" style={{ marginBottom: 0 }}>
          <strong>Fee not set:</strong> {costs.missing.map((m) => m.name).join(', ')}. Add <code>ter:</code> in
          instruments.yaml (<code>ter: 0</code> if it has no fee).
        </p>
      )}
    </>
  )
}
