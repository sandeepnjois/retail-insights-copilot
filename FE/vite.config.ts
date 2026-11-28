import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The API runs on :8010 (BE/scripts/run_backend.py; API_PORT overrides). Proxying keeps the browser same-origin,
// and SSE responses stream through unbuffered.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { '/api': { target: `http://127.0.0.1:${process.env.API_PORT ?? 8010}`, changeOrigin: true } },
  },
})
