import { useEffect, useState } from 'react'
import './App.css'

// Placeholder until the dashboard is rebuilt on the new data model (plan.md M5).
// The previous upload/XIRR screen relied on the removed prototype API.
function App() {
  const [apiStatus, setApiStatus] = useState('checking…')

  useEffect(() => {
    // /api is proxied to FastAPI by Vite (dev) or served by FastAPI itself (build)
    fetch('/api/health')
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((body) => setApiStatus(body.status === 'ok' ? 'connected' : 'unexpected response'))
      .catch(() => setApiStatus('not reachable (is `make api` running?)'))
  }, [])

  return (
    <div className="container">
      <header className="header">
        <h1>Portfolyzer</h1>
        <p>Personal Trading 212 + Zerodha tracker</p>
      </header>
      <section className="card">
        <h2>Dashboard coming in milestone M5</h2>
        <p>
          The data layer is being rebuilt (exact decimals, per-account currencies, broker snapshots).
          Until then there is nothing to show here.
        </p>
        <p>
          API: <strong>{apiStatus}</strong>
        </p>
      </section>
    </div>
  )
}

export default App
