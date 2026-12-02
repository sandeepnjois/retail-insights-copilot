import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The API runs on :8010 (BE/scripts/run_backend.py; API_PORT overrides). Proxying keeps the browser same-origin,
// and SSE responses stream through unbuffered.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // `make share` serves the UI through a Cloudflare quick tunnel (*.trycloudflare.com). Vite rejects
    // unknown Host headers, so allow those, plus any SHARE_HOSTS=a.example.com,b.example.com (named tunnels).
    allowedHosts: ['.trycloudflare.com', ...(process.env.SHARE_HOSTS?.split(',').filter(Boolean) ?? [])],
    // ws: the live voice agent's WebSocket (/api/voice/live) goes through the same proxy
    proxy: { '/api': { target: `http://127.0.0.1:${process.env.API_PORT ?? 8010}`, changeOrigin: true, ws: true } },
  },
})
