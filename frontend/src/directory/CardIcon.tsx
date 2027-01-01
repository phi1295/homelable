import { resolveServerPath } from '@/utils/basePath'
import type { DirectoryLayout } from './types'

/** A card's picture: one of the built-in drawings, or an uploaded file. */
export function CardIcon({ icon, icons, className }: { icon: string; icons: DirectoryLayout['icons']; className?: string }) {
  if (icon.startsWith('/')) return <img src={resolveServerPath(icon)} alt="" className={`object-contain ${className ?? ''}`} />
  return (
    <svg
      viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round"
      aria-hidden className={className}
      // Drawings that ship with the backend, never anything typed or uploaded.
      dangerouslySetInnerHTML={{ __html: (icons[icon] ?? icons['app-window'])?.svg ?? '' }}
    />
  )
}
