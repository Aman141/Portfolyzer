// A missing value is never shown as 0: render a dash with the reason.
export function Missing({ reason }) {
  return (
    <span className="missing" title={reason}>
      —<span className="visually-hidden"> ({reason})</span>
    </span>
  )
}

export function Value({ children, reason }) {
  return children == null ? <Missing reason={reason} /> : children
}
