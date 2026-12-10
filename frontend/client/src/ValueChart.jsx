import { useState } from 'react'
import { day } from './format'
import { useFormat } from './privacy'

const W = 1100
const H = 220
const PAD = { top: 16, right: 16, bottom: 28, left: 72 }

// One series per snapshot, so no legend (the title names it): the brokerage total, or net worth
// (series="net_worth_eur"), whose points are hollow when some outside entries could not be valued.
export default function ValueChart({ snapshots, series = 'total_eur' }) {
  const netWorth = series === 'net_worth_eur'
  const noun = netWorth ? 'Net worth' : 'Total value'
  // Hollow: minor version (total) or partial net worth (some entries not valued).
  const hollow = (p) => (netWorth ? Number(p.net_worth_unvalued ?? 0) > 0 : !p.major)
  const [hover, setHover] = useState(null)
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

  const xs = points.map((p) => new Date(`${p.as_of}T00:00:00`).getTime())
  const ys = points.map((p) => Number(p[series]))
  const [x0, x1] = [Math.min(...xs), Math.max(...xs)]
  const [yMin, yMax] = [Math.min(...ys), Math.max(...ys)]
  const span = yMax - yMin || Math.max(yMax * 0.05, 1)
  const [lo, hi] = [yMin - span * 0.15, yMax + span * 0.15]
  const sx = (x) => PAD.left + ((x - x0) / (x1 - x0)) * (W - PAD.left - PAD.right)
  const sy = (y) => PAD.top + (1 - (y - lo) / (hi - lo)) * (H - PAD.top - PAD.bottom)
  const coords = points.map((p, i) => ({ ...p, x: sx(xs[i]), y: sy(ys[i]) }))
  const path = coords.map((c, i) => `${i ? 'L' : 'M'}${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' ')
  const ticks = [yMin, (yMin + yMax) / 2, yMax]

  const onMove = (event) => {
    const box = event.currentTarget.getBoundingClientRect()
    const x = ((event.clientX - box.left) / box.width) * W
    const nearest = coords.reduce((best, c) => (Math.abs(c.x - x) < Math.abs(best.x - x) ? c : best))
    setHover(nearest)
  }

  const first = points[0]
  const last = points[points.length - 1]
  return (
    <div className="chart">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`${noun} from ${day(first.as_of)} (${money(first[series], 'EUR')}) to ${day(last.as_of)} (${money(last[series], 'EUR')})`}
        onMouseMove={onMove}
        onMouseLeave={() => setHover(null)}
      >
        {ticks.map((t) => (
          <g key={t}>
            <line className="grid" x1={PAD.left} x2={W - PAD.right} y1={sy(t)} y2={sy(t)} />
            <text className="axis-label" x={PAD.left - 8} y={sy(t) + 4} textAnchor="end">
              {money(t, 'EUR', { digits: 0 })}
            </text>
          </g>
        ))}
        <text className="axis-label" x={coords[0].x} y={H - 8} textAnchor="start">
          {day(first.as_of)}
        </text>
        <text className="axis-label" x={coords[coords.length - 1].x} y={H - 8} textAnchor="end">
          {day(last.as_of)}
        </text>
        <path className="line" d={path} />
        {hover && <line className="crosshair" x1={hover.x} x2={hover.x} y1={PAD.top} y2={H - PAD.bottom} />}
        {/* Filled points are complete; hollow ones are minor versions (total) or partial net worth. */}
        {coords.map((c) => (
          <circle
            key={c.as_of}
            className={hollow(c) ? 'dot minor' : 'dot'}
            cx={c.x}
            cy={c.y}
            r={hover?.as_of === c.as_of ? 6 : hollow(c) ? 3.5 : 4.5}
          />
        ))}
        {/* Hit area larger than the marks */}
        <rect x={PAD.left} y={0} width={W - PAD.left - PAD.right} height={H} fill="transparent" />
      </svg>
      {hover && (
        <div className="tooltip" style={{ left: `${(hover.x / W) * 100}%`, top: `${(hover.y / H) * 100}%` }}>
          <strong>{money(hover[series], 'EUR')}</strong>
          <span className="sub">
            v{hover.version} · {day(hover.as_of)}
            {netWorth
              ? hollow(hover) && ` · excludes ${hover.net_worth_unvalued} ${hover.net_worth_unvalued === 1 ? 'entry' : 'entries'}`
              : !hover.major && ' · not every account refreshed'}
          </span>
        </div>
      )}
      {points.some(hollow) && (
        <p className="muted small chart-key">
          {netWorth
            ? '● every entry valued · ○ partial: some entries could not be valued and are left out'
            : '● major version (every account refreshed) · ○ minor version (some accounts carried forward)'}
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
              <th>FX date</th>
            </tr>
          </thead>
          <tbody>
            {points.map((p) => (
              <tr key={p.as_of}>
                <td>{day(p.as_of)}</td>
                <td>{p.version}</td>
                <td className="num">{money(p[series], 'EUR')}</td>
                <td>{day(p.fx_date)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  )
}
