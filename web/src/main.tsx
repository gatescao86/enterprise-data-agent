import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'

// Every API request carries X-Requested-With: the server refuses changes
// without it (CSRF). All requests are same-origin paths.
const nativeFetch = window.fetch.bind(window)
window.fetch = (input, init = {}) => {
  if (typeof input !== 'string' || !input.startsWith('/')) return nativeFetch(input, init)
  const headers = new Headers(init.headers)
  headers.set('X-Requested-With', 'fetch')
  return nativeFetch(input, { ...init, headers })
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
