import waves40 from './icons/waves.svg'
import waves32 from './icons/waves-32.svg'

/** Figma InApp/BotAvatar: 앱 로고(잉크 바탕 + 물결)를 원형으로 옮긴 봇 프로필. */
export function BotAvatar({ size = 40 }: { size?: 30 | 32 | 40 }) {
  return (
    <span className={`inapp-avatar is-${size}`} aria-hidden>
      <img src={size === 40 ? waves40 : waves32} alt="" />
    </span>
  )
}
