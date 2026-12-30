import QRCode from 'qrcode'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, date, dateTime, rupees, useLoad } from '../lib/api'
import { useAuth } from '../lib/auth'
import { Action, Avatar, Button, Code, Field, Form, Load, Note, Table, Tabs } from '../ui'

export const Stat = ({ label, value }: { label: string; value: React.ReactNode }) =>
  <div className="border-l border-line pl-3"><dt className="text-sm text-muted">{label}</dt><dd className="font-mono text-2xl">{value}</dd></div>

function Chart({ days }: { days: { date: string; calls: number; errors: number }[] }) {
  if (!days.length) return <p className="border border-dashed border-line p-5 text-muted">No calls in the last 30 days.</p>
  const byDate = Object.fromEntries(days.map(d => [d.date, d]))
  const series = Array.from({ length: 30 }, (_, i) => {
    const key = new Date(Date.now() - (29 - i) * 86400000).toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })
    return byDate[key] ?? { date: key, calls: 0, errors: 0 }
  })
  const max = Math.max(1, ...series.map(d => d.calls))
  return (
    <figure>
      <figcaption className="mb-1 text-sm text-muted">Calls per day, last 30 days. Peak {max}. Red is errors.</figcaption>
      <div className="flex h-36 items-end gap-px border-b border-line">
        {series.map(d => (
          <div key={d.date} title={`${d.date}: ${d.calls} calls, ${d.errors} errors`} className="flex h-full flex-1 flex-col justify-end">
            <div className="bg-danger" style={{ height: `${d.errors / max * 100}%` }} />
            <div className="bg-accent" style={{ height: `${(d.calls - d.errors) / max * 100}%` }} />
          </div>
        ))}
      </div>
    </figure>
  )
}

function Overview() {
  const s = useLoad('/api/me/overview')
  return (
    <Load s={s}>{d => (
      <div className="space-y-8">
        <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Stat label="Wallet" value={rupees(d.balance_paise)} />
          <Stat label="Active plans" value={d.subscriptions.length} />
          <Stat label="Calls today" value={d.calls_today} />
          <Stat label="Calls this month" value={d.calls_month} />
        </dl>
        <Chart days={d.daily} />
        <div className="space-y-2"><h2>Subscriptions</h2>
          <Table empty="You are not subscribed to anything yet. Browse the APIs to start." head={['API', 'Plan', 'Used', 'Ends', '']} rows={d.subscriptions.map((x: any) => [
            <Link className="underline" to={`/apis/${x.provider}/${x.slug}`}>{x.api}</Link>, `${x.plan} · ${x.price_paise ? rupees(x.price_paise) : 'Free'}`,
            <span className="font-mono">{x.used} / {x.quota}</span>, date(x.period_end),
            <Action label="Cancel" kind="danger" confirm="Cancel now? Access stops immediately and there is no automatic refund." run={() => api(`/api/subscriptions/${x.id}`, 'DELETE')} done={s.reload} />,
          ])} />
        </div>
      </div>
    )}</Load>
  )
}

function Keys() {
  const s = useLoad('/api/me/keys')
  const [secret, setSecret] = useState('')
  return (
    <div className="space-y-6">
      {secret && <div className="space-y-2"><Note>Copy this key now. It will not be shown again.</Note><Code label="New API key">{secret}</Code><Button onClick={() => setSecret('')}>I have saved it</Button></div>}
      <Form className="max-w-md" submit="Create key" onSubmit={async (f, el) => {
        const d = await api('/api/me/keys', 'POST', { name: f.get('name'), ip_allowlist: String(f.get('ips')).split(/[\s,]+/).filter(Boolean) })
        setSecret(d.key); el.reset(); s.reload()
      }}>
        <Field label="Key name"><input name="name" required maxLength={60} placeholder="production server" /></Field>
        <Field label="IP allowlist (optional)" hint="IPs or CIDR ranges, separated by commas."><input name="ips" /></Field>
      </Form>
      <Load s={s}>{keys => (
        <Table empty="No keys yet." head={['Name', 'Starts with', 'Allowed IPs', 'Last used', '']} rows={keys.map((k: any) => [
          k.name, <code className="font-mono">{k.prefix}…</code>, k.ip_allowlist.join(', ') || 'Any', k.last_used_at ? dateTime(k.last_used_at) : 'Never',
          k.revoked_at ? <span className="text-muted">Revoked</span> : <span className="flex gap-2">
            <Action label="Rotate" confirm="The old key stops working immediately. Continue?" run={async () => { setSecret((await api(`/api/me/keys/${k.id}/rotate`, 'POST')).key) }} done={s.reload} />
            <Action label="Revoke" kind="danger" confirm="Revoke this key?" run={() => api(`/api/me/keys/${k.id}`, 'DELETE')} done={s.reload} />
          </span>,
        ])} />
      )}</Load>
    </div>
  )
}

