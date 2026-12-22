import Bars from './Bars'
import { day, KIND_LABELS, label, MASK, percent } from './format'
import EmergencyFund from './EmergencyFund'
import { Missing } from './Missing'
import { useFormat } from './privacy'
import ValueChart from './ValueChart'

const negative = (value) => (value == null || Number(value) === 0 ? value : `-${value}`)
// Loader messages avoid amounts, but a YAML error or a date can still carry digits: hide them with the amounts.
const maskDigits = (text) => text.replace(/\d[\d.,\s]*\d|\d/g, MASK)

// Net worth: brokerage value plus hand-kept outside assets, minus debts. Missing is never shown as zero.
export default function NetWorth({ data, snapshots }) {
  const { money, hidden } = useFormat()
  const nw = data.net_worth

  if (nw == null) {
    return (
      <section className="section card">
        <p>
          No outside assets yet: create <code>data/assets.yaml</code> (format: <code>config/assets.example.yaml</code>)
          and run <code>make refresh</code>.
        </p>
      </section>
    )
  }

  return (
    <>
      <section className="section card hero" aria-label="Net worth">
        <div>
          <div className="label">Net worth</div>
          <div className="value">{money(nw.total_eur, 'EUR')}</div>
          <div className="muted small">
            In the market {money(nw.market_eur, 'EUR')} · Outside {money(nw.outside_eur, 'EUR')} · Debts{' '}
            {money(negative(nw.liabilities_eur), 'EUR')}
          </div>
        </div>
      </section>

      {nw.partial && (
        <div className="banner" role="status">
          <strong>Net worth excludes {nw.unvalued_count} {nw.unvalued_count === 1 ? 'entry' : 'entries'}</strong>
          <ul>
            {nw.unvalued.map((u) => (
              <li key={`${u.name}:${u.reason}`}>
                {u.name}: {hidden ? maskDigits(u.reason) : u.reason}
              </li>
            ))}
          </ul>
        </div>
      )}

      <EmergencyFund e={nw.emergency} />

      <section className="section">
        <h2>By kind</h2>
        <div className="card">
          <Bars buckets={nw.by_kind} labels={KIND_LABELS} />
        </div>
      </section>

      <section className="section">
        <h2>By currency</h2>
        <div className="card">
          <Bars buckets={nw.by_currency} />
          {nw.liabilities_by_currency.length > 0 && (
            <>
              <h3>Debts by currency</h3>
              <table className="data">
                <thead>
                  <tr>
                    <th>Currency</th>
                    <th className="num">EUR</th>
                  </tr>
                </thead>
                <tbody>
                  {nw.liabilities_by_currency.map((l) => (
                    <tr key={l.key}>
                      <td>{l.key}</td>
                      <td className="num">{money(negative(l.eur_value), 'EUR')}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </div>
      </section>

      <section className="section">
        <h2>Every entry</h2>
        <div className="card">
          <div className="scroll-x">
          <table className="data">
            <thead>
              <tr>
                <th>Asset</th>
                <th>Type</th>
                <th>Region</th>
                <th className="num">Value (own currency)</th>
                <th className="num">EUR</th>
                <th className="num">Share</th>
                <th>As of</th>
              </tr>
            </thead>
            <tbody>
              {nw.rows.map((r, i) => (
                <tr key={`${i}:${r.kind}:${r.name}`}>
                  <td>
                    {r.name}
                    {r.kind === 'deposit' && (r.rate != null || r.maturity != null) && (
                      <div className="muted small">
                        {r.rate != null && `${r.rate}% rate`}
                        {r.rate != null && r.maturity != null && ' · '}
                        {r.maturity != null && `matures ${day(r.maturity)}`}
                      </div>
                    )}
                    {r.note && <div className="muted small">{hidden ? maskDigits(r.note) : r.note}</div>}
                  </td>
                  <td>{KIND_LABELS[r.kind] ?? r.kind}</td>
                  <td>{r.region ? label(r.region) : <Missing reason="No region given" />}</td>
                  <td className="num">{money(r.value_local, r.currency)}</td>
                  <td className="num">{money(r.value_eur, 'EUR')}</td>
                  <td className="num">{r.weight == null ? <Missing reason="No share available" /> : percent(r.weight)}</td>
                  <td>
                    {r.as_of ? day(r.as_of) : <span className="muted">snapshot</span>}
                    {r.stale && (
                      <>
                        {' '}
                        <span className="chip warn" title="This value has not been updated for a long time">
                          stale
                        </span>
                      </>
                    )}
                  </td>
                </tr>
              ))}
              {nw.liabilities.map((l, i) => (
                <tr key={`debt:${i}:${l.name}`}>
                  <td>
                    {l.name}
                    {(l.rate != null || l.secured_by) && (
                      <div className="muted small">
                        {l.rate != null && `${l.rate}% rate`}
                        {l.rate != null && l.secured_by && ' · '}
                        {l.secured_by && `secured by ${l.secured_by}`}
                      </div>
                    )}
                    {l.note && <div className="muted small">{hidden ? maskDigits(l.note) : l.note}</div>}
                  </td>
                  <td>Debt</td>
                  <td>
                    <Missing reason="Debts have no region" />
                  </td>
                  <td className="num">{money(negative(l.value_local), l.currency)}</td>
                  <td className="num">{money(negative(l.value_eur), 'EUR')}</td>
                  <td className="num">
                    <Missing reason="Debts are not part of the shares of gross assets" />
                  </td>
                  <td>
                    {day(l.as_of)}
                    {l.stale && (
                      <>
                        {' '}
                        <span className="chip warn" title="This value has not been updated for a long time">
                          stale
                        </span>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
          <p className="muted small">Shares are of gross assets (in the market plus outside); debts are subtracted only in the total.</p>
        </div>
      </section>

      <section className="section">
        <h2>Net worth over time</h2>
        <div className="card">
          <ValueChart snapshots={snapshots} series="net_worth_eur" />
          <p className="muted small">Net worth at each snapshot: assets in the market and outside, minus debts.</p>
        </div>
      </section>

      {nw.problems.length > 0 && (
        <div className="banner" role="status">
          <strong>⚠ Needs attention</strong>
          <ul>
            {nw.problems.map((p) => (
              <li key={p}>{hidden ? maskDigits(p) : p}</li>
            ))}
          </ul>
        </div>
      )}
    </>
  )
}
