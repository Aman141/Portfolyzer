// Display formatting only. All amounts arrive as exact decimal strings and every
// sum is computed by the backend; Number() is used here purely to render digits.

const LOCALES = { INR: 'en-IN' } // lakh/crore grouping for rupees
const DEFAULT_LOCALE = 'en-GB'

export function money(value, currency, { signed = false, digits = 2 } = {}) {
  if (value == null) return null
  return new Intl.NumberFormat(LOCALES[currency] ?? DEFAULT_LOCALE, {
    style: 'currency',
    currency,
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
    signDisplay: signed ? 'exceptZero' : 'auto',
  }).format(Number(value))
}

export function price(value, currency) {
  if (value == null) return null
  return new Intl.NumberFormat(LOCALES[currency] ?? DEFAULT_LOCALE, {
    style: 'currency',
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 4,
  }).format(Number(value))
}

export function percent(fraction, digits = 1) {
  if (fraction == null) return null
  return new Intl.NumberFormat(DEFAULT_LOCALE, {
    style: 'percent',
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(Number(fraction))
}

export function signedPercent(pct) {
  if (pct == null) return null
  const n = Number(pct)
  return `${n > 0 ? '+' : n < 0 ? '−' : ''}${Math.abs(n).toFixed(2)}%`
}

// Quantities can have 8 decimals (fractional shares): keep the exact digits, trim zeros.
export function quantity(value) {
  if (value == null) return null
  return value.includes('.') ? value.replace(/0+$/, '').replace(/\.$/, '') : value
}

export function day(iso) {
  if (!iso) return null
  return new Intl.DateTimeFormat(DEFAULT_LOCALE, { day: 'numeric', month: 'short', year: 'numeric' }).format(
    new Date(`${iso.slice(0, 10)}T00:00:00`),
  )
}

export function signClass(value) {
  if (value == null) return ''
  const n = Number(value)
  return n > 0 ? 'positive' : n < 0 ? 'negative' : ''
}

export const LABELS = {
  equity: 'Equity',
  gold: 'Gold',
  silver: 'Silver',
  bond: 'Bonds',
  cash: 'Cash',
  unclassified: 'Unclassified',
  india: 'India',
  us: 'United States',
  europe: 'Europe',
  taiwan: 'Taiwan',
  global: 'Global (commodities)',
}

export const label = (key) => LABELS[key] ?? key
