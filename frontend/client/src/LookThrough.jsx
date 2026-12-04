import { useState } from 'react'
import Bars from './Bars'
import { day, percent } from './format'
import { useFormat } from './privacy'

// What the portfolio holds underneath its ETFs. Descriptive only; every number comes from the backend.
export default function LookThrough({ lookthrough }) {
  const [split, setSplit] = useState(true)
  const { money } = useFormat()
  if (!lookthrough) return null
  const done = lookthrough.etfs.filter((e) => e.looked_through)
  const notDone = lookthrough.etfs.filter((e) => !e.looked_through)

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

      <p className="small" style={{ marginTop: 0 }}>
        {done.map((e) => (
          <span key={e.isin} className="lt-status">
            ✓ <strong>{e.name}</strong>: split into {e.constituents} holdings as of {day(e.holdings_as_of)} (
            {e.issuer === 'ssga' ? 'State Street SPDR' : e.issuer})
          </span>
        ))}
        {notDone.map((e) => (
          <span key={e.isin} className="lt-status muted">
            – <strong>{e.name}</strong>: not split ({e.reason})
          </span>
        ))}
      </p>

      <Bars buckets={split ? lookthrough.sectors : lookthrough.sectors_direct} />

      <h4 style={{ margin: '18px 0 6px' }}>Largest underlying companies</h4>
      <p className="muted small" style={{ marginTop: 0 }}>
        Held directly and through split ETFs, merged by ISIN ({lookthrough.companies_count} companies in total).
      </p>
      <div className="table-wrap">
        <table className="data">
          <thead>
            <tr>
              <th>Company</th>
              <th>Sector</th>
              <th className="num">Total</th>
              <th className="num">Share</th>
              <th className="num">Direct</th>
              <th className="num">Via ETFs</th>
            </tr>
          </thead>
          <tbody>
            {lookthrough.top_companies.map((c) => (
              <tr key={c.isin}>
                <td>
                  {c.name}
                  <span className="sub">{c.isin}</span>
                </td>
                <td>{c.sector ?? <span className="muted">—</span>}</td>
                <td className="num">{money(c.eur_value, 'EUR')}</td>
                <td className="num">{percent(c.weight, 2)}</td>
                <td className="num">{Number(c.direct) ? money(c.direct, 'EUR') : <span className="muted">—</span>}</td>
                <td className="num" title={c.via.map((v) => `${v.etf}: ${money(v.eur_value, 'EUR')}`).join('\n')}>
                  {c.via.length ? (
                    <>
                      {money(c.via_total, 'EUR')}
                      <span className="sub">{c.via.length === 1 ? c.via[0].etf : `${c.via.length} ETFs`}</span>
                    </>
                  ) : (
                    <span className="muted">—</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}
