import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import App from './App'
// The one bundled font, JetBrains Mono (variable, wght axis), before index.css
// so its @font-face rules exist when the stylesheet names the family. Vite
// bundles the woff2 files into dist/assets; nothing is fetched from a CDN. Sans
// is the system UI face and needs no import.
import '@fontsource-variable/jetbrains-mono'
import './index.css'
import { pruneDrafts } from './lib/drafts'
import { registerServiceWorker } from './lib/push'
import { applyTheme, readTheme } from './lib/theme'

// The inline script in index.html has already painted the theme - this is not
// that. It re-asserts the same choice through the module that owns it, which is
// what arms the `prefers-color-scheme` listener: the inline script cannot
// subscribe to anything, so without this line a panel left open on `system`
// would keep the theme it was loaded with until the next reload.
applyTheme(readTheme())

// Drafts older than 30 days go once per app start (spec P8).
pruneDrafts()

// The push worker (spec P13), only where the browser has push at all. It has
// no fetch handler: loading the panel is not changed by it.
registerServiceWorker()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
