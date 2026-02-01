const express = require('express');
const { createProxyMiddleware } = require('http-proxy-middleware');
const path = require('path');

const app = express();
const PORT = 3000;
const API_URL = 'http://127.0.0.1:8000'; // FastAPI Backend

// Proxy API requests to backend
app.use('/api', createProxyMiddleware({
    target: API_URL,
    changeOrigin: true,
    pathRewrite: {
        '^/api': '', // Remove /api prefix when forwarding to FastAPI? 
        // Wait, my FastAPI routes are /upload and /portfolio. 
        // So if I request /api/upload, it should go to /upload. 
        // Yes, pathRewrite is correct.
    },
    onProxyReq: (proxyReq, req, res) => {
        // console.log(`[Proxy] ${req.method} ${req.path} -> ${API_URL}`);
    },
    onError: (err, req, res) => {
        console.error('[Proxy Error]', err);
        res.status(500).send('Proxy Error');
    }
}));

// Serve static files from React build
const CLIENT_BUILD_PATH = path.join(__dirname, 'client', 'dist');
app.use(express.static(CLIENT_BUILD_PATH));

// Handle React routing, return all requests to React app
app.get('*', (req, res) => {
    res.sendFile(path.join(CLIENT_BUILD_PATH, 'index.html'));
});

app.listen(PORT, () => {
    console.log(`Frontend Server running at http://localhost:${PORT}`);
    console.log(`Proxying /api requests to ${API_URL}`);
});
