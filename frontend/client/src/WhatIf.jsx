import { useState } from 'react'
import { percent, signedPercent } from './format'
import { useFormat } from './privacy'

// "What if a currency moves?" A sensitivity, not a forecast and not advice.
// The backend gives the EUR change per 1% move for each exposure currency;
// the page only multiplies it by the slider position.
export default function WhatIf({ whatif }) {
  const [moves, setMoves] = useState({})
  const { money } = useFormat()
  if (!whatif || whatif.currencies.length === 0) {
    return <p className="muted small">Everything is EUR exposure; no currency sensitivity to show.</p>
  }
  const effect = (c) => Number(c.eur_per_pct) * (moves[c.currency] ?? 0)
  const total = whatif.currencies.reduce((sum, c) => sum + effect(c), 0)
  const totalPct = Number(whatif.total_eur) ? (total / Number(whatif.total_eur)) * 100 : 0

  return (
    <>
      <p className="muted small" style={{ marginTop: 0 }}>
        Move a currency against the euro to see roughly how your total would change, assuming everything else stays
        the same. Based on your exposure tags (the currency each holding’s value moves with). Not a forecast.
      </p>
      <div className="whatif">
        {whatif.currencies.map((c) => {
          const move = moves[c.currency] ?? 0
          const id = `whatif-${c.currency}`
          return (
            <div className="whatif-row" key={c.currency}>
              <label htmlFor={id}>
                <strong>{c.currency}</strong>
                <span className="sub">
                  {money(c.eur_value, 'EUR', { digits: 0 })} · {percent(c.weight)} of total
                </span>
              </label>
              <input
                id={id}
                name={id}
                type="range"
                min={-10}
                max={10}
                step={1}
                value={move}
                aria-valuetext={`${c.currency} ${move > 0 ? '+' : ''}${move}% against the euro`}
                onChange={(e) => setMoves((m) => ({ ...m, [c.currency]: Number(e.target.value) }))}
              />
              <span className="whatif-move">{move > 0 ? '+' : move < 0 ? '−' : '±'}{Math.abs(move)}%</span>
              <span className={`whatif-effect ${move ? (effect(c) < 0 ? 'negative' : 'positive') : 'muted'}`}>
                {move ? `≈ ${money(effect(c), 'EUR', { signed: true, digits: 0 })}` : '—'}
              </span>
            </div>
          )
        })}
      </div>
      <p aria-live="polite">
        {total === 0 ? (
          <span className="muted">Move a slider to see the effect.</span>
        ) : (
          <>
            Total change: <strong>≈ {money(total, 'EUR', { signed: true, digits: 0 })}</strong> ({signedPercent(totalPct)} of
            your total).{' '}
            <button type="button" className="link-button" onClick={() => setMoves({})}>
              Reset
            </button>
          </>
        )}
      </p>
      {Number(whatif.unclassified_eur) > 0 && (
        <p className="muted small">
          {money(whatif.unclassified_eur, 'EUR', { digits: 0 })} of unclassified holdings is left out (no exposure tag).
        </p>
      )}
    </>
  )
}
