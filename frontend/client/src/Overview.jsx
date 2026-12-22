import { day, percent, price } from './format'
import { useFormat } from './privacy'
import CurrencyEffect from './CurrencyEffect'
import Diversification from './Diversification'
import FundCosts from './FundCosts'
import Markets from './Markets'
import Treemap from './Treemap'
import ValueChart from './ValueChart'

export default function Overview({ data, snapshots, onSelectHolding }) {
  const { money } = useFormat()
  const usedCurrencies = new Set([
    ...data.holdings.map((h) => h.currency),
    ...data.accounts.flatMap((a) => a.cash.map((c) => c.currency)),
  ])
  const fxRows = Object.entries(data.fx_rates).filter(([ccy]) => usedCurrencies.has(ccy))

  return (
    <>
      <section className="section card hero" aria-label="Total value">
        <div>
          <div className="label">Total value</div>
          <div className="value">{money(data.total_eur, 'EUR')}</div>
          <div className="muted small">
            Holdings {money(data.holdings_eur, 'EUR')} · Cash {money(data.cash_eur, 'EUR')}
          </div>
        </div>
        <div className="muted small hero-meta">
          Snapshot of {day(data.as_of)}, version {data.version}
          {!data.major && ' (minor: not every account refreshed)'}
          <br />
          Converted with ECB reference rates of {day(data.fx_date)}
          {data.unvalued.length > 0 && (
            <>
              <br />
              <strong>Total excludes {data.unvalued.length} unvalued position(s)</strong>
            </>
          )}
        </div>
      </section>

      <section className="section">
        <h2>Accounts</h2>
        <div className="account-grid">
          {data.accounts.map((a) => {
            const source = data.sources.find((s) => s.account === a.name)
            return (
            <article className="card account-card" key={a.name}>
              <h3>
                {a.name} <span className="muted small">· {a.base_currency} account · {percent(a.weight)} of total</span>
              </h3>
              <div className="eur">{money(a.eur_total, 'EUR')}</div>
              <dl className="kv">
                {Object.entries(a.local_holdings).map(([ccy, amount]) => (
                  <Row key={ccy} label={`Holdings priced in ${ccy}`} value={money(amount, ccy)} />
                ))}
                <Row label={<strong>All holdings, in EUR</strong>} value={<strong>{money(a.eur_holdings, 'EUR')}</strong>} />
                {a.cash.map((c) => (
                  <Row key={c.currency} label={`Cash (${c.currency})`} value={money(c.amount, c.currency)} />
                ))}
                {a.cash.length === 0 && <Row label="Cash" value={<span className="muted">not tracked</span>} />}
              </dl>
              <p className="muted small" style={{ marginBottom: 0 }}>
                {a.prices.map((p) => `${p.source}, ${day(p.as_of)}`).join('; ')}
              </p>
              {source && !source.refreshed && (
                <p className="small" style={{ marginBottom: 0 }}>
                  <strong>Not refreshed:</strong> same data since version {source.since_version} (
                  {day(source.since_as_of)}).
                </p>
              )}
            </article>
            )
          })}
        </div>
      </section>

      <section className="section">
        <h2>Total value over time</h2>
        <div className="card">
          <ValueChart snapshots={snapshots} />
        </div>
      </section>

      <section className="section">
        <h2>Holdings map</h2>
        <div className="card">
          <Treemap treemap={data.treemap} onSelect={onSelectHolding} />
        </div>
      </section>

      {data.diversification && (
        <section className="section">
          <h2>Diversification</h2>
          <div className="card">
            <Diversification diversification={data.diversification} />
          </div>
        </section>
      )}

      {data.fund_costs && (
        <section className="section">
          <h2>Fund costs</h2>
          <div className="card">
            <FundCosts costs={data.fund_costs} />
          </div>
        </section>
      )}

      <section className="section">
        <h2>Currency effect (Trading 212)</h2>
        <div className="card">
          <CurrencyEffect effect={data.currency_effect} />
        </div>
      </section>

      <section className="section">
        <h2>Markets (context)</h2>
        <div className="card">
          <Markets markets={data.markets} />
        </div>
      </section>

      <section className="section">
        <h2>Exchange rates used</h2>
        <div className="card">
          <dl className="kv" style={{ maxWidth: 360 }}>
            {fxRows.map(([ccy, rate]) => (
              <Row key={ccy} label={`EUR → ${ccy}`} value={`1 EUR = ${price(rate, ccy)}`} />
            ))}
          </dl>
          <p className="muted small" style={{ marginBottom: 0 }}>
            ECB euro reference rates of {day(data.fx_date)}. Broker apps convert at their own rates (Trading 212
            adds an FX fee), so their EUR figures can differ slightly.
          </p>
        </div>
      </section>
    </>
  )
}

function Row({ label, value }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </>
  )
}
