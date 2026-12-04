import { useFormat } from './privacy'
import { Missing } from './Missing'

// Trading 212 only: EUR P&L as reported by the broker, split into price moves and currency moves.
// Descriptive; every number comes from the backend (`currency_effect`).
export default function CurrencyEffect({ effect }) {
  const { money } = useFormat()
  if (!effect) return <p className="muted small">No Trading 212 data in this snapshot.</p>
  const ccy = effect.currency
  const parts = [
    { key: 'price', label: 'Price moves', value: Number(effect.price_effect), raw: effect.price_effect },
    { key: 'fx', label: 'Currency moves', value: Number(effect.fx_impact), raw: effect.fx_impact },
  ]
  const scale = Math.max(...parts.map((p) => Math.abs(p.value)), 0.01)

  return (
    <>
      <p>
        Since purchase, your Trading 212 holdings show <strong>{money(effect.pnl, ccy, { signed: true })}</strong> in{' '}
        {ccy}: <strong>{money(effect.price_effect, ccy, { signed: true })}</strong> from price moves and{' '}
        <strong>{money(effect.fx_impact, ccy, { signed: true })}</strong> from currency moves.
      </p>

      <div className="split-bars" role="img" aria-label={parts.map((p) => `${p.label} ${money(p.raw, ccy, { signed: true })}`).join(', ')}>
        {parts.map((p) => (
          <div className="split-row" key={p.key}>
            <span className="split-label">{p.label}</span>
            <div className="split-track" aria-hidden="true">
              <div className="split-zero" />
              <div
                className={`split-bar ${p.value < 0 ? 'pnl-loss2' : 'pnl-gain2'}`}
                style={{
                  width: `${(Math.abs(p.value) / scale) * 50}%`,
                  [p.value < 0 ? 'right' : 'left']: '50%',
                }}
              />
            </div>
            <span className="split-value">{money(p.raw, ccy, { signed: true })}</span>
          </div>
        ))}
      </div>

      {effect.hidden_in_price.length > 0 && (
        <div className="banner small">
          <strong>Not measured for {effect.hidden_in_price.length} holding(s)</strong>
          They are bought in {ccy} but their value moves with another currency, so their currency effect sits inside
          the price change:{' '}
          {effect.hidden_in_price.map((h) => `${h.name} → ${h.exposure_currency}`).join(', ')}.
        </div>
      )}

      <details className="table-view">
        <summary>Per holding</summary>
        <table className="data">
          <thead>
            <tr>
              <th>Holding</th>
              <th>Listed in</th>
              <th className="num">P&amp;L ({ccy})</th>
              <th className="num">Price part</th>
              <th className="num">Currency part</th>
            </tr>
          </thead>
          <tbody>
            {effect.positions.map((p) => (
              <tr key={p.listing_symbol}>
                <td>
                  {p.name}
                  <span className="sub">{p.listing_symbol}</span>
                </td>
                <td>{p.listing_currency}</td>
                <td className="num">{money(p.pnl, ccy, { signed: true })}</td>
                <td className="num">{money(p.price_effect, ccy, { signed: true })}</td>
                <td className="num">
                  {p.fx_impact == null ? (
                    <Missing reason={`listed in ${ccy}: no currency conversion`} />
                  ) : (
                    money(p.fx_impact, ccy, { signed: true })
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
      <p className="muted small">
        As reported by Trading 212 (cost at the rate you paid, value at its current rate incl. its FX fee), so EUR
        figures can differ slightly from the ECB-based values elsewhere. Zerodha isn’t included: its purchase dates
        aren’t available.
      </p>
    </>
  )
}
