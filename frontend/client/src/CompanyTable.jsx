import { useState } from 'react'
import { percent } from './format'
import { useFormat } from './privacy'

const SHOWN = 50
// Neutral categorical series (index.css): direct first, then each ETF in source order (cycling).
const PART_COLOURS = ['--cat-1', '--cat-2', '--cat-3', '--cat-4', '--cat-5', '--cat-6']
const partColour = (sourceIndex) => PART_COLOURS[(sourceIndex + 1) % PART_COLOURS.length]

// Direct plus per-ETF parts, as a stacked bar; the tooltip lists each part with its amount.
function SplitBar({ row, sources }) {
  const { money } = useFormat()
  // Matched by ETF ISIN (two ETFs may share a name); by name only for data without an ISIN.
  const byIsin = new Map(row.via.filter((v) => v.isin).map((v) => [v.isin, v.eur_value]))
  const byName = new Map(row.via.filter((v) => !v.isin).map((v) => [v.etf, v.eur_value]))
  const parts = []
  if (Number(row.direct)) parts.push({ key: 'direct', name: 'Direct', value: row.direct, colour: PART_COLOURS[0] })
  sources.forEach((s, i) => {
    const value = byIsin.get(s.isin) ?? byName.get(s.name)
    if (value != null) parts.push({ key: s.isin, name: s.name, value, colour: partColour(i) })
  })
  const total = parts.reduce((sum, p) => sum + Number(p.value), 0) || 1
  const text = parts.map((p) => `${p.name}: ${money(p.value, 'EUR')}`)
  return (
    <div className="company-split" role="img" aria-label={text.join(', ')} title={text.join('\n')}>
      {parts.map((p) => (
        <div key={p.key} style={{ width: `${(Number(p.value) / total) * 100}%`, background: `var(${p.colour})` }} />
      ))}
    </div>
  )
}

// Which colour in the split bar is which part: Direct, then each split ETF in source order.
function SplitLegend({ sources }) {
  return (
    <ul className="split-legend" aria-label="Split colours">
      <li>
        <span className="fund-swatch" style={{ background: `var(${PART_COLOURS[0]})` }} /> Direct
      </li>
      {sources.map((s, i) =>
        s.looked_through ? (
          <li key={s.isin}>
            <span className="fund-swatch" style={{ background: `var(${partColour(i)})` }} /> {s.name}
          </li>
        ) : null,
      )}
    </ul>
  )
}

export default function CompanyTable({ companies }) {
  const { money } = useFormat()
  const [query, setQuery] = useState('')
  const [all, setAll] = useState(false)
  const q = query.trim().toLowerCase()
  const matches = q
    ? companies.rows.filter((r) => r.name.toLowerCase().includes(q) || r.isins.some((i) => i.toLowerCase().includes(q)))
    : companies.rows
  const rows = all || q ? matches : matches.slice(0, SHOWN)

  return (
    <>
      <div className="toolbar">
        <input
          type="search"
          id="company-search"
          name="company-search"
          placeholder="Search by name or ISIN"
          aria-label="Search companies by name or ISIN"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <span className="muted small">
          {q ? `${matches.length} of ${companies.count} companies` : `${companies.count} companies`}
        </span>
      </div>
      <SplitLegend sources={companies.sources} />
      <div className="table-wrap">
        <table className="data">
          <thead>
            <tr>
              <th>Company</th>
              <th>Sector</th>
              <th className="num">Total</th>
              <th className="num">Share</th>
              <th>Split</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key}>
                <td>
                  {r.name}
                  <span className="sub">{r.isins.join(' · ')}</span>
                </td>
                <td>{r.sector ?? <span className="muted">—</span>}</td>
                <td className="num">{money(r.eur_value, 'EUR')}</td>
                <td className="num">{percent(r.weight, 2)}</td>
                <td>
                  <SplitBar row={r} sources={companies.sources} />
                </td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td colSpan={5} className="muted">
                  {q ? 'No companies match.' : 'No companies to show.'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {!all && !q && matches.length > SHOWN && (
        <p>
          <button type="button" onClick={() => setAll(true)}>
            Show all {companies.count}
          </button>
        </p>
      )}
      {companies.blocks.map((b) => (
        <p key={b.key} className="muted small" style={{ margin: '4px 0' }}>
          {b.key}: {percent(b.weight, 2)}
        </p>
      ))}
    </>
  )
}
