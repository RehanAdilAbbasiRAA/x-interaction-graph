import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// dev: UI on :5173, API calls proxied to the FastAPI backend (no CORS needed)
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/health': 'http://127.0.0.1:8000',
    },
  },
})
