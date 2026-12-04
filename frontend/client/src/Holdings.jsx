import { useEffect, useMemo, useState } from 'react'
import { day, label, percent, price, signClass, signedPercent } from './format'
import { useFormat } from './privacy'
import { Value } from './Missing'

const COLUMNS = [
  { key: 'name', title: 'Instrument', sort: (h) => h.name.toLowerCase() },
  { key: 'account', title: 'Account', sort: (h) => h.account },
  { key: 'quantity', title: 'Quantity', num: true, sort: (h) => Number(h.quantity) },
  { key: 'price', title: 'Price', num: true, sort: (h) => num(h.price) },
  { key: 'local_value', title: 'Value (local)', num: true, sort: (h) => num(h.local_value) },
  { key: 'local_pnl', title: 'P&L (local)', num: true, sort: (h) => num(h.local_pnl_pct) },
  { key: 'fx_rate', title: 'FX (1 EUR =)', num: true, sort: (h) => num(h.fx_rate) },
  { key: 'eur_value', title: 'Value (EUR)', num: true, sort: (h) => num(h.eur_value) },
  { key: 'weight', title: 'Weight', num: true, sort: (h) => num(h.weight) },
]

const num = (v) => (v == null ? null : Number(v))

// Holding age: Trading 212 gives the opened date; Zerodha only its long-term classification.
function heldText(h, quantity) {
  if (h.opened_at) {
    const days = h.held_days
    const span = days == null ? '' : days < 1 ? ' · today' : days < 60 ? ` · ${days} d` : ` · ${(days / 30.44).toFixed(0)} mo`
    return `since ${day(h.opened_at)}${span}`
  }
  if (h.long_term_quantity != null) {
    const lt = Number(h.long_term_quantity)
    const qty = Number(h.quantity)
    if (lt === 0) return 'none long-term yet'
    if (lt >= qty) return 'all long-term'
    return `long-term: ${quantity(h.long_term_quantity)} of ${quantity(h.quantity)}` // masked in hide mode
  }
  return null
}

export default function Holdings({ data, focusIsin }) {
  const { money, quantity, avgCost } = useFormat()
  const [account, setAccount] = useState('all')
  const [sort, setSort] = useState({ key: 'eur_value', dir: 'desc' })

  const rows = useMemo(() => {
    const column = COLUMNS.find((c) => c.key === sort.key)
    const filtered = data.holdings.filter((h) => account === 'all' || h.account === account)
    return [...filtered].sort((a, b) => {
      const [va, vb] = [column.sort(a), column.sort(b)]
      if (va == null || vb == null) return va == null ? (vb == null ? 0 : 1) : -1 // missing values last
      const order = va < vb ? -1 : va > vb ? 1 : 0
      return sort.dir === 'asc' ? order : -order
    })
  }, [data.holdings, account, sort])

  // Arriving from the holdings map: bring the clicked security's row(s) into view.
  useEffect(() => {
    if (!focusIsin) return
    document.querySelector(`tr[data-isin="${CSS.escape(focusIsin)}"]`)?.scrollIntoView({ block: 'center' })
  }, [focusIsin])

  const selected = data.accounts.find((a) => a.name === account)
  const footerTotal = account === 'all' ? data.holdings_eur : selected?.eur_holdings
  const toggle = (key) =>
    setSort((s) => ({ key, dir: s.key === key && s.dir === 'desc' ? 'asc' : 'desc' }))

  return (
    <section className="section">
      <div className="toolbar">
        <label>
          Account{' '}
          <select id="account-filter" name="account" value={account} onChange={(e) => setAccount(e.target.value)}>
            <option value="all">All accounts</option>
            {data.accounts.map((a) => (
              <option key={a.name} value={a.name}>
                {a.name}
              </option>
            ))}
          </select>
        </label>
        <span className="muted small">
          {rows.length} position(s). P&L is in each listing's own currency, so currency moves are not mixed in.
        </span>
      </div>
      <div className="table-wrap">
        <table className="data">
          <caption className="visually-hidden">Holdings, sortable by column</caption>
          <thead>
            <tr>
              {COLUMNS.map((c) => (
                <th
                  key={c.key}
                  className={c.num ? 'num' : undefined}
                  aria-sort={sort.key === c.key ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'}
                >
                  <button type="button" onClick={() => toggle(c.key)}>
                    {c.title}
                    {sort.key === c.key ? (sort.dir === 'asc' ? ' ▲' : ' ▼') : ''}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((h) => (
              <tr
                key={`${h.account}-${h.listing_symbol}`}
                data-isin={h.isin}
                className={focusIsin && h.isin === focusIsin ? 'focused' : undefined}
              >
                <td className="wrap">
                  {h.name}
                  <span className="sub">
                    {h.listing_symbol} · {h.isin}
                  </span>
                  <span className="sub">
                    {h.tags ? (
                      <>
                        <span className="chip">{label(h.tags.asset_class)}</span>
                        <span className="chip">{label(h.tags.region)}</span>
                        <span className="chip" title="Currency the value moves with">
                          {h.tags.exposure_currency} exposure
                        </span>
                      </>
                    ) : (
                      <span className="chip warn" title="Add this ISIN to config/instruments.yaml">
                        ⚠ Unclassified
                      </span>
                    )}
                  </span>
                </td>
                <td>
                  {h.account}
                  <span className="sub">{heldText(h, quantity)}</span>
                </td>
                <td className="num">{quantity(h.quantity)}</td>
                <td className="num" title={`${h.price_source ?? 'unknown source'}, ${day(h.price_as_of) ?? 'no date'}`}>
                  <Value reason="no price in the broker data">{price(h.price, h.currency)}</Value>
                  <span className="sub">avg {avgCost(h.avg_cost, h.currency)}</span>
                </td>
                <td className="num">
                  <Value reason="no price">{money(h.local_value, h.currency)}</Value>
                </td>
                <td className={`num ${signClass(h.local_pnl)}`}>
                  <Value reason="no price">{money(h.local_pnl, h.currency, { signed: true })}</Value>
                  <span className="sub">{signedPercent(h.local_pnl_pct)}</span>
                </td>
                <td className="num">
                  {h.currency === 'EUR' ? (
                    <span className="muted" title="Priced in EUR, no conversion">
                      EUR
                    </span>
                  ) : (
                    <Value reason={`no ECB rate for ${h.currency}`}>{price(h.fx_rate, h.currency)}</Value>
                  )}
                </td>
                <td className="num">
                  <Value reason={h.status === 'no_fx' ? `no ECB rate for ${h.currency}` : 'no price'}>
                    {money(h.eur_value, 'EUR')}
                  </Value>
                </td>
                <td className="num">
                  <Value reason="unvalued">{percent(h.weight)}</Value>
                </td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <td colSpan={7}>{account === 'all' ? 'All holdings' : `${account} holdings`} (excluding cash)</td>
              <td className="num">{money(footerTotal, 'EUR')}</td>
              <td />
            </tr>
          </tfoot>
        </table>
      </div>
    </section>
  )
}
