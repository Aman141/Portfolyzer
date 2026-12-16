import { useState } from 'react'
import Bars from './Bars'
import { day } from './format'

// What the portfolio holds underneath its ETFs. Descriptive only; every number comes from the backend.
export default function LookThrough({ lookthrough }) {
  const [split, setSplit] = useState(true)
  if (!lookthrough) return null

  return (
    <>
      <div className="toolbar">
        <div className="segmented" role="group" aria-label="Sector view">
          <button type="button" aria-pressed={split} onClick={() => setSplit(true)}>
            With look-through
          </button>
          <button type="button" aria-pressed={!split} onClick={() => setSplit(false)}>
            Direct only
          </button>
        </div>
        <span className="muted small">
          {split ? 'ETFs split into what they hold (issuer weights).' : 'ETFs counted as one block each.'}
        </span>
      </div>

      <SourceLine etfs={lookthrough.etfs} />

      <Bars buckets={split ? lookthrough.sectors : lookthrough.sectors_direct} />
    </>
  )
}

// Which ETFs were split into holdings, and from which file; the rest stay one block with a reason.
export function SourceLine({ etfs }) {
  return (
    <p className="small" style={{ marginTop: 0 }}>
      {etfs.map((e) =>
        e.looked_through ? (
          <span key={e.isin} className="lt-status">
            ✓ <strong>{e.name}</strong>:{' '}
            {e.proxy
              ? `split using index weights from ${e.label}, as of ${day(e.holdings_as_of)}`
              : `split into ${e.constituents} holdings as of ${day(e.holdings_as_of)} (${e.issuer_name})`}
          </span>
        ) : (
          <span key={e.isin} className="lt-status muted">
            – <strong>{e.name}</strong>: not split ({e.reason})
          </span>
        ),
      )}
    </p>
  )
}
