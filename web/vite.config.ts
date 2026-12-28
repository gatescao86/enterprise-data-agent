import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, searchForWorkspaceRoot } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    // The chart chunk (vega, ~860 KB) is loaded only when a chart appears
    // (React.lazy in App.tsx), so its size doesn't slow the first page load.
    chunkSizeWarningLimit: 1000,
  },
  server: {
    // The page (localhost:5173) calls /api/...; Vite forwards those requests
    // to FastAPI. The browser sees a single origin, so no CORS is needed.
    proxy: { '/api': 'http://127.0.0.1:8000' },
    // ChartView imports the chart theme from sandbox/ (one file for both the
    // sandbox and the page). Allow that one file, not the rest of the repo.
    fs: { allow: [searchForWorkspaceRoot(process.cwd()), '../sandbox/chart_theme.json'] },
  },
})