function Logs() {
  const [page, setPage] = useState(1)
  const s = useLoad(`/api/me/logs?page=${page}`)
  return (
    <Load s={s}>{rows => (
      <div className="space-y-3">
        <Table empty="No requests yet." head={['Time', 'Request', 'Status', 'Latency', 'Counted']} rows={rows.map((r: any) => [
          dateTime(r.created_at), <code className="font-mono break-all">{r.method} {r.path}</code>,
          <span className={`font-mono ${r.status >= 400 ? 'text-danger' : ''}`}>{r.status}</span>, `${r.latency_ms} ms`, r.charged ? 'Yes' : 'No',
        ])} />
        <div className="flex gap-2"><Button disabled={page === 1} onClick={() => setPage(page - 1)}>Newer</Button><Button disabled={rows.length < 50} onClick={() => setPage(page + 1)}>Older</Button></div>
      </div>
    )}</Load>
  )
}

function Wallet() {
  const orders = useLoad('/api/orders')
  const invoices = useLoad('/api/me/invoices')
  const overview = useLoad('/api/me/overview')
  const refresh = () => { orders.reload(); invoices.reload(); overview.reload() }
  return (
    <div className="space-y-8">
      {overview.data && <dl><Stat label="Balance" value={rupees(overview.data.balance_paise)} /></dl>}
      <Form className="max-w-xs no-print" submit="Add money" onSubmit={async f => {
        const d = await api('/api/orders', 'POST', { amount_paise: Math.round(Number(f.get('amount')) * 100) })
        orders.reload()
        window.open(d.payment_url, '_blank', 'noopener')
        return 'Finish paying in the new tab, or use the Pay link below. Your balance updates once ShreePay confirms it.'
      }}>
        <Field label="Amount (₹)"><input name="amount" type="number" min={10} max={50000} step="0.01" required /></Field>
      </Form>
      <div className="space-y-2 no-print"><h2>Top-up orders</h2>
        <Load s={orders}>{rows => <Table empty="No orders yet." head={['Order', 'Amount', 'Status', '']} rows={rows.map((o: any) => [
          <span className="font-mono text-xs">{o.order_id}<br />{dateTime(o.created_at)}</span>, rupees(o.amount_paise), o.status === 'review' ? 'Under review' : o.status,
          o.status === 'pending' ? <span className="flex gap-2">{o.payment_url && <a className="underline" href={o.payment_url} target="_blank" rel="noopener noreferrer">Pay</a>}<Action label="Check now" run={() => api(`/api/orders/${o.order_id}/check`, 'POST')} done={refresh} /></span> : '',
        ])} />}</Load>
      </div>
      <div className="space-y-2"><h2>Invoices and statement</h2>
        <Load s={invoices}>{rows => <Table empty="Nothing yet." head={['Number', 'Date', 'Description', 'Amount']} rows={rows.map((r: any) => [
          <span className="font-mono">AA-{r.id}</span>, date(r.created_at), r.memo, <span className="font-mono whitespace-nowrap">{r.amount_paise > 0 ? '+' : ''}{rupees(r.amount_paise)}</span>,
        ])} />}</Load>
        <Button className="no-print" onClick={() => window.print()}>Print statement</Button>
      </div>
    </div>
  )
}

function Notifications() {
  const s = useLoad('/api/me/notifications')
  return (
    <Load s={s} empty="No notifications.">{rows => (
      <div className="space-y-3">
        <Action label="Mark all as read" run={() => api('/api/me/notifications/read', 'POST')} done={s.reload} />
        <ul className="border-t border-line">{rows.map((n: any) => <li key={n.id} className={`border-b border-line py-2 ${n.read ? 'text-muted' : 'font-medium'}`}>{n.message}<span className="block text-xs font-normal text-muted">{dateTime(n.created_at)}</span></li>)}</ul>
      </div>
    )}</Load>
  )
}

