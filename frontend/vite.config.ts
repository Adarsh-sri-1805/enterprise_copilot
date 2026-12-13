import { defineConfig } from 'vite'
import { fileURLToPath, URL } from 'node:url'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/vite'

// Short commit id of this build, shown in the sidebar so a stale deployment is easy to spot.
// Vercel sets VERCEL_GIT_COMMIT_SHA for Git deployments; local builds show "local".
const build=(process.env.VERCEL_GIT_COMMIT_SHA||'').slice(0,7)||'local'

export default defineConfig({
  define: { __APP_BUILD__: JSON.stringify(build) },
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  plugins: [react(), tailwind()],
  server: { host: '127.0.0.1', proxy: { '/api': 'http://127.0.0.1:8000' } },
  preview: { host: '127.0.0.1', proxy: { '/api': 'http://127.0.0.1:8000' } },
})

