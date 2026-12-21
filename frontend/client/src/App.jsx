import { useEffect, useState } from 'react'
import './App.css'
import Companies from './Companies'
import Exposure from './Exposure'
import { day } from './format'
import Holdings from './Holdings'
import NetWorth from './NetWorth'
import Overview from './Overview'
import { PrivacyContext } from './privacy'
import RefreshPanel from './RefreshPanel'
import Returns from './Returns'

const TABS = [
  { key: 'overview', title: 'Overview' },
  { key: 'holdings', title: 'Holdings' },
  { key: 'exposure', title: 'Exposure' },
  { key: 'companies', title: 'Companies' },
  { key: 'networth', title: 'Net worth' },
  { key: 'returns', title: 'Returns' },
]

const HIDE_KEY = 'portfolyzer.hideAmounts'

// ?private=1 always starts hidden (e.g. before screen sharing); otherwise the last choice.
function initialHidden() {
  if (new URLSearchParams(window.location.search).get('private') === '1') return true
  try {
    return window.localStorage.getItem(HIDE_KEY) === '1'
  } catch {
    return false
  }
}

async function getJSON(url) {
  const response = await fetch(url)
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    const error = new Error(body?.detail ?? `Request failed (HTTP ${response.status})`)
    error.status = response.status
    throw error
  }
  return body
}

export default function App() {
  const [tab, setTab] = useState('overview')
  const [asOf, setAsOf] = useState(null) // null = latest
  const [reloads, setReloads] = useState(0)
  const [state, setState] = useState({ status: 'loading' })
  const [hidden, setHidden] = useState(initialHidden)
  const [focusIsin, setFocusIsin] = useState(null) // set by clicking a holdings-map tile
  const [refreshOpen, setRefreshOpen] = useState(false)
  // After a browser refresh: show the newest snapshot. The effect replaces the data when it arrives.
  const onRefreshed = () => {
    setAsOf(null)
    setReloads((n) => n + 1)
  }

  useEffect(() => {
    try {
      window.localStorage.setItem(HIDE_KEY, hidden ? '1' : '0')
    } catch {
      /* storage unavailable: the toggle still works for this page view */
    }
  }, [hidden])

  // Keyboard: "h" toggles hide-amounts, except while typing in a field.
  useEffect(() => {
    const onKey = (event) => {
      if (event.key !== 'h' || event.metaKey || event.ctrlKey || event.altKey) return
      if (event.target.closest?.('input, select, textarea, [contenteditable="true"]')) return
      setHidden((h) => !h)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => {
    let cancelled = false
    const query = asOf ? `?as_of=${asOf}` : ''
    Promise.all([getJSON(`/api/portfolio${query}`), getJSON('/api/snapshots')])
      .then(([data, snapshots]) => !cancelled && setState({ status: 'ready', data, snapshots }))
      .catch(
        (error) => !cancelled && setState({ status: error.status === 404 ? 'empty' : 'error', message: error.message }),
      )
    return () => {
      cancelled = true
    }
  }, [asOf, reloads])

  // Loading state is set by the action that triggers a reload, not inside the effect.
  const pickSnapshot = (value) => {
    setState({ status: 'loading' })
    setAsOf(value)
  }
  const retry = () => {
    setState({ status: 'loading' })
    setReloads((n) => n + 1)
  }

  return (
    <PrivacyContext.Provider value={hidden}>
    <div className="app">
      <header className="app-header">
        <h1>Portfolyzer</h1>
        <button
          type="button"
          className="privacy-toggle refresh-toggle"
          aria-expanded={refreshOpen}
          aria-controls="refresh-panel"
          onClick={() => setRefreshOpen((o) => !o)}
        >
          ↻ Refresh
        </button>
        <button
          type="button"
          className="privacy-toggle"
          aria-pressed={hidden}
          onClick={() => setHidden((h) => !h)}
          title="Hide or show amounts (shortcut: h)"
        >
          {hidden ? '🙈 Amounts hidden' : '👁 Hide amounts'}
        </button>
        {state.status === 'ready' && (
          <div className="freshness">
            {state.snapshots.length > 1 ? (
              <label className="snapshot-picker">
                Snapshot
                <select id="snapshot-picker" name="snapshot" value={state.data.as_of} onChange={(e) => pickSnapshot(e.target.value)}>
                  {[...state.snapshots].reverse().map((s) => (
                    <option key={s.as_of} value={s.as_of}>
                      v{s.version} · {day(s.as_of)}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              <>Snapshot v{state.data.version} of {day(state.data.as_of)}</>
            )}{' '}
            · FX {day(state.data.fx_date)} · refreshed with <code>make refresh</code>
          </div>
        )}
      </header>

      {(refreshOpen || state.status === 'empty') && (
        <RefreshPanel onRefreshed={onRefreshed} onClose={state.status === 'empty' ? null : () => setRefreshOpen(false)} />
      )}

      {state.status === 'loading' && <p className="muted">Loading portfolio…</p>}

      {state.status === 'empty' && (
        <div className="banner">
          <strong>No data yet</strong>
          Use the refresh panel above (or run <code>make refresh</code>) to create your first snapshot.
        </div>
      )}

      {state.status === 'error' && (
        <div className="banner error" role="alert">
          <strong>Could not load the portfolio</strong>
          {state.message}. Is the API running (<code>make dev</code>)?{' '}
          <button type="button" onClick={retry}>
            Retry
          </button>
        </div>
      )}

      {state.status === 'ready' && (
        <>
          <Notices data={state.data} />
          <nav className="tabs" role="tablist" aria-label="Views">
            {TABS.map((t) => (
              <button
                key={t.key}
                type="button"
                role="tab"
                id={`tab-${t.key}`}
                aria-selected={tab === t.key}
                aria-controls={`panel-${t.key}`}
                onClick={() => {
                  setTab(t.key)
                  setFocusIsin(null)
                }}
              >
                {t.title}
              </button>
            ))}
          </nav>
          <main role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
            {tab === 'overview' && (
              <Overview
                data={state.data}
                snapshots={state.snapshots}
                onSelectHolding={(isin) => {
                  setFocusIsin(isin)
                  setTab('holdings')
                }}
              />
            )}
            {tab === 'holdings' && <Holdings data={state.data} focusIsin={focusIsin} />}
            {tab === 'exposure' && <Exposure data={state.data} />}
            {tab === 'companies' && <Companies data={state.data} />}
            {tab === 'networth' && <NetWorth data={state.data} snapshots={state.snapshots} />}
            {tab === 'returns' && <Returns data={state.data} />}
          </main>
        </>
      )}
    </div>
    </PrivacyContext.Provider>
  )
}

// Data-quality notes are shown on every tab, never hidden.
function Notices({ data }) {
  const problems = data.config_problems
  const notes = data.notes
  if (!problems.length && !notes.length && !data.unvalued.length) return null
  return (
    <>
      {(problems.length > 0 || data.unvalued.length > 0) && (
        <div className="banner" role="status">
          <strong>⚠ Needs attention</strong>
          <ul>
            {data.unvalued.length > 0 && (
              <li>
                {data.unvalued.length} position(s) have no price or FX rate and are excluded from totals:{' '}
                {data.unvalued.join(', ')}
              </li>
            )}
            {problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </div>
      )}
      {notes.length > 0 && (
        <details className="banner" style={{ background: 'var(--surface-1)', borderColor: 'var(--border)' }}>
          <summary>
            {notes.length} note(s) about this snapshot
          </summary>
          <ul>
            {notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </details>
      )}
    </>
  )
}
