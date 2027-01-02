import type { RecordCheck } from './types'

/** How many services on this machine still need a record. */
export const missingCount = (check: RecordCheck | null): number =>
  check?.services.filter((service) => !service.skip && service.records.length === 0).length ?? 0
