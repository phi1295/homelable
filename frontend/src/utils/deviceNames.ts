/** Where a name came from, in plain words. Best first, as the backend ranks them. */
export const NAME_SOURCES: Record<string, string> = {
  bonjour: 'Announced on the network',
  dhcp: 'Given when it joined the network',
  mdns: 'Network host name (.local)',
  netbios: 'Windows network name (NetBIOS)',
  homelable: 'Changed in Homelable',
}

export interface AnnouncedName {
  source: string
  name: string
}

/** What a device calls itself, one entry per source that heard it. */
export function announcedNames(names: Record<string, { name?: string } | undefined> | null | undefined): AnnouncedName[] {
  return Object.keys(NAME_SOURCES).flatMap((source) => {
    const name = names?.[source]?.name
    return name ? [{ source, name }] : []
  })
}
