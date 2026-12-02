import { useState, useEffect } from 'react'
import axios from 'axios'
import './App.css'

function App() {
  const [portfolio, setPortfolio] = useState(null)
  const [loading, setLoading] = useState(true)
  const [uploadStatus, setUploadStatus] = useState('')

  const fetchPortfolio = async () => {
    try {
      setLoading(true)
      // /api is proxied to FastAPI by Vite (dev) or served by FastAPI itself (build)
      const response = await axios.get('/api/portfolio')
      setPortfolio(response.data)
    } catch (error) {
      console.error('Error fetching portfolio:', error)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    fetchPortfolio()
  }, [])

  const handleFileUpload = async (event) => {
    const file = event.target.files[0]
    if (!file) return

    const formData = new FormData()
    formData.append('file', file)

    try {
      setUploadStatus('Uploading...')
      await axios.post('/api/upload', formData, {
        headers: {
          'Content-Type': 'multipart/form-data',
        },
      })
      setUploadStatus('Upload successful!')
      fetchPortfolio() // Refresh data
    } catch (error) {
      console.error('Error uploading file:', error)
      setUploadStatus('Upload failed. Check console.')
    }
  }

  const formatCurrency = (val) => {
    return new Intl.NumberFormat('en-IN', {
      style: 'currency',
      currency: 'INR',
      maximumFractionDigits: 0
    }).format(val)
  }

  const formatPercent = (val) => {
    if (val === null || val === undefined) return 'N/A'
    return (val * 100).toFixed(2) + '%'
  }

  return (
    <div className="container">
      <header className="header">
        <h1>Portfolyzer</h1>
        <p>Decision-First Portfolio Tracker</p>
      </header>

      <div className="upload-section">
        <h2>Ingest Portfolio</h2>
        <input type="file" accept=".csv" onChange={handleFileUpload} />
        {uploadStatus && <p className="status-msg">{uploadStatus}</p>}
      </div>

      {loading ? (
        <p>Loading portfolio data...</p>
      ) : (
        <div className="dashboard">
          <div className="summary-cards">
            <div className="card">
              <h3>Total Invested</h3>
              <p>{formatCurrency(portfolio?.total_invested || 0)}</p>
            </div>
            <div className="card">
              <h3>Portfolio Value</h3>
              <p>{formatCurrency(portfolio?.total_value || 0)}</p>
              <small>Simulated / Not Live</small>
            </div>
            <div className="card">
              <h3>XIRR</h3>
              <p className={portfolio?.portfolio_xirr >= 0 ? "text-green" : "text-red"}>
                {formatPercent(portfolio?.portfolio_xirr)}
              </p>
            </div>
          </div>

          <h2>Holdings Performance</h2>
          <table className="asset-table">
            <thead>
              <tr>
                <th>Asset</th>
                <th>Class</th>
                <th>Invested</th>
                <th>Abs Return</th>
                <th>XIRR</th>
              </tr>
            </thead>
            <tbody>
              {portfolio?.assets?.map((asset, index) => (
                <tr key={index}>
                  <td>{asset.asset_name}</td>
                  <td>{asset.asset_class}</td>
                  <td>{formatCurrency(asset.invested_value)}</td>
                  <td className={asset.absolute_return >= 0 ? "text-green" : "text-red"}>
                    {formatCurrency(asset.absolute_return)}
                  </td>
                  <td className={asset.xirr >= 0 ? "text-green" : "text-red"}>
                    {formatPercent(asset.xirr)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

export default App
