import { fileURLToPath, URL } from 'node:url'

// vitest/config re-exports vite's defineConfig with the `test` key typed in -
// the build itself never reads that key, so this changes nothing about `vite
// build`.
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  base: '/',
  build: {
    outDir: 'dist',
    rollupOptions: {
      // The service worker is its own entry, emitted at the root as `sw.js`
      // with no hash: the browser re-checks that one URL for a new worker
      // (the panel serves it with `no-cache`), so it can never be renamed.
      input: {
        index: fileURLToPath(new URL('./index.html', import.meta.url)),
        sw: fileURLToPath(new URL('./src/sw.ts', import.meta.url)),
      },
      output: {
        entryFileNames: (chunk) => (chunk.name === 'sw' ? 'sw.js' : 'assets/[name]-[hash].js'),
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: './src/test-setup.ts',
    // A fixed zone, so a new schedule's default zone (the browser's) is the same on every machine.
    env: { TZ: 'America/New_York' },
  },
})
