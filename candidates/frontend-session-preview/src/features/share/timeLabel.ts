export function localTimeZoneLabel(at: Date = new Date()): string {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || '设备本地时区'
  const offset = -at.getTimezoneOffset()
  const sign = offset < 0 ? '-' : '+'
  const hours = String(Math.floor(Math.abs(offset) / 60)).padStart(2, '0')
  const minutes = String(Math.abs(offset) % 60).padStart(2, '0')
  return `${zone}（UTC${sign}${hours}:${minutes}）`
}

export function localTimeLabel(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '时间待核'
  return `${date.toLocaleString('zh-CN', { hour12: false })} ${localTimeZoneLabel(date)}`
}