function Security() {
  const { user, setUser } = useAuth()
  const sessions = useLoad('/api/auth/sessions')
  const [setup, setSetup] = useState<{ secret: string; qr: string }>()
  return (
    <div className="max-w-3xl space-y-10">
      <section className="space-y-3"><h2>Profile</h2>
        <div className="flex items-center gap-3"><Avatar name={user!.avatar} size={56} /><div><p className="font-medium">{user!.username}</p><p className="text-sm text-muted">{user!.email}</p></div></div>
        <Form className="max-w-md" submit="Save profile" onSubmit={async f => { setUser((await api('/api/me/profile', 'POST', f)).user); return 'Saved.' }}>
          <Field label="Bio (shown on your provider page)"><textarea name="bio" rows={3} maxLength={500} defaultValue={user!.bio} /></Field>
          <Field label="New picture (optional)"><input name="avatar" type="file" accept="image/jpeg,image/png,image/webp" /></Field>
        </Form>
      </section>
      <section className="space-y-3"><h2>Password</h2>
        <Form className="max-w-md" submit="Change password" onSubmit={async (f, el) => { await api('/api/me/password', 'POST', { current: f.get('current'), new: f.get('new') }); el.reset(); sessions.reload(); return 'Password changed. Other sessions were signed out.' }}>
          <Field label="Current password"><input name="current" type="password" required autoComplete="current-password" /></Field>
          <Field label="New password"><input name="new" type="password" minLength={10} required autoComplete="new-password" /></Field>
        </Form>
      </section>
      <section className="space-y-3"><h2>Two-factor sign-in</h2>
        <p className="text-muted">{user!.totp_enabled ? 'On. Sign-in needs a code from your authenticator app.' : 'Off.'}</p>
        {!user!.totp_enabled && !setup && <Action label="Set up" run={async () => { const d = await api('/api/auth/2fa/setup', 'POST'); setSetup({ secret: d.secret, qr: await QRCode.toDataURL(d.uri, { margin: 1 }) }) }} />}
        {setup && !user!.totp_enabled && <><img src={setup.qr} alt="QR code for your authenticator app" width={180} height={180} /><p className="text-sm">Or enter this key: <code className="font-mono break-all">{setup.secret}</code></p></>}
        {(setup || user!.totp_enabled) && <Form key={String(user!.totp_enabled)} className="max-w-md" submit={user!.totp_enabled ? 'Turn off' : 'Turn on'} onSubmit={async f => {
          const d = await api(`/api/auth/2fa/${user!.totp_enabled ? 'disable' : 'enable'}`, 'POST', { code: f.get('code'), password: f.get('password') })
          setUser({ ...user!, totp_enabled: d.totp_enabled }); setSetup(undefined); sessions.reload()
        }}>
          <Field label="Password"><input name="password" type="password" required /></Field>
          <Field label="Code from your app"><input name="code" inputMode="numeric" required /></Field>
        </Form>}
      </section>
      <section className="space-y-3"><h2>Active sessions</h2>
        <Load s={sessions}>{rows => <Table empty="" head={['Browser', 'IP', 'Last seen', '']} rows={rows.map((x: any) => [
          <span className="block max-w-xs truncate" title={x.user_agent}>{x.user_agent || 'Unknown'}</span>, x.ip, dateTime(x.last_seen),
          x.current ? 'This one' : <Action label="Sign out" run={() => api(`/api/auth/sessions/${x.id}`, 'DELETE')} done={sessions.reload} />,
        ])} />}</Load>
      </section>
    </div>
  )
}

export default function Dashboard() {
  const { tab = '' } = useParams()
  const views: Record<string, React.ReactNode> = { '': <Overview />, keys: <Keys />, logs: <Logs />, wallet: <Wallet />, notifications: <Notifications />, security: <Security /> }
  return (
    <div className="space-y-6">
      <h1>Dashboard</h1>
      <Tabs base="/dashboard" tabs={[['', 'Overview'], ['keys', 'API keys'], ['logs', 'Request logs'], ['wallet', 'Wallet and invoices'], ['notifications', 'Notifications'], ['security', 'Profile and security']]} />
      {views[tab] ?? views['']}
    </div>
  )
}
