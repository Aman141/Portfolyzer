import { useState } from 'react'
import { percent, signedPercent } from './format'

const R = 60 // circle radius in the drawing; the offset between centres shrinks as overlap grows
const FUND = ['var(--cat-1)', 'var(--cat-2)']

const signed = (fraction) => signedPercent(Number(fraction) * 100)

// Order-independent lookup: weights are always returned from the point of view of (first, second).
function findPair(pairs, first, second) {
  for (const p of pairs) {
    if (p.a === first && p.b === second) return p
    if (p.a === second && p.b === first) {
      return {
        ...p,
        a: p.b,
        b: p.a,
        a_also: p.b_also,
        b_also: p.a_also,
        sector_diff: Object.fromEntries(Object.entries(p.sector_diff).map(([k, v]) => [k, String(-Number(v))])),
        top_shared: p.top_shared.map((t) => ({ ...t, a: t.b, b: t.a })),
      }
    }
  }
  return null
}

function Circles({ overlap, names }) {
  const o = Math.min(1, Math.max(0, Number(overlap)))
  const d = 2 * R * (1 - o)
  const width = 2 * R + d + 4
  const cy = R + 2
  return (
    <svg
      viewBox={`0 0 ${width} ${2 * R + 4}`}
      role="img"
      aria-label={`${names[0]} and ${names[1]} overlap by ${percent(overlap, 0)} by weight`}
    >
      <circle cx={R + 2} cy={cy} r={R} fill={FUND[0]} fillOpacity="0.55" stroke={FUND[0]} strokeWidth="2" />
      <circle cx={R + 2 + d} cy={cy} r={R} fill={FUND[1]} fillOpacity="0.55" stroke={FUND[1]} strokeWidth="2" />
    </svg>
  )
}

function SectorDrift({ diff, names }) {
  const rows = Object.entries(diff)
    .map(([sector, v]) => [sector, Number(v)])
    .sort((x, y) => y[1] - x[1])
  if (rows.length === 0) return null
  const max = Math.max(...rows.map(([, v]) => Math.abs(v))) || 1
  return (
    <div>
      <h4 style={{ margin: '0 0 4px' }}>Sector drift</h4>
      <div className="drift-legend">
        <span>
          <span className="fund-swatch" style={{ background: FUND[0] }} /> More in {names[0]}
        </span>
        <span>
          <span className="fund-swatch" style={{ background: FUND[1] }} /> More in {names[1]}
        </span>
      </div>
      <div className="drift" role="table" aria-label={`Sector weight in ${names[0]} minus ${names[1]}`}>
        {rows.map(([sector, v]) => (
          <div className="drift-row" role="row" key={sector}>
            <span role="cell">{sector}</span>
            <span className="drift-track" role="cell">
              <span
                className={`drift-bar ${v < 0 ? 'neg' : 'pos'}`}
                style={{ width: `${(Math.abs(v) / max) * 50}%`, background: v < 0 ? FUND[1] : FUND[0] }}
              />
            </span>
            <span className="drift-value" role="cell">
              {signed(v)}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}

export default function Overlap({ overlap }) {
  const sides = overlap?.sides ?? []
  const pairs = overlap?.pairs ?? []
  const [picked, setPicked] = useState(() => (pairs[0] ? [pairs[0].a, pairs[0].b] : [sides[0]?.key, sides[1]?.key]))

  if (sides.length < 2) {
    return (
      <div style={{ marginTop: 16 }}>
        <h4 style={{ margin: '0 0 4px' }}>Overlap</h4>
        <p className="muted small">Overlap needs at least two split ETFs, or one split ETF and direct shares.</p>
      </div>
    )
  }

  const [first, second] = picked
  const nameOf = (k) => sides.find((s) => s.key === k)
  const s1 = nameOf(first)
  const s2 = nameOf(second)
  const same = first === second
  const pair = !same && s1 && s2 ? findPair(pairs, first, second) : null
  const names = [s1?.name ?? '', s2?.name ?? '']

  const picker = (label, idx) => (
    <label>
      <span className="fund-swatch" style={{ background: FUND[idx] }} />
      {label}
      <select
        name={`overlap-fund-${idx + 1}`}
        value={picked[idx]}
        onChange={(e) => setPicked(idx === 0 ? [e.target.value, second] : [first, e.target.value])}
      >
        {sides.map((s) => (
          <option key={s.key} value={s.key}>
            {s.name}
          </option>
        ))}
      </select>
    </label>
  )

  return (
    <div style={{ marginTop: 16 }}>
      <h4 style={{ margin: '0 0 8px' }}>Overlap</h4>
      <div className="overlap-pickers">
        {picker('Fund 1', 0)}
        {picker('Fund 2', 1)}
      </div>
      {same && <p className="muted small">Pick two different holdings.</p>}
      {!same && !pair && <p className="muted small">No overlap data for this pair.</p>}
      {pair && (
        <>
          <div className="overlap-grid">
            <div>
              <div className="overlap-venn">
                <Circles overlap={pair.overlap} names={names} />
                <div>
                  <span className="overlap-figure">{percent(pair.overlap, 0)}</span>
                  <span className="overlap-caption">overlap by weight</span>
                  <span className="overlap-figure">{pair.shared}</span>
                  <span className="overlap-caption">shared companies</span>
                </div>
              </div>
              <div className="overlap-sides">
                {[
                  [s1, pair.a_also, names[1], 0],
                  [s2, pair.b_also, names[0], 1],
                ].map(([s, also, other, i]) => (
                  <div className="overlap-side" key={s.key}>
                    <span className="fund-swatch" style={{ background: FUND[i] }} />
                    <strong>{s.name}</strong>
                    <span className="muted small">{s.companies} companies</span>
                    <span className="small">
                      {percent(also, 0)} also in {other}
                    </span>
                  </div>
                ))}
              </div>
            </div>
            <SectorDrift diff={pair.sector_diff} names={names} />
          </div>
          {pair.same_file && (
            <p className="muted small">
              Both are split with the same index file, so they overlap fully by construction.
            </p>
          )}
          {pair.top_shared.length > 0 && (
            <div className="table-wrap">
              <table className="data">
                <thead>
                  <tr>
                    <th>Company</th>
                    <th className="num">In {names[0]}</th>
                    <th className="num">In {names[1]}</th>
                  </tr>
                </thead>
                <tbody>
                  {pair.top_shared.map((t) => (
                    <tr key={t.key}>
                      <td>{t.name}</td>
                      <td className="num">{percent(t.a, 2)}</td>
                      <td className="num">{percent(t.b, 2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  )
}
