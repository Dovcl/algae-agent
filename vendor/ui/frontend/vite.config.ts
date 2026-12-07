import { fileURLToPath } from 'node:url'
import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

// 화면은 항상 fetch("/api/...") 상대 경로로 부르고, 개발 중에는 Vite가 백엔드로 넘긴다.
// 백엔드 포트는 저장소 루트 .env의 APP_PORT를 따른다 (없으면 8100).
const repoRoot = fileURLToPath(new URL('..', import.meta.url))

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, repoRoot, 'APP_')
  return {
    plugins: [react()],
    server: {
      proxy: {
        '/api': `http://127.0.0.1:${env.APP_PORT || '8100'}`,
      },
    },
  }
})
