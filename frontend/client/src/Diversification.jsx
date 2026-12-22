import { percent } from './format'

const LINES = [
  ['companies', 'Companies', 'companies'],
  ['sectors', 'Sectors', 'sectors'],
  ['countries', 'Countries', 'countries'],
]

export default function Diversification({ diversification }) {
  if (!diversification) return null
  return (
    <>
      <p className="muted small" style={{ marginTop: 0 }}>
        Looking through your ETFs: how many equal-sized holdings would spread your money the same way (1 ÷ the sum
        of squared weights). Cash, gold and silver are left out, and so are funds that cannot be looked into, except
        for countries: there such a fund counts under its region tag when that is one country (US, India, Taiwan).
        Countries come from the ETF issuers' files and your region tags.
      </p>
      <div className="table-wrap">
        <table className="data">
          <thead>
            <tr>
              <th>Spread across</th>
              <th className="num">Like holding</th>
              <th className="num">Out of</th>
              <th>Biggest</th>
              <th className="num">Based on</th>
            </tr>
          </thead>
          <tbody>
            {LINES.map(([key, label, noun]) => {
              const m = diversification[key]
              if (!m) return null
              return (
                <tr key={key}>
                  <td>{label}</td>
                  <td className="num">
                    {m.effective == null ? '—' : m.effective}
                    {m.effective != null && <span className="sub">equal {noun}</span>}
                  </td>
                  <td className="num">{m.count}</td>
                  <td>
                    {m.top.length === 0
                      ? '—'
                      : m.top.map((t) => `${t.name} ${percent(t.weight)}`).join(' · ')}
                  </td>
                  <td className="num">
                    {percent(m.coverage)}
                    <span className="sub">of your portfolio</span>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </>
  )
}
