import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The FastAPI backend (`furniture-ingest serve`) listens on :8000. In dev, Vite forwards
// API calls to it, so the browser sees one origin and no CORS setup is needed.
// In production FastAPI serves the built files itself (same origin again).
const API = 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/products': API,
      '/options': API,
      '/health': API,
    },
  },
})
