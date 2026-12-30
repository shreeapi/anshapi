import { useCallback, useEffect, useState } from 'react'

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message) }
}

const readCsrf = () => document.cookie.match(/__Host-anshapi_csrf=([^;]+)/)?.[1] ?? ''

export let turnstileSiteKey = ''
export async function loadCsrf() {
  const r = await fetch('/api/auth/csrf', { credentials: 'same-origin' })
  turnstileSiteKey = (await r.json()).turnstile_site_key
}

export async function api<T = any>(url: string, method = 'GET', body?: unknown): Promise<T> {
  const send = async () => {
    const headers: Record<string, string> = {}
    if (method !== 'GET') headers['x-csrf-token'] = readCsrf()
    const form = body instanceof FormData
    if (body !== undefined && !form) headers['content-type'] = 'application/json'
    return fetch(url, {
      method, headers, credentials: 'same-origin',
      body: body === undefined ? undefined : form ? body : JSON.stringify(body),
    })
  }
  if (method !== 'GET' && !readCsrf()) await loadCsrf()
  let r = await send().catch(() => { throw new ApiError('No connection to AnshAPI. Check your network.', 0) })
  if (r.status === 403 && method !== 'GET') { await loadCsrf(); r = await send() }
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw new ApiError(typeof data.detail === 'string' ? data.detail : data.error?.message ?? `Request failed (${r.status})`, r.status)
  return data as T
}

export function useLoad<T = any>(url: string | null) {
  const [state, setState] = useState<{ data?: T; error?: string; loading: boolean }>({ loading: true })
  const [tick, setTick] = useState(0)
  useEffect(() => {
    if (!url) return
    let live = true
    setState(s => ({ ...s, loading: true, error: undefined }))
    api<T>(url).then(data => live && setState({ data, loading: false }))
      .catch(e => live && setState({ error: e.message, loading: false }))
    return () => { live = false }
  }, [url, tick])
  return { ...state, reload: useCallback(() => setTick(t => t + 1), []) }
}

export const rupees = (paise: number) =>
  new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', minimumFractionDigits: paise % 100 ? 2 : 0 }).format(paise / 100)
export const date = (s: string) => new Date(s).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })
export const dateTime = (s: string) => new Date(s).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
