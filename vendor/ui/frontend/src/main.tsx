import { lazy, StrictMode, Suspense } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'

// 주소에 ?view=app이 있으면 인앱(메신저형) 모드. 엔진 연결·대화 처리는 같다 (useChat).
// 인앱 화면과 CSS는 따로 불러와 기본 화면(/)의 번들·스타일에 섞이지 않게 한다.
const InApp = lazy(() => import('./InApp.tsx'))
const inApp = new URLSearchParams(location.search).get('view') === 'app'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {inApp ? (
      <Suspense fallback={null}>
        <InApp />
      </Suspense>
    ) : (
      <App />
    )}
  </StrictMode>,
)
