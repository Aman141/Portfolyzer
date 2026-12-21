import { useEffect, useRef, useState } from 'react'
import { day } from './format'
import { useFormat } from './privacy'

const STEP_LABELS = { zerodha: 'Zerodha file', trading212: 'Trading 212', fx: 'ECB exchange rates', cashflows: 'Deposits and withdrawals', ledger: 'Zerodha ledger', saved: 'Snapshot', refresh: 'Refresh' }

// Refresh from the browser: runs the same refresh as `make refresh` (all-or-nothing).
export default function RefreshPanel({ onRefreshed, onClose }) {
  const [info, setInfo] = useState(null)
  const [file, setFile] = useState(null)
  const [ledger, setLedger] = useState(null)
  const [skipZerodha, setSkipZerodha] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [run, setRun] = useState({ status: 'idle' }) // idle | running | done | failed
  const [infoVersion, setInfoVersion] = useState(0) // re-read inbox/last-snapshot info after a refresh
  const input = useRef(null)
  const ledgerInput = useRef(null)
  const { money } = useFormat()

  useEffect(() => {
    let cancelled = false
    fetch('/api/refresh/info')
      .then((r) => (r.ok ? r.json() : null))
      .then((body) => !cancelled && setInfo(body))
      .catch(() => !cancelled && setInfo(null))
    return () => {
      cancelled = true
    }
  }, [infoVersion])

  const pick = (candidate) => {
    if (!candidate) return
    setRun({ status: 'idle' })
    setFile(candidate)
    setSkipZerodha(false)
  }

  const submit = async () => {
    setRun({ status: 'running' })
    const form = new FormData()
    if (file && !skipZerodha) form.append('zerodha', file)
    if (ledger && !skipZerodha) form.append('ledger', ledger)
    form.append('skip_zerodha', skipZerodha ? 'true' : 'false')
    try {
      const response = await fetch('/api/refresh', { method: 'POST', body: form, headers: { 'X-Portfolyzer': '1' } })
      const body = await response.json().catch(() => null)
      if (!response.ok) {
        const detail = body?.detail
        setRun({
          status: 'failed',
          step: detail?.step,
          message: typeof detail === 'string' ? detail : detail?.message ?? `Refresh failed (HTTP ${response.status})`,
          problems: detail?.problems ?? [],
        })
        return
      }
      setRun({ status: 'done', result: body })
      setFile(null)
      setLedger(null)
      setInfoVersion((v) => v + 1)
      onRefreshed()
    } catch {
      setRun({ status: 'failed', message: 'Could not reach the API. Is it running (make dev / make serve)?', problems: [] })
    }
  }

  const pickLedger = (candidate) => {
    if (!candidate) return
    setRun({ status: 'idle' })
    setLedger(candidate)
  }

  const ledgerFiles = info?.ledger_files ?? []
  const ledgerParts = [
    ...ledgerFiles.map((f) => `${f.name} (saved ${day(f.modified)})`),
    ...(info?.ledger_archived_from ? [`earlier ledgers from the snapshot of ${day(info.ledger_archived_from)}`] : []),
  ]
  const ledgerSource = skipZerodha
    ? 'Zerodha skipped: its ledger is carried forward too.'
    : ledger
      ? `Will use the ledger you dropped: ${ledger.name} (${(ledger.size / 1024).toFixed(0)} KB), together with ${ledgerParts.length ? ledgerParts.join(', ') : 'no other ledger files'}.`
      : ledgerParts.length
        ? `Ledger files used for deposits and withdrawals: ${ledgerParts.join(', ')}.`
        : 'No Zerodha ledger yet: drop the Console ledger CSV below to see its deposits and withdrawals in Returns.'

  const running = run.status === 'running'
  const zerodhaSource = skipZerodha
    ? 'Zerodha skipped: its holdings from the latest snapshot are carried forward, and this becomes a minor version.'
    : file
      ? `Will use the file you dropped: ${file.name} (${(file.size / 1024).toFixed(0)} KB).`
      : info?.inbox_file
        ? `No file dropped: will use ${info.inbox_file} from data/inbox (saved ${day(info.inbox_file_modified)}).`
        : 'No Zerodha file yet: drop the Console holdings export here, or skip Zerodha.'

  return (
    <section id="refresh-panel" className="card refresh-panel" aria-labelledby="refresh-title">
      <div className="refresh-head">
        <h2 id="refresh-title">Refresh portfolio</h2>
        {onClose && (
          <button type="button" className="link-button" onClick={onClose} aria-label="Close refresh panel">
            Close
          </button>
        )}
      </div>

      <label
        className={`dropzone${dragging ? ' dragging' : ''}${skipZerodha ? ' disabled' : ''}`}
        onDragOver={(e) => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault()
          setDragging(false)
          pick(e.dataTransfer.files?.[0])
        }}
      >
        <input
          ref={input}
          type="file"
          name="zerodha"
          accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
          className="visually-hidden"
          disabled={skipZerodha || running}
          onChange={(e) => pick(e.target.files?.[0])}
        />
        <strong>Drop the Zerodha Console holdings export (.xlsx)</strong>
        <span className="muted small">or click to choose it · Console → Portfolio → Holdings → Download</span>
      </label>

      <p className="small" aria-live="polite">
        {zerodhaSource}{' '}
        {file && !skipZerodha && (
          <button
            type="button"
            className="link-button"
            onClick={() => {
              setFile(null)
              if (input.current) input.current.value = ''
            }}
          >
            Remove
          </button>
        )}
      </p>

      <p className="small" aria-live="polite">{ledgerSource}</p>
      <label
        className={`dropzone small-dropzone${skipZerodha ? ' disabled' : ''}`}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault()
          if (!skipZerodha) pickLedger(e.dataTransfer.files?.[0])
        }}
      >
        <input
          ref={ledgerInput}
          type="file"
          name="ledger"
          accept=".csv,text/csv"
          className="visually-hidden"
          disabled={skipZerodha || running}
          onChange={(e) => pickLedger(e.target.files?.[0])}
        />
        <strong>Optional: drop the Zerodha ledger (.csv, up to 1 MB)</strong>
        <span className="muted small">Console → Funds → Statements → Ledger</span>
      </label>
      {ledger && !skipZerodha && (
        <p className="small">
          <button
            type="button"
            className="link-button"
            onClick={() => {
              setLedger(null)
              if (ledgerInput.current) ledgerInput.current.value = ''
            }}
          >
            Remove the ledger
          </button>
        </p>
      )}

      <label className="small checkbox">
        <input
          type="checkbox"
          name="skip_zerodha"
          checked={skipZerodha}
          disabled={running}
          onChange={(e) => setSkipZerodha(e.target.checked)}
        />{' '}
        Skip Zerodha (keep its last holdings)
      </label>

      {info && !info.t212_configured && (
        <p className="banner error small">
          Trading 212 API key not set: add T212_API_KEY and T212_API_SECRET to <code>.env</code>.
        </p>
      )}
      <p className="muted small">
        Fetches Trading 212 positions and ECB rates, then saves the snapshot for {day(info?.today) ?? 'today'}
        {info?.last_snapshot === info?.today ? ' (replacing today’s existing snapshot)' : ''}. Nothing is saved if
        any step fails.
      </p>

      <button type="button" className="primary" onClick={submit} disabled={running || (info && !info.t212_configured)}>
        {running ? 'Refreshing…' : 'Refresh now'}
      </button>

      <div aria-live="polite">
        {running && <p className="muted small">Reading the Zerodha file, fetching Trading 212 and ECB rates…</p>}
        {run.status === 'done' && (
          <div className="refresh-result">
            <ul className="steps">
              {run.result.steps.map((s) => (
                <li key={s.step} className={s.status}>
                  <span aria-hidden="true">{s.status === 'ok' ? '✓' : '–'}</span> <strong>{STEP_LABELS[s.step] ?? s.step}</strong>:{' '}
                  {s.detail}
                </li>
              ))}
            </ul>
            <p className="small">
              Version {run.result.version}. New total: <strong>{money(run.result.total_eur, 'EUR')}</strong>. The
              dashboard below is updated.
            </p>
          </div>
        )}
      </div>
      {run.status === 'failed' && (
        <div className="banner error small" role="alert">
          <strong>
            {STEP_LABELS[run.step] ? `${STEP_LABELS[run.step]}: ` : ''}
            {run.message}
          </strong>
          {run.problems.length > 0 && (
            <ul>
              {run.problems.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  )
}
