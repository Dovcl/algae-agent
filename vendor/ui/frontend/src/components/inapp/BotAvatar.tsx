import { Logo } from '../Icons'

export function BotAvatar({ size = 40 }: { size?: 30 | 32 | 40 }) {
  return <Logo size={size} className={`inapp-avatar is-${size}`} />
}
