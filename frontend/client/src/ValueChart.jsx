import { useState } from 'react'
import { day } from './format'
import { useFormat } from './privacy'

const W = 1100
const H = 220
const PAD = { top: 16, right: 16, bottom: 28, left: 72 }

// Total portfolio value per snapshot: a single series, so no legend (the title names it).
export default function ValueChart({ snapshots }) {
  const [hover, setHover] = useState(null)
  const { money } = useFormat()
  const points = snapshots.filter((s) => s.total_eur != null)

  if (points.length < 2) {
    return (
      <p className="muted small">
        {points.length} snapshot so far. The value-over-time line appears after your next monthly refresh.
      </p>
    )
  }

  const xs = points.map((p) => new Date(`${p.as_of}T00:00:00`).getTime())
  const ys = points.map((p) => Number(p.total_eur))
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
        aria-label={`Total value from ${day(first.as_of)} (${money(first.total_eur, 'EUR')}) to ${day(last.as_of)} (${money(last.total_eur, 'EUR')})`}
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
        {/* Major versions are filled; minor versions (not every account refreshed) are hollow. */}
        {coords.map((c) => (
          <circle
            key={c.as_of}
            className={c.major ? 'dot' : 'dot minor'}
            cx={c.x}
            cy={c.y}
            r={hover?.as_of === c.as_of ? 6 : c.major ? 4.5 : 3.5}
          />
        ))}
        {/* Hit area larger than the marks */}
        <rect x={PAD.left} y={0} width={W - PAD.left - PAD.right} height={H} fill="transparent" />
      </svg>
      {hover && (
        <div className="tooltip" style={{ left: `${(hover.x / W) * 100}%`, top: `${(hover.y / H) * 100}%` }}>
          <strong>{money(hover.total_eur, 'EUR')}</strong>
          <span className="sub">
            v{hover.version} · {day(hover.as_of)}
            {!hover.major && ' · not every account refreshed'}
          </span>
        </div>
      )}
      {points.some((p) => !p.major) && (
        <p className="muted small chart-key">
          ● major version (every account refreshed) · ○ minor version (some accounts carried forward)
        </p>
      )}
      <details className="table-view">
        <summary>Show as table</summary>
        <table className="data">
          <thead>
            <tr>
              <th>Snapshot</th>
              <th>Version</th>
              <th className="num">Total (EUR)</th>
              <th>FX date</th>
            </tr>
          </thead>
          <tbody>
            {points.map((p) => (
              <tr key={p.as_of}>
                <td>{day(p.as_of)}</td>
                <td>{p.version}</td>
                <td className="num">{money(p.total_eur, 'EUR')}</td>
                <td>{day(p.fx_date)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  )
}
