import { create } from 'zustand'

import { directoryApi } from '@/api/client'
import { toDraft } from './layout'
import type { DirectoryLayout } from './types'

interface DirectoryStore {
  /** As last loaded or saved. */
  loaded: DirectoryLayout | null
  /** As it stands in the editor. Kept here, so a look at another screen loses nothing. */
  layout: DirectoryLayout | null
  busy: boolean
  error: string | null
  load: () => Promise<void>
  change: (edit: (layout: DirectoryLayout) => DirectoryLayout) => void
  discard: () => void
  save: () => Promise<boolean>
  undo: () => Promise<boolean>
}

function problem(error: unknown): string {
  const response = (error as { response?: { status?: number; data?: { detail?: unknown } } }).response
  if (typeof response?.data?.detail === 'string') return response.data.detail
  return response?.status === 422 ? 'Something here is too long, or is not a link' : 'Could not reach Homelable'
}

export const useDirectoryStore = create<DirectoryStore>()((set, get) => {
  const run = async (call: () => Promise<{ data: DirectoryLayout }>): Promise<boolean> => {
    set({ busy: true, error: null })
    try {
      const { data } = await call()
      set({ loaded: data, layout: data })
      return true
    } catch (error) {
      set({ error: problem(error) })
      return false
    } finally {
      set({ busy: false })
    }
  }
  return {
    loaded: null,
    layout: null,
    busy: false,
    error: null,
    load: async () => {
      if (get().layout === get().loaded) await run(directoryApi.layout)
    },
    change: (edit) => set((s) => (s.layout ? { layout: edit(s.layout) } : s)),
    discard: () => set((s) => ({ layout: s.loaded, error: null })),
    save: async () => {
      const { layout, loaded } = get()
      return layout && loaded ? run(() => directoryApi.saveLayout(toDraft(layout, loaded))) : false
    },
    undo: () => run(directoryApi.undoLayout),
  }
})
