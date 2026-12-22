import { useState } from 'react'
import { day, signClass, signedPercent } from './format'
import { Missing } from './Missing'
import { useFormat } from './privacy'

// Within +/-1% a gain is shown neutral: the map's green/red would overstate noise.
const gainClass = (pct) => (pct == null || Math.abs(Number(pct)) <= 1 ? '' : signClass(pct))
const DIRECTION = { in: 'Deposit', out: 'Withdrawal' }

// Returns: net invested, value now and gain per account, from the stored cash flows. Missing is never shown as zero.
export default function Returns({ data }) {
  const { money } = useFormat()
  const [filter, setFilter] = useState('')
  const r = data.returns

  if (r == null) {
    return (
      <section className="section card">
        <h2>Returns</h2>
        <p>{data.returns_note ?? 'No deposit history yet.'}</p>
      </section>
    )
  }

  const total = r.total_eur
  const partialAccounts = r.accounts.filter((a) => a.partial).map((a) => a.name)
  const flows = filter ? r.flows.filter((f) => f.account === filter) : r.flows
  const flowText = (f) => {
    const own = money(f.amount, f.currency)
    return f.currency === 'EUR' || f.amount_eur == null ? own : `${own} (≈ ${money(f.amount_eur, 'EUR')})`
  }

  return (
    <>
      <section className="section">
        <h2>Returns</h2>
        <div className="card">
          <div className="scroll-x">
            <table className="data returns-table">
              <thead>
                <tr>
                  <th>Account</th>
                  <th className="num">Net invested</th>
                  <th className="num">Value now</th>
                  <th className="num">Gain</th>
                  <th className="num">Gain %</th>
                  <th className="num">Yearly return (XIRR)</th>
                </tr>
              </thead>
              <tbody>
                {r.accounts.map((a) => (
                  <AccountRows key={a.name} a={a} money={money} />
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <th>
                    Total (EUR)
                    {total.partial && (
                      <>
                        {' '}
                        <span
                          className="chip warn"
                          title={
                            partialAccounts.length
                              ? `Includes partial accounts: ${partialAccounts.join(', ')}`
                              : 'Includes a partial account'
                          }
                        >
                          partial
                        </span>
                      </>
                    )}
                  </th>
                  <TotalCells total={total} money={money} />
                  <XirrCell x={total.xirr} total />
                </tr>
              </tfoot>
            </table>
          </div>
          {total.partial && total.notes.length > 0 && (
            <div className="banner" role="status">
              <strong>The total is not complete</strong>
              <ul>
                {total.notes.map((n) => (
                  <li key={n}>{n}</li>
                ))}
              </ul>
            </div>
          )}
          <ul className="history-lines small">
            {r.accounts.map((a) => (
              <li key={a.name}>
                <HistoryLine a={a} />
              </li>
            ))}
          </ul>
          <p className="muted small">{r.caveat}</p>
        </div>
      </section>

      <section className="section">
        <h2>Money in and out</h2>
        <div className="card">
          <div className="toolbar">
            <label className="small">
              Account{' '}
              <select id="returns-account" name="account" value={filter} onChange={(e) => setFilter(e.target.value)}>
                <option value="">All</option>
                {r.accounts.map((a) => (
                  <option key={a.name} value={a.name}>
                    {a.name}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {flows.length === 0 ? (
            <p className="muted small">No cash flows for this account.</p>
          ) : (
            <ul className="flow-list">
              {flows.map((f, i) => (
                <li key={`${f.on}:${f.account}:${i}`}>
                  <span className="flow-date">{day(f.on)}</span>
                  <span>{f.account}</span>
                  <span>{DIRECTION[f.direction] ?? f.direction}</span>
                  <span className="num">{flowText(f)}</span>
                </li>
              ))}
            </ul>
          )}
          <details className="table-view">
            <summary>Show as table</summary>
            <table className="data">
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Account</th>
                  <th>Type</th>
                  <th className="num">Amount</th>
                  <th className="num">EUR</th>
                </tr>
              </thead>
              <tbody>
                {flows.map((f, i) => (
                  <tr key={`${f.on}:${f.account}:${i}`}>
                    <td>{day(f.on)}</td>
                    <td>{f.account}</td>
                    <td>{DIRECTION[f.direction] ?? f.direction}</td>
                    <td className="num">{money(f.amount, f.currency)}</td>
                    <td className="num">
                      {f.amount_eur == null ? <Missing reason="No exchange rate for this day" /> : money(f.amount_eur, 'EUR')}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </div>
      </section>
    </>
  )
}

function Cells({ net, value, gain, pct, currency, money, reason, small }) {
  return (
    <>
      <td className={`num${small ? ' small muted' : ''}`}>
        {net == null ? <Missing reason={reason ?? 'Not available'} /> : money(net, currency)}
      </td>
      <td className={`num${small ? ' small muted' : ''}`}>
        {value == null ? <Missing reason={reason ?? 'Not available'} /> : money(value, currency)}
      </td>
      <td className={`num ${small ? 'small ' : ''}${gainClass(pct)}`}>
        {gain == null ? <Missing reason={reason ?? 'Not available'} /> : money(gain, currency, { signed: true })}
      </td>
      <td className={`num ${small ? 'small ' : ''}${gainClass(pct)}`}>
        {pct == null ? <Missing reason={reason ?? 'Not available'} /> : signedPercent(pct)}
      </td>
    </>
  )
}

function AccountRows({ a, money }) {
  // Partial because the deposit history is incomplete (its notes say why), or because some holding is unvalued.
  const historyIncomplete = a.history != null && !a.history.complete
  const partialReason = historyIncomplete
    ? a.history.notes.join('; ') || 'This account’s deposit history is incomplete'
    : 'Some positions have no price or FX rate (see the notice above)'
  const reason = a.notes.length ? a.notes.join('; ') : a.partial ? partialReason : undefined
  return (
    <>
      <tr>
        <td>
          {a.name}
          {a.partial && (
            <>
              {' '}
              <span className="chip warn" title={partialReason}>
                partial
              </span>
            </>
          )}
        </td>
        <Cells net={a.net_invested} value={a.value_now} gain={a.gain} pct={a.gain_pct} currency={a.currency} money={money} reason={reason} />
        <XirrCell x={a.xirr} />
      </tr>
      {a.currency !== 'EUR' && (
        <tr className="eur-line">
          <td className="small muted">in EUR, at the rate on each deposit day</td>
          <Cells net={a.net_invested_eur} value={a.value_now_eur} gain={a.gain_eur} pct={a.gain_pct_eur} currency="EUR" money={money} reason={reason} small />
          <XirrCell x={a.xirr} eur small />
        </tr>
      )}
      {a.notes.length > 0 && (
        <tr className="note-line">
          <td colSpan={6} className="small muted">
            {a.name}: {a.notes.join('; ')}
          </td>
        </tr>
      )}
    </>
  )
}

// The yearly return (XIRR), as the backend decided it: a figure, "under a year", or missing with the reason.
function XirrCell({ x, eur, small, total }) {
  if (x == null) return <td className="num"><Missing reason="Not available" /></td>
  const size = small ? 'small ' : ''
  if (x.status === 'yearly') {
    const value = eur ? x.pct_eur : x.pct
    return (
      <td className={`num ${size}${gainClass(value)}`}>
        {value == null ? <Missing reason={x.note ?? 'Not available'} /> : `${signedPercent(value)} a year`}
        {value != null && x.caution && !small && (
          <>
            {' '}
            <span className="chip warn" title={x.caution}>
              mostly recent
            </span>
          </>
        )}
      </td>
    )
  }
  if (x.status === 'under_a_year') {
    if (eur) return <td className="num small muted" />
    return (
      <td className="num small muted">
        {total ? x.note : `under a year (since ${day(x.since)}): see Gain %`}
      </td>
    )
  }
  return (
    <td className={`num ${size}`}>
      <Missing reason={x.note ?? 'Not available'} />
    </td>
  )
}

function TotalCells({ total, money }) {
  const reason = total.notes.length ? total.notes.join('; ') : 'Not available'
  return <Cells net={total.net_invested} value={total.value_now} gain={total.gain} pct={total.gain_pct} currency="EUR" money={money} reason={reason} />
}

function HistoryLine({ a }) {
  const h = a.history
  if (h == null) {
    return (
      <>
        <strong>{a.name}</strong>: no cash-flow history {a.notes.length > 0 && <>· {a.notes.join('; ')}</>}
      </>
    )
  }
  const range =
    h.first_on == null ? 'no deposits found' : `deposits since ${day(h.first_on)}, up to ${day(h.last_on)}`
  return (
    <>
      <strong>{a.name}</strong>: {range} · {h.complete ? 'complete' : <span className="warn-text">not complete ⚠</span>}
      {h.archive_date && <> · saved {day(h.archive_date)}</>}
      {h.notes.length > 0 && <> · {h.notes.join('; ')}</>}
    </>
  )
}
