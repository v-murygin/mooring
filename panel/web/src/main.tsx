import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import App from './App'
// The two variable fonts (wght axis), before index.css so the @font-face rules
// exist when the stylesheet names the families. Vite bundles the woff2 files
// into dist/assets; nothing is fetched from a CDN.
import '@fontsource-variable/instrument-sans'
import '@fontsource-variable/jetbrains-mono'
import './index.css'
import { applyTheme, readTheme } from './lib/theme'

// The inline script in index.html has already painted the theme - this is not
// that. It re-asserts the same choice through the module that owns it, which is
// what arms the `prefers-color-scheme` listener: the inline script cannot
// subscribe to anything, so without this line a panel left open on `system`
// would keep the theme it was loaded with until the next reload.
applyTheme(readTheme())

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
