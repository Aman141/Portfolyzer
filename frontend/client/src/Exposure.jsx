import { label, percent } from './format'
import { useFormat } from './privacy'
import WhatIf from './WhatIf'

const DIMENSIONS = [
  { key: 'asset_class', title: 'Asset class' },
  { key: 'exposure_currency', title: 'Currency exposure', note: 'The currency each holding’s value moves with, not the currency it was bought in.' },
  { key: 'region', title: 'Region' },
  { key: 'account', title: 'Account' },
]

// Descriptive only: what the portfolio holds today. No targets, no recommendations.
export default function Exposure({ data }) {
  const { money } = useFormat()
  return (
    <>
      <p className="muted small">
        Breakdown of the total {money(data.total_eur, 'EUR')} (holdings and cash) as of the snapshot. Classification
        comes from <code>config/instruments.yaml</code>; edit it to change how a holding is counted.
      </p>
      {data.unclassified.length > 0 && (
        <div className="banner" role="status">
          <strong>⚠ {data.unclassified.length} holding(s) are unclassified</strong>
          {data.unclassified.join(', ')}. Add their ISINs to <code>config/instruments.yaml</code>; until then they
          appear as “Unclassified” below.
        </div>
      )}
      <section className="card section" aria-labelledby="whatif-title">
        <h3 id="whatif-title" style={{ margin: '0 0 8px' }}>
          What if currencies move?
        </h3>
        <WhatIf whatif={data.whatif} />
      </section>
      <div className="exposure-grid">
        {DIMENSIONS.map((d) => (
          <section className="card" key={d.key} aria-labelledby={`exp-${d.key}`}>
            <h3 id={`exp-${d.key}`}>{d.title}</h3>
            {d.note && <p className="muted small" style={{ marginTop: -6 }}>{d.note}</p>}
            <Bars buckets={data.exposure[d.key]} />
          </section>
        ))}
      </div>
    </>
  )
}

function Bars({ buckets }) {
  const { money } = useFormat()
  const max = Math.max(...buckets.map((b) => Number(b.weight ?? 0)), 0.0001)
  return (
    <>
      <div className="bars">
        {buckets.map((b) => {
          const name = label(b.key)
          const share = percent(b.weight)
          return (
            <div key={b.key} style={{ display: 'contents' }} title={`${name}: ${money(b.eur_value, 'EUR')} (${share})`}>
              <span>{name}</span>
              <div className="bar-track" aria-hidden="true">
                <div
                  className={`bar ${b.key === 'unclassified' ? 'muted-bar' : ''}`}
                  style={{ width: `${(Number(b.weight ?? 0) / max) * 100}%` }}
                />
              </div>
              <span className="bar-value">
                {share} <span className="muted small">{money(b.eur_value, 'EUR', { digits: 0 })}</span>
              </span>
            </div>
          )
        })}
      </div>
      <details className="table-view">
        <summary>Show as table</summary>
        <table className="data">
          <thead>
            <tr>
              <th>Bucket</th>
              <th className="num">EUR</th>
              <th className="num">Share</th>
            </tr>
          </thead>
          <tbody>
            {buckets.map((b) => (
              <tr key={b.key}>
                <td>{label(b.key)}</td>
                <td className="num">{money(b.eur_value, 'EUR')}</td>
                <td className="num">{percent(b.weight, 2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </>
  )
}
