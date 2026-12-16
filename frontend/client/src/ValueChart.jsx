import { useState } from 'react'
import { chartSeries } from './chartSeries'
import { day, signClass } from './format'
import { useFormat } from './privacy'

const W = 1100
const H = 220
const PAD = { top: 16, right: 16, bottom: 28, left: 72 }
const LABEL_ROOM = 104 // extra right padding for the line-end names when there are several lines
const LABEL_GAP = 13 // min vertical distance between two line-end names

// The brokerage total plus one line per account (series="total_eur"), or net worth alone
// (series="net_worth_eur"), whose points are hollow when some outside entries could not be valued.
// Several lines are named at their right ends (no legend box); one line needs no name (the title names it).
export default function ValueChart({ snapshots, series = 'total_eur' }) {
  const netWorth = series === 'net_worth_eur'
  const noun = netWorth ? 'Net worth' : 'Total value'
  // Hollow: minor version (total) or partial net worth (some entries not valued).
  const hollow = (p) => (netWorth ? Number(p.net_worth_unvalued ?? 0) > 0 : !p.major)
  const [hover, setHover] = useState(null) // index into points
  const { money } = useFormat()
  const points = snapshots.filter((s) => s[series] != null)

  if (points.length < 2) {
    return (
      <p className="muted small">
        {points.length} snapshot so far. The {netWorth ? 'net worth' : 'value'}-over-time line appears after your
        next monthly refresh.
      </p>
    )
  }

  const lines = chartSeries(points, series)
  const named = lines.length > 1
  const right = PAD.right + (named ? LABEL_ROOM : 0)
  const xs = points.map((p) => new Date(`${p.as_of}T00:00:00`).getTime())
  const ys = lines.flatMap((l) => l.values).filter((v) => v != null).map(Number)
  const [x0, x1] = [Math.min(...xs), Math.max(...xs)]
  const [yMin, yMax] = [Math.min(...ys), Math.max(...ys)]
  const span = yMax - yMin || Math.max(yMax * 0.05, 1)
  const [lo, hi] = [yMin - span * 0.15, yMax + span * 0.15]
  const sx = (x) => PAD.left + ((x - x0) / (x1 - x0)) * (W - PAD.left - right)
  const sy = (y) => PAD.top + (1 - (Number(y) - lo) / (hi - lo)) * (H - PAD.top - PAD.bottom)
  const px = xs.map(sx)
  const ticks = [yMin, (yMin + yMax) / 2, yMax]

  // A null value breaks the line: each run of values starts a new subpath.
  const pathOf = (values) =>
    values
      .map((v, i) => (v == null ? null : `${i === 0 || values[i - 1] == null ? 'M' : 'L'}${px[i].toFixed(1)},${sy(v).toFixed(1)}`))
      .filter(Boolean)
      .join(' ')

  // Line-end names at each line's last point, pushed apart top to bottom so they never overlap.
  const ends = lines
    .map((l) => {
      const i = l.values.findLastIndex((v) => v != null)
      return { key: l.key, name: l.name, colour: l.colour, x: px[i], y: sy(l.values[i]) }
    })
    .sort((a, b) => a.y - b.y)
  ends.forEach((e, i) => {
    e.labelY = i === 0 ? e.y : Math.max(e.y, ends[i - 1].labelY + LABEL_GAP)
  })

  const onMove = (event) => {
    const box = event.currentTarget.getBoundingClientRect()
    const x = ((event.clientX - box.left) / box.width) * W
    setHover(px.reduce((best, p, i) => (Math.abs(p - x) < Math.abs(px[best] - x) ? i : best), 0))
  }

  const first = points[0]
  const last = points[points.length - 1]
  const at = hover == null ? null : points[hover]
  const anchorY = hover == null ? 0 : Math.min(...lines.map((l) => l.values[hover]).filter((v) => v != null).map(sy))
  return (
    <div className="chart">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={
          `${noun} from ${day(first.as_of)} (${money(first[series], 'EUR')}) to ${day(last.as_of)} (${money(last[series], 'EUR')})` +
          (named ? `, with one line per account: ${lines.slice(1).map((l) => l.name).join(', ')}` : '')
        }
        onMouseMove={onMove}
        onMouseLeave={() => setHover(null)}
      >
        {ticks.map((t) => (
          <g key={t}>
            <line className="grid" x1={PAD.left} x2={W - right} y1={sy(t)} y2={sy(t)} />
            <text className="axis-label" x={PAD.left - 8} y={sy(t) + 4} textAnchor="end">
              {money(t, 'EUR', { digits: 0 })}
            </text>
          </g>
        ))}
        <text className="axis-label" x={px[0]} y={H - 8} textAnchor="start">
          {day(first.as_of)}
        </text>
        <text className="axis-label" x={px[px.length - 1]} y={H - 8} textAnchor="end">
          {day(last.as_of)}
        </text>
        {hover != null && <line className="crosshair" x1={px[hover]} x2={px[hover]} y1={PAD.top} y2={H - PAD.bottom} />}
        {/* Accounts first, so the total line and its dots sit on top. */}
        {[...lines].reverse().map((l, n) => {
          const total = n === lines.length - 1
          return (
            <g key={l.key} style={{ '--line': l.colour }}>
              <path className="line" d={pathOf(l.values)} />
              {/* Total: filled points are complete, hollow ones are minor versions (or partial net worth). */}
              {l.values.map((v, i) =>
                v == null ? null : (
                  <circle
                    key={points[i].as_of}
                    className={total && hollow(points[i]) ? 'dot minor' : 'dot'}
                    cx={px[i]}
                    cy={sy(v)}
                    r={total ? (hover === i ? 6 : hollow(points[i]) ? 3.5 : 4.5) : hover === i ? 4.5 : 3}
                  />
                ),
              )}
            </g>
          )
        })}
        {named &&
          ends.map((e) => (
            <text key={e.key} className="line-name" x={e.x + 10} y={e.labelY + 4}>
              {e.name}
            </text>
          ))}
        {/* Hit area larger than the marks */}
        <rect x={PAD.left} y={0} width={W - PAD.left - right} height={H} fill="transparent" />
      </svg>
      {at && (
        <div
          className="tooltip"
          style={{ left: `${Math.min(Math.max((px[hover] / W) * 100, 14), 86)}%`, top: `${(anchorY / H) * 100}%` }}
        >
          {named ? (
            <>
              <span className="sub">
                v{at.version} · {day(at.as_of)}
                {!at.major && ' · not every account refreshed'}
              </span>
              <table className="tooltip-rows">
                <tbody>
                  {lines.map((l) =>
                    l.values[hover] == null ? null : (
                      <tr key={l.key}>
                        <td>
                          <span className="swatch" style={{ background: l.colour }} aria-hidden="true" /> {l.name}
                        </td>
                        <td className="num">
                          <strong>{money(l.values[hover], 'EUR')}</strong>
                        </td>
                        <td className={`num ${signClass(l.changes[hover])}`}>
                          {l.changes[hover] != null && money(l.changes[hover], 'EUR', { signed: true })}
                        </td>
                      </tr>
                    ),
                  )}
                </tbody>
              </table>
              {hover > 0 && <span className="sub">Change since each line's previous snapshot</span>}
            </>
          ) : (
            <>
              <strong>{money(at[series], 'EUR')}</strong>
              <span className="sub">
                v{at.version} · {day(at.as_of)}
                {netWorth
                  ? hollow(at) && ` · excludes ${at.net_worth_unvalued} ${at.net_worth_unvalued === 1 ? 'entry' : 'entries'}`
                  : !at.major && ' · not every account refreshed'}
              </span>
            </>
          )}
        </div>
      )}
      {points.some(hollow) && (
        <p className="muted small chart-key">
          {netWorth
            ? '● every entry valued · ○ partial: some entries could not be valued and are left out'
            : '● major version (every account refreshed) · ○ minor version (some accounts carried forward); dots on the total line'}
        </p>
      )}
      <details className="table-view">
        <summary>Show as table</summary>
        <table className="data">
          <thead>
            <tr>
              <th>Snapshot</th>
              <th>Version</th>
              <th className="num">{netWorth ? 'Net worth (EUR)' : 'Total (EUR)'}</th>
              {lines.slice(1).map((l) => (
                <th key={l.key} className="num">
                  {l.name} (EUR)
                </th>
              ))}
              <th>FX date</th>
            </tr>
          </thead>
          <tbody>
            {points.map((p, i) => (
              <tr key={p.as_of}>
                <td>{day(p.as_of)}</td>
                <td>{p.version}</td>
                <td className="num">{money(p[series], 'EUR')}</td>
                {lines.slice(1).map((l) => (
                  <td key={l.key} className="num">
                    {l.values[i] == null ? '—' : money(l.values[i], 'EUR')}
                  </td>
                ))}
                <td>{day(p.fx_date)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  )
}
