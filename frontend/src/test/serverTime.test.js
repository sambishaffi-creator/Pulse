import { describe, it, expect } from 'vitest'
import { parseServerTime } from '../utils/serverTime'

describe('parseServerTime', () => {
  it('reads a server time with no timezone marker as UTC (the Kenya +3h timer bug)', () => {
    const d = parseServerTime('2026-10-22T07:17:29.123456')
    expect(d.toISOString()).toBe('2026-10-22T07:17:29.123Z')
  })
  it('leaves strings that already carry a timezone alone', () => {
    expect(parseServerTime('2026-10-22T07:17:29Z').toISOString()).toBe('2026-10-22T07:17:29.000Z')
    expect(parseServerTime('2026-10-22T10:17:29+03:00').toISOString()).toBe('2026-10-22T07:17:29.000Z')
  })
  it('returns an invalid date for empty values instead of throwing', () => {
    expect(Number.isNaN(parseServerTime(null).getTime())).toBe(true)
    expect(Number.isNaN(parseServerTime('').getTime())).toBe(true)
  })
})
