import { day, MASK } from './format'
import { useFormat } from './privacy'

// The plan's own words can contain amounts ("1000 + bonus"), so they are masked with the amounts; only the
// statuses the strategy skill writes are shown as they are.
const STATUSES = new Set(['planned', 'done', 'skipped'])

const MONTH = new Intl.DateTimeFormat(undefined, { month: 'short', year: 'numeric', timeZone: 'UTC' })

function monthLabel(month) {
  const [y, m] = month.split('-').map(Number)
  return MONTH.format(new Date(Date.UTC(y, m - 1, 1)))
}

function signed(value, money) {
  if (value == null) return ''
  return Number(value) > 0 ? `+${money(value, 'EUR')}` : money(value, 'EUR')
}

// Trading 212 deposits per month against the plan in data/strategy/plan.yaml; Zerodha deposits without a target.
export default function Contributions({ c, money }) {
  const { hidden } = useFormat()
  const words = (text) => (text == null ? null : hidden ? MASK : text)
  const status = (s) => (s == null ? '' : STATUSES.has(s) ? s : words(s))
  const net = (r) => (r.in_eur == null ? null : (Number(r.in_eur) - Number(r.out_eur)).toFixed(2))
  const hasZerodha = c.rows.some((r) => r.zerodha_in_inr != null)
  const diff = Number(c.diff_eur)
  return (
    <section className="section">
      <h2>Contributions</h2>
      <div className="card">
        <p className="muted small" style={{ marginTop: 0 }}>
          {c.plan_found && c.plan_months === 0 ? (
            <>Your plan (data/strategy/plan.yaml) has no usable months, see the problems at the top: deposits only. </>
          ) : c.plan_found ? (
            <>Money into Trading 212 each month against your plan (data/strategy/plan.yaml). </>
          ) : (
            <>No plan file (data/strategy/plan.yaml): deposits only. </>
          )}
          Deposits are known up to {day(c.known_until)} and dated when the broker booked them, so a transfer sent at
          the end of a month can land in the next one.
        </p>
        {c.rows.length === 0 ? (
          <p className="muted small">No deposits in the last 12 months and no planned months.</p>
        ) : (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th>Month</th>
                  <th className="num">Planned</th>
                  <th className="num">Deposited (net)</th>
                  <th className="num">Difference</th>
                  <th>Status</th>
                  {hasZerodha && <th className="num">Zerodha deposits</th>}
                </tr>
              </thead>
              <tbody>
                {c.rows.map((r) => (
                  <tr key={r.month}>
                    <td>{monthLabel(r.month)}</td>
                    <td className="num">
                      {r.planned_eur != null ? money(r.planned_eur, 'EUR') : words(r.planned_text) ?? '—'}
                    </td>
                    <td className="num">
                      {net(r) == null ? '—' : money(net(r), 'EUR')}
                      {r.so_far && <span className="sub">so far</span>}
                    </td>
                    <td className="num">{signed(r.diff_eur, money) || '—'}</td>
                    <td>{status(r.status)}</td>
                    {hasZerodha && (
                      <td className="num">{r.zerodha_in_inr == null ? '' : money(r.zerodha_in_inr, 'INR')}</td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {c.plan_found && Number(c.planned_eur) > 0 && (
          <p className="small">
            Planned so far {money(c.planned_eur, 'EUR')} · deposited {money(c.net_eur, 'EUR')} ·{' '}
            <strong>
              {diff === 0 ? 'on plan' : diff > 0 ? `ahead by ${money(c.diff_eur, 'EUR')}` : `behind by ${money(String(-diff), 'EUR')}`}
            </strong>
            . Months with text instead of an amount are not counted.
          </p>
        )}
        {c.notes.length > 0 && (
          <ul className="small muted" style={{ marginBottom: 0 }}>
            {c.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        )}
      </div>
    </section>
  )
}
