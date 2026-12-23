import { day } from './format'
import { useFormat } from './privacy'

const STATUS = {
  covered: 'covered',
  short: 'short',
  no_target: 'no target set',
  nothing_marked: 'nothing marked',
}

// The assets marked `emergency: true` in data/assets.yaml against the plan's contributions.emergency_fund_eur.
export default function EmergencyFund({ e }) {
  const { money } = useFormat()
  if (!e) return null
  return (
    <section className="section">
      <h2>Emergency fund</h2>
      <div className="card">
        {e.status === 'nothing_marked' ? (
          <p className="small" style={{ margin: 0 }}>
            Your plan sets a target of {money(e.target_eur, 'EUR')}, but no asset counts toward it yet: mark the assets
            that do with <code>emergency: true</code> in data/assets.yaml, then run <code>make refresh</code>. A marked asset
            with a problem listed further down this tab is left out until it is fixed.
          </p>
        ) : (
          <>
            <p style={{ marginTop: 0 }}>
              <strong>{money(e.held_eur, 'EUR')}</strong>
              {e.target_eur != null && <> of {money(e.target_eur, 'EUR')} target</>} ·{' '}
              <strong className={e.status === 'short' ? 'negative' : e.status === 'covered' ? 'positive' : ''}>
                {e.status === 'short' ? `short by ${money(e.gap_eur, 'EUR')}` : STATUS[e.status] ?? e.status}
              </strong>
            </p>
            {e.assets.length > 0 && (
              <p className="muted small">
                Counted:{' '}
                {e.assets.map((a, i) => (
                  <span key={`${a.name}:${i}`}>
                    {i > 0 && ', '}
                    {a.name}
                    {a.currency !== 'EUR' && <> ({money(a.value_local, a.currency)})</>} as of {day(a.as_of)}
                    {a.stale && <strong> (over 90 days old: update data/assets.yaml)</strong>}
                  </span>
                ))}
                .
              </p>
            )}
            {e.status === 'no_target' && (
              <p className="muted small">
                Set <code>contributions.emergency_fund_eur</code> in data/strategy/plan.yaml to compare with a target. If it
                is set, a problem listed at the top of the page says why it was not used.
              </p>
            )}
            {e.partial && (
              <p className="small">Some marked assets have no exchange rate for this snapshot and are not counted.</p>
            )}
          </>
        )}
      </div>
    </section>
  )
}
