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
  build: { outDir: 'dist' },
  test: {
    environment: 'jsdom',
    setupFiles: './src/test-setup.ts',
  },
})
