import { label, percent } from './format'
import { useFormat } from './privacy'

// Labels that are not real categories get a neutral bar.
const MUTED = new Set(['unclassified', 'No sector', 'Funds (not split)', 'Other inside ETFs'])

export default function Bars({ buckets }) {
  const { money } = useFormat()
  const max = Math.max(...buckets.map((b) => Number(b.weight ?? 0)), 0.0001)
  return (
    <>
      <div className="bars">
        {buckets.map((b) => {
          const name = label(b.key)
          const share = percent(b.weight)
          return (
            <div key={b.key} style={{ display: 'contents' }} title={`${name}: ${money(b.eur_value, 'EUR')} (${share})`}>
              <span>{name}</span>
              <div className="bar-track" aria-hidden="true">
                <div
                  className={`bar ${MUTED.has(b.key) ? 'muted-bar' : ''}`}
                  style={{ width: `${(Number(b.weight ?? 0) / max) * 100}%` }}
                />
              </div>
              <span className="bar-value">
                {share} <span className="muted small">{money(b.eur_value, 'EUR', { digits: 0 })}</span>
              </span>
            </div>
          )
        })}
      </div>
      <details className="table-view">
        <summary>Show as table</summary>
        <table className="data">
          <thead>
            <tr>
              <th>Bucket</th>
              <th className="num">EUR</th>
              <th className="num">Share</th>
            </tr>
          </thead>
          <tbody>
            {buckets.map((b) => (
              <tr key={b.key}>
                <td>{label(b.key)}</td>
                <td className="num">{money(b.eur_value, 'EUR')}</td>
                <td className="num">{percent(b.weight, 2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </>
  )
}
