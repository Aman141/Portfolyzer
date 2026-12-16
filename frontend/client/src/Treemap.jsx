import { useLayoutEffect, useRef, useState } from 'react'
import { label, percent, signedPercent } from './format'
import { useFormat } from './privacy'
import { layoutValues, squarify } from './squarify'

const GROUPINGS = [
  { key: 'account', title: 'Account' },
  { key: 'asset_class', title: 'Asset class' },
  { key: 'exposure_currency', title: 'Currency exposure' },
]

// Diverging P&L scale: green = gain, red = loss, gray = within ±1%; the bigger the move, the stronger the colour.
// The two arms are lightness-matched (OKLCH), so equal moves look equally strong.
// Bin edges in % (own currency); the sign is always printed on the tile as well.
const PNL_BINS = [
  { key: 'loss3', test: (p) => p <= -20, label: '≤ −20%' },
  { key: 'loss2', test: (p) => p <= -5, label: '−20 … −5%' },
  { key: 'loss1', test: (p) => p <= -1, label: '−5 … −1%' },
  { key: 'flat', test: (p) => p < 1, label: '±1%' },
  { key: 'gain1', test: (p) => p < 5, label: '+1 … +5%' },
  { key: 'gain2', test: (p) => p < 20, label: '+5 … +20%' },
  { key: 'gain3', test: () => true, label: '≥ +20%' },
]
const binOf = (pct) => (pct == null ? 'cash' : PNL_BINS.find((b) => b.test(Number(pct))).key)

const HEADER = 20 // px reserved for each group's label
const MIN_TILE_AREA = 96 * 56 // px²: room for a name and a P&L line, so no holding shrinks to a sliver

export default function Treemap({ treemap, onSelect }) {
  const [groupBy, setGroupBy] = useState('account')
  const [hover, setHover] = useState(null)
  const { money, hidden } = useFormat()
  const box = useRef(null)
  const [width, setWidth] = useState(0)

  useLayoutEffect(() => {
    const element = box.current
    if (!element) return
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)))
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  const height = width && width < 600 ? 520 : 420
  const groups = treemap[groupBy] ?? []
  const groupRects = width ? squarify(layoutValues(groups, MIN_TILE_AREA / (width * height)), { x: 0, y: 0, w: width, h: height }) : []
  const tiles = groupRects.flatMap((g) => {
    const showHeader = g.h > HEADER + 24 && g.w > 60
    const inner = showHeader ? { x: g.x, y: g.y + HEADER, w: g.w, h: g.h - HEADER } : g
    return squarify(
      g.tiles.map((t) => ({ ...t, group: g.key })),
      inner,
    )
  })

  const describe = (t) =>
    `${t.name}: ${money(t.eur_value, 'EUR')}, ${percent(t.weight)} of total` +
    (t.pnl_pct == null ? ', cash' : `, P&L ${signedPercent(t.pnl_pct)} in own currency`)

  return (
    <div>
      <div className="toolbar">
        <span className="muted small">Group by</span>
        <div className="segmented" role="group" aria-label="Group holdings map by">
          {GROUPINGS.map((g) => (
            <button key={g.key} type="button" aria-pressed={groupBy === g.key} onClick={() => setGroupBy(g.key)}>
              {g.title}
            </button>
          ))}
        </div>
        <Legend />
      </div>

      <div className="treemap" ref={box} style={{ height }} onMouseLeave={() => setHover(null)}>
        {groupRects.map((g) =>
          g.h > HEADER + 24 && g.w > 60 ? (
            <div key={`h-${g.key}`} className="treemap-group" style={{ left: g.x, top: g.y, width: g.w, height: HEADER }}>
              {label(g.key)} · {percent(g.weight)}
            </div>
          ) : null,
        )}
        {tiles.map((t) => {
          const big = t.w > 90 && t.h > 52
          const medium = t.w > 56 && t.h > 30 // narrower tiles: tooltip and table only
          return (
            <button
              key={`${t.group}-${t.id}`}
              type="button"
              className={`tile pnl-${binOf(t.pnl_pct)}${t.w <= 90 ? ' tile-compact' : ''}`}
              style={{ left: t.x + 1, top: t.y + 1, width: Math.max(t.w - 2, 0), height: Math.max(t.h - 2, 0) }}
              aria-label={describe(t)}
              onMouseEnter={() => setHover(t)}
              onFocus={() => setHover(t)}
              onBlur={() => setHover(null)}
              onClick={() => t.isin && onSelect?.(t.isin)}
            >
              {medium && <span className="tile-name">{t.kind === 'cash' ? 'Cash' : t.name}</span>}
              {medium && t.pnl_pct != null && <span className="tile-pnl">{signedPercent(t.pnl_pct)}</span>}
              {big && <span className="tile-value">{money(t.eur_value, 'EUR', { digits: 0 })}</span>}
            </button>
          )
        })}
        {hover && (
          <div
            className="tooltip treemap-tooltip"
            style={{
              left: Math.min(Math.max(hover.x + hover.w / 2, 110), width - 110),
              top: Math.max(hover.y + 8, 64),
            }}
          >
            <strong>{hover.name}</strong>
            {hover.symbols.length > 0 && <span className="sub">{hover.symbols.join(' + ')} · {hover.accounts.join(', ')}</span>}
            <span className="sub">
              {money(hover.eur_value, 'EUR')} · {percent(hover.weight)} of total
            </span>
            <span className="sub">
              {hover.pnl_pct == null ? 'Cash: no P&L' : `P&L ${signedPercent(hover.pnl_pct)} (own currency)`}
            </span>
          </div>
        )}
      </div>

      <p className="muted small">
        Area = value in EUR{hidden ? ' (amounts hidden; sizes still show proportions)' : ''}; the smallest holdings are drawn
        at a minimum size so every one stays visible (exact shares in the table). Colour = unrealised P&L in each holding’s own
        currency; listings of the same security are merged. Click a tile to see it in Holdings.
      </p>

      <details className="table-view">
        <summary>Show as table</summary>
        <table className="data">
          <thead>
            <tr>
              <th>Group</th>
              <th>Holding</th>
              <th className="num">EUR</th>
              <th className="num">Share</th>
              <th className="num">P&amp;L (own ccy)</th>
            </tr>
          </thead>
          <tbody>
            {groups.flatMap((g) =>
              g.tiles.map((t) => (
                <tr key={`${g.key}-${t.id}`}>
                  <td>{label(g.key)}</td>
                  <td>{t.name}</td>
                  <td className="num">{money(t.eur_value, 'EUR')}</td>
                  <td className="num">{percent(t.weight, 2)}</td>
                  <td className="num">{t.pnl_pct == null ? '—' : signedPercent(t.pnl_pct)}</td>
                </tr>
              )),
            )}
          </tbody>
        </table>
      </details>
    </div>
  )
}

function Legend() {
  return (
    <ul className="treemap-legend" aria-label="Colour legend: unrealised P&L in own currency">
      {PNL_BINS.map((b) => (
        <li key={b.key}>
          <span className={`swatch pnl-${b.key}`} aria-hidden="true" />
          {b.label}
        </li>
      ))}
      <li>
        <span className="swatch pnl-cash" aria-hidden="true" />
        Cash
      </li>
    </ul>
  )
}
