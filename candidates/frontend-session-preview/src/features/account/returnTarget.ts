const fallback = '/app/world/life'

// Only an in-app relative URL may cross the login boundary.
export function safeReturnTarget(value: string | null | undefined): string {
  if (!value || !value.startsWith('/app/') || value.startsWith('//') || /[\\\u0000-\u001f\u007f]/.test(value)) return fallback
  const path = value.split(/[?#]/, 1)[0]
  if (/%(?:2f|5c|2e|25|0[0-9a-f]|1[0-9a-f]|7f)/i.test(path)) return fallback
  try {
    decodeURIComponent(value)
    const url = new URL(value, window.location.origin)
    if (url.origin !== window.location.origin || !url.pathname.startsWith('/app/')) return fallback
    return `${url.pathname}${url.search}`
  } catch { return fallback }
}

export function loginTarget(pathname: string, search = ''): string {
  return `/login?return_to=${encodeURIComponent(safeReturnTarget(pathname + search))}`
}
