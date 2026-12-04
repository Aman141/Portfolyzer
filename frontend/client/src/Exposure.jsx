import Bars from './Bars'
import LookThrough from './LookThrough'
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
      <section className="card section" aria-labelledby="lookthrough-title">
        <h3 id="lookthrough-title" style={{ margin: '0 0 8px' }}>
          Sectors and underlying companies
        </h3>
        <LookThrough lookthrough={data.lookthrough} />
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
