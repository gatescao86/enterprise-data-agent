import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, searchForWorkspaceRoot } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    // The lazy vega chunk is ~860 KB.
    chunkSizeWarningLimit: 1000,
  },
  server: {
    // Proxies /api to FastAPI (single origin).
    proxy: { '/api': 'http://127.0.0.1:8000' },
    // ChartView imports sandbox/chart_theme.json; only that file is allowed.
    fs: { allow: [searchForWorkspaceRoot(process.cwd()), '../sandbox/chart_theme.json'] },
  },
})
