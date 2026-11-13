import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
  },
  preview: {
    port: 4173,
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.js'],
    globals: true,
    css: false,
    onConsoleLog(log) { return !/not wrapped in act/.test(log) },
  },
  build: {
    rollupOptions: {
      output: {
        // Split rarely-changing vendor code out of the app bundle so a deploy
        // that only touches app code doesn't invalidate the browser cache of
        // React, router and charting libraries, and no single chunk exceeds ~500 kB.
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined
          if (id.includes('recharts') || id.includes('d3-') || id.includes('victory-vendor')) return 'charts'
          return 'vendor'
        },
      },
    },
  },
})
