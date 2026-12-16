import CompanyTable from './CompanyTable'
import { percent } from './format'
import { SourceLine } from './LookThrough'
import Overlap from './Overlap'

// Every company the portfolio holds, directly and through split ETFs. Descriptive only.
export default function Companies({ data }) {
  const companies = data.companies
  if (!companies) return null
  return (
    <section className="card section" aria-labelledby="companies-title">
      <h3 id="companies-title" style={{ margin: '0 0 8px' }}>
        Companies
      </h3>
      <SourceLine etfs={companies.sources} />
      <p className="small">
        {percent(companies.multi_way.weight)} of your portfolio is in companies you hold in more than one way
      </p>
      <CompanyTable companies={companies} />
      <Overlap overlap={companies.overlap} />
    </section>
  )
}
