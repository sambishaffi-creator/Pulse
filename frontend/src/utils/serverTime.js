// The server stores every time in UTC but sends it WITHOUT a timezone marker, for example
// "2026-10-22T07:17:29.123456". A browser reads a string like that as LOCAL time, so in Kenya (UTC+3)
// every timer was 3 hours out. This reads such strings as UTC, which is what they are.
export function parseServerTime(value) {
  if (value instanceof Date) return value
  if (value === null || value === undefined || value === '') return new Date(NaN)
  const text = String(value)
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(text)
  const isDateTime = /T\d{2}:\d{2}/.test(text)
  return new Date(isDateTime && !hasZone ? `${text}Z` : text)
}
