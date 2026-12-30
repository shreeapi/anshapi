import { useEffect, useRef, useState, type ButtonHTMLAttributes, type FormEvent, type ReactNode } from 'react'
import { Link, NavLink, useLocation } from 'react-router-dom'
import { api, turnstileSiteKey } from './lib/api'
import { useAuth } from './lib/auth'

const btn = 'inline-flex items-center justify-center rounded-[3px] border px-3.5 py-2 text-sm font-medium disabled:opacity-50 cursor-pointer'
export const styles = {
  primary: `${btn} border-accent bg-accent text-on-accent hover:brightness-110`,
  plain: `${btn} border-line bg-surface hover:border-ink`,
  danger: `${btn} border-line bg-surface text-danger hover:border-danger`,
}
export function Button({ kind = 'plain', ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { kind?: keyof typeof styles }) {
  return <button type="button" {...p} className={`${styles[kind]} ${p.className ?? ''}`} />
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-sm font-medium">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-xs text-muted">{hint}</span>}
    </label>
  )
}

export const Note = ({ children, bad }: { children: ReactNode; bad?: boolean }) =>
  <p role={bad ? 'alert' : 'status'} className={`border-l-2 pl-3 text-sm ${bad ? 'border-danger text-danger' : 'border-accent text-muted'}`}>{children}</p>

/** Loading, error and empty states in one place. */
export function Load({ s, empty, children }: { s: { data?: any; error?: string; loading: boolean; reload: () => void }; empty?: string; children: (d: any) => ReactNode }) {
  if (s.error) return <div className="space-y-3"><Note bad>{s.error}</Note><Button onClick={s.reload}>Try again</Button></div>
  if (s.data === undefined) return <p className="animate-pulse text-muted" role="status">Loading…</p>
  if (empty && Array.isArray(s.data) && s.data.length === 0) return <p className="border border-dashed border-line p-5 text-muted">{empty}</p>
  return <>{children(s.data)}</>
}

export function Table({ head, rows, empty }: { head: string[]; rows: ReactNode[][]; empty: string }) {
  if (!rows.length) return <p className="border border-dashed border-line p-5 text-muted">{empty}</p>
  return (
    <div className="overflow-x-auto border border-line bg-surface">
      <table className="w-full text-left text-sm">
        <thead><tr className="border-b border-line">{head.map((h, i) => <th key={i} scope="col" className="px-3 py-2 font-medium whitespace-nowrap">{h}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i} className="border-b border-line last:border-0 align-top">{r.map((c, j) => <td key={j} className="px-3 py-2">{c}</td>)}</tr>)}</tbody>
      </table>
    </div>
  )
}

export function Code({ children, label }: { children: string; label?: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <figure className="min-w-0 border border-line bg-code">
      <figcaption className="flex items-center justify-between border-b border-line px-3 py-1.5 text-xs text-muted">
        <span>{label}</span>
        <button type="button" className="cursor-pointer hover:text-ink" onClick={() => navigator.clipboard.writeText(children).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500) })}>{copied ? 'Copied' : 'Copy'}</button>
      </figcaption>
      <pre tabIndex={0} className="max-h-96 overflow-auto p-3 font-mono text-[13px] leading-relaxed"><code>{children}</code></pre>
    </figure>
  )
}

/** Form wrapper with pending and error handling. */
export function Form({ onSubmit, submit, children, className = '' }: { onSubmit: (f: FormData, el: HTMLFormElement) => Promise<string | void>; submit: string; children: ReactNode; className?: string }) {
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ text: string; bad?: boolean }>()
  async function go(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const el = e.currentTarget
    setBusy(true); setMsg(undefined)
    try { const ok = await onSubmit(new FormData(el), el); if (ok) setMsg({ text: ok }) }
    catch (err: any) { setMsg({ text: err.message, bad: true }) }
    finally { setBusy(false); window.dispatchEvent(new Event('captcha-reset')) } // tokens are single use
  }
  return (
    <form onSubmit={go} className={`space-y-4 ${className}`}>
      {children}
      {msg && <Note bad={msg.bad}>{msg.text}</Note>}
      <button type="submit" disabled={busy} className={styles.primary}>{busy ? 'Working…' : submit}</button>
    </form>
  )
}

/** A button that runs an async action, optionally after confirming, and reports failures. */
export function Action({ run, label, confirm, kind = 'plain', done }: { run: () => Promise<unknown>; label: string; confirm?: string; kind?: keyof typeof styles; done?: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  return (
    <span className="inline-block">
      <Button kind={kind} disabled={busy} onClick={async () => {
        if (confirm && !window.confirm(confirm)) return
        setBusy(true); setError('')
        try { await run(); done?.() } catch (e: any) { setError(e.message) } finally { setBusy(false) }
      }}>{label}</Button>
      {error && <span role="alert" className="mt-1 block max-w-60 text-xs text-danger">{error}</span>}
    </span>
  )
}

export function Turnstile({ onToken }: { onToken: (t: string) => void }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!turnstileSiteKey) return
    let id: string | undefined
    let live = true
    const ts = () => (window as any).turnstile
    const render = () => { if (live && ref.current && id === undefined) id = ts().render(ref.current, { sitekey: turnstileSiteKey, callback: onToken }) }
    const reset = () => { if (id !== undefined) { onToken(''); ts().reset(id) } }
    window.addEventListener('captcha-reset', reset)
    let script = document.querySelector<HTMLScriptElement>('script[data-turnstile]')
    if (ts()) render()
    else {
      if (!script) {
        script = document.createElement('script')
        script.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'
        script.dataset.turnstile = ''
        document.head.appendChild(script)
      }
      script.addEventListener('load', render)
    }
    return () => { live = false; window.removeEventListener('captcha-reset', reset); script?.removeEventListener('load', render); if (id !== undefined) ts().remove(id) }
  }, [])
  return <div ref={ref} />
}

export function Stars({ value }: { value: number }) {
  return <span className="font-mono text-sm" aria-label={`${value} out of 5`}>{value.toFixed(1)} / 5</span>
}

export function Avatar({ name, size = 28 }: { name: string | null; size?: number }) {
  return name
    ? <img src={`/api/avatars/${name}`} width={size} height={size} alt="" className="rounded-full border border-line" />
    : <span style={{ width: size, height: size }} className="inline-block rounded-full border border-line bg-code" />
}

export function Tabs({ base, tabs }: { base: string; tabs: [string, string][] }) {
  return (
    <nav aria-label="Section" className="mb-6 flex gap-5 overflow-x-auto border-b border-line">
      {tabs.map(([path, label]) => (
        <NavLink key={path} to={path ? `${base}/${path}` : base} end={!path}
          className={({ isActive }) => `-mb-px border-b-2 pb-2 text-sm whitespace-nowrap ${isActive ? 'border-accent font-medium' : 'border-transparent text-muted hover:text-ink'}`}>{label}</NavLink>
      ))}
    </nav>
  )
}

function ThemeToggle() {
  const [theme, setTheme] = useState(document.documentElement.dataset.theme ?? 'light')
  return (
    <button type="button" className="cursor-pointer text-sm text-muted hover:text-ink" onClick={() => {
      const next = theme === 'dark' ? 'light' : 'dark'
      document.documentElement.dataset.theme = next
      try { localStorage.setItem('theme', next) } catch { /* private mode */ }
      setTheme(next)
    }}>{theme === 'dark' ? 'Light mode' : 'Dark mode'}</button>
  )
}

export function Layout({ children }: { children: ReactNode }) {
  const { user, setUser } = useAuth()
  const [open, setOpen] = useState(false)
  const loc = useLocation()
  useEffect(() => { setOpen(false); window.scrollTo(0, 0) }, [loc.pathname])
  const link = 'text-sm hover:text-accent'
  const foot: [string, [string, string][]][] = [
    ['Marketplace', [['/apis', 'Browse APIs'], ['/#sell', 'Publish an API'], ['/status', 'Status'], ['/docs', 'Docs']]],
    ['Company', [['/about', 'About'], ['/contact', 'Contact']]],
    ['Legal', [['/terms', 'Terms'], ['/privacy', 'Privacy'], ['/refund', 'Refunds'], ['/acceptable-use', 'Acceptable use']]],
  ]
  return (
    <div className="flex min-h-screen flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:p-2">Skip to content</a>
      <header className="border-b border-line">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-x-6 gap-y-3 px-4 py-3">
          <Link to="/" className="font-mono text-lg font-semibold">anshapi</Link>
          <button type="button" className={`${styles.plain} md:hidden`} aria-expanded={open} onClick={() => setOpen(!open)}>Menu</button>
          <nav aria-label="Main" className={`${open ? 'flex' : 'hidden'} w-full flex-col items-start gap-3 md:flex md:w-auto md:flex-row md:items-center md:gap-5`}>
            <Link className={link} to="/apis">APIs</Link>
            <Link className={link} to="/docs">Docs</Link>
            <Link className={link} to="/status">Status</Link>
            {user ? <>
              <Link className={link} to="/dashboard">Dashboard</Link>
              <Link className={link} to="/provider">Provider</Link>
              {user.is_admin && <Link className={link} to="/admin">Admin</Link>}
              <button type="button" className={`${link} cursor-pointer`} onClick={() => api('/api/auth/logout', 'POST').finally(() => { setUser(null); location.assign('/') })}>Sign out</button>
            </> : <>
              <Link className={link} to="/login">Sign in</Link>
              <Link className={styles.primary} to="/signup">Create account</Link>
            </>}
            <ThemeToggle />
          </nav>
        </div>
      </header>
      <main id="main" className="mx-auto w-full max-w-6xl flex-1 px-4 py-10">{children}</main>
      <footer className="border-t border-line">
        <div className="mx-auto grid max-w-6xl gap-6 px-4 py-8 sm:grid-cols-4">
          <p className="text-sm text-muted"><span className="font-mono font-semibold text-ink">anshapi</span><br />APIs bought and sold in rupees, behind one gateway.</p>
          {foot.map(([title, items]) => (
            <div key={title}>
              <h3 className="mb-2 text-sm">{title}</h3>
              <ul className="space-y-1">{items.map(([to, label]) => <li key={to}><Link to={to} className="text-sm text-muted hover:text-ink">{label}</Link></li>)}</ul>
            </div>
          ))}
        </div>
      </footer>
    </div>
  )
}
