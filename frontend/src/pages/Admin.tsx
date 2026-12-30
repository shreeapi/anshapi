import { useState } from 'react'
import { useParams } from 'react-router-dom'
import { api, date, dateTime, rupees, useLoad } from '../lib/api'
import { useAuth } from '../lib/auth'
import { Action, Code, Field, Form, Load, Note, Table, Tabs } from '../ui'
import { Stat } from './Dashboard'

/** Ask for a reason or reference, then post. Cancel aborts. */
const ask = async (question: string, run: (text: string) => Promise<unknown>) => {
  const text = window.prompt(question)
  if (text !== null) await run(text)
}

function Overview() {
  const s = useLoad('/api/admin/stats')
  return (
    <Load s={s}>{d => (
      <div className="space-y-8">
        {d.ledger_imbalance_paise !== 0 && <Note bad>Ledger does not balance: {d.ledger_imbalance_paise} paise. Stop payouts and investigate.</Note>}
        <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Stat label="Commission earned" value={rupees(d.revenue_paise)} />
          {['users', 'live_apis', 'pending_apis', 'pending_orders', 'orders_in_review', 'held_withdrawals', 'open_reports'].map(k => <Stat key={k} label={k.replaceAll('_', ' ')} value={d[k]} />)}
        </dl>
        <Form className="max-w-xs" submit="Set commission" onSubmit={async f => { await api('/api/admin/commission', 'PUT', { commission_bps: Math.round(Number(f.get('pct')) * 100) }); s.reload(); return 'Applies to new purchases.' }}>
          <Field label="Commission (%)"><input name="pct" type="number" min={0} max={50} step="0.01" defaultValue={d.commission_bps / 100} required /></Field>
        </Form>
      </div>
    )}</Load>
  )
}

function Users() {
  const [q, setQ] = useState('')
  const s = useLoad(`/api/admin/users?q=${encodeURIComponent(q)}`)
  return (
    <div className="space-y-4">
      <input className="max-w-sm" aria-label="Search users" placeholder="Search username or email" value={q} onChange={e => setQ(e.target.value)} />
      <Load s={s}>{rows => <Table empty="No users." head={['User', 'Joined', 'Wallet', 'State', '']} rows={rows.map((u: any) => [
        <>{u.username}<br /><span className="text-muted">{u.email}</span></>, date(u.created_at), rupees(u.wallet_paise), u.suspended ? 'Suspended' : u.verified ? 'Active' : 'Unverified',
        u.is_admin ? 'Admin' : <span className="flex flex-wrap gap-2">
          <Action kind={u.suspended ? 'plain' : 'danger'} label={u.suspended ? 'Unsuspend' : 'Suspend'} confirm={`${u.suspended ? 'Unsuspend' : 'Suspend'} ${u.username}?`} run={() => api(`/api/admin/users/${u.id}/${u.suspended ? 'unsuspend' : 'suspend'}`, 'POST', {})} done={s.reload} />
          {u.wallet_paise > 0 && <Action label="Record bank refund" run={async () => {
            const amount = window.prompt(`Amount already sent to ${u.username}'s bank (₹)`)
            if (amount) await ask('Bank UTR of that transfer', reference => api(`/api/admin/users/${u.id}/wallet-refund`, 'POST', { amount_paise: Math.round(Number(amount) * 100), reference }))
          }} done={s.reload} />}
        </span>,
      ])} />}</Load>
    </div>
  )
}

function Approvals() {
  const [status, setStatus] = useState('pending')
  const s = useLoad(`/api/admin/apis?status=${status}`)
  const act = (a: any, action: string, label: string, needsNote: boolean) =>
    <Action label={label} kind={needsNote ? 'danger' : 'primary'} done={s.reload}
      run={() => needsNote ? ask('Reason shown to the provider', note => api(`/api/admin/apis/${a.id}/${action}`, 'POST', { note })) : api(`/api/admin/apis/${a.id}/${action}`, 'POST', { revision: a.revision })} />
  return (
    <div className="space-y-4">
      <select className="max-w-xs" aria-label="Status" value={status} onChange={e => setStatus(e.target.value)}>{['pending', 'approved', 'suspended', 'rejected', 'draft'].map(x => <option key={x}>{x}</option>)}</select>
      <Load s={s} empty={`No ${status} APIs.`}>{rows => rows.map((a: any) => (
        <article key={a.id} className="space-y-3 border border-line bg-surface p-4">
          <h2>{a.name} <span className="text-sm font-normal text-muted">by {a.provider}</span></h2>
          {a.policy_flags.length > 0 && <Note bad>Possible policy problem: {a.policy_flags.join(', ')}</Note>}
          <p>{a.summary}</p>
          <p className="text-sm whitespace-pre-line text-muted">{a.description}</p>
          <p className="font-mono text-sm break-all">{a.base_url} · domain {a.verified ? 'verified' : 'not verified'}</p>
          <Code label="Endpoints">{a.endpoints.map((e: any) => `${e.method} ${e.path}  ${e.summary}`).join('\n')}</Code>
          <div className="flex gap-2">
            {a.status === 'pending' && <>{act(a, 'approve', 'Approve', false)}{act(a, 'reject', 'Reject', true)}</>}
            {['approved', 'pending', 'draft'].includes(a.status) && act(a, 'suspend', 'Suspend', true)}
            {a.status === 'suspended' && act(a, 'restore', 'Restore as draft', false)}
          </div>
        </article>
      ))}</Load>
    </div>
  )
}

function Orders() {
  const s = useLoad('/api/admin/orders')
  return <Load s={s}>{rows => <Table empty="No orders." head={['Order', 'User', 'Amount', 'Status', '']} rows={rows.map((o: any) => [
    <span className="font-mono text-xs">{o.order_id}<br />{dateTime(o.created_at)}</span>, o.username, rupees(o.amount_paise), o.status,
    o.status !== 'paid' && <Action label="Check with ShreePay" run={() => api(`/api/admin/orders/${o.id}/recheck`, 'POST')} done={s.reload} />,
  ])} />}</Load>
}

function Refunds() {
  const s = useLoad('/api/admin/subscriptions')
  return <Load s={s}>{rows => <Table empty="No paid purchases." head={['Date', 'User', 'API', 'Price', 'Used', '']} rows={rows.map((x: any) => [
    date(x.created_at), x.username, x.api, rupees(x.price_paise), x.used,
    x.status === 'refunded' ? 'Refunded' : <Action kind="danger" label="Refund to wallet" run={() => ask('Reason for the refund', note => api(`/api/admin/subscriptions/${x.id}/refund`, 'POST', { note }))} done={s.reload} />,
  ])} />}</Load>
}

function Withdrawals() {
  const s = useLoad('/api/admin/withdrawals')
  return <Load s={s}>{rows => <Table empty="No withdrawal requests." head={['User', 'Amount', 'UPI', 'Payable from', 'Status', '']} rows={rows.map((w: any) => [
    w.username, rupees(w.amount_paise), <code className="font-mono">{w.upi_id}</code>, date(w.payable_at), `${w.status} ${w.utr}${w.suspended ? ' · provider suspended' : ''}`,
    w.status === 'held' && <span className="flex gap-2">
      {w.payable && <Action kind="primary" label="Mark paid" run={() => ask('Pay by UPI first, then enter the UTR', utr => api(`/api/admin/withdrawals/${w.id}/paid`, 'POST', { utr }))} done={s.reload} />}
      <Action kind="danger" label="Reject" run={() => ask('Reason', note => api(`/api/admin/withdrawals/${w.id}/reject`, 'POST', { note }))} done={s.reload} />
    </span>,
  ])} />}</Load>
}

function Reports() {
  const s = useLoad('/api/admin/reports')
  return <Load s={s}>{rows => <Table empty="No reports or messages." head={['Date', 'About', 'From', 'Message', '']} rows={rows.map((r: any) => [
    date(r.created_at), r.api ?? 'Contact form', r.email, <p className="max-w-md whitespace-pre-line">{r.reason}</p>,
    r.resolved ? 'Resolved' : <Action label="Resolve" run={() => api(`/api/admin/reports/${r.id}/resolve`, 'POST', {})} done={s.reload} />,
  ])} />}</Load>
}

function Audit() {
  const s = useLoad('/api/admin/audit')
  return <Load s={s}>{rows => <Table empty="No admin actions yet." head={['Time', 'Admin', 'Action', 'Target', 'Detail', 'IP']} rows={rows.map((a: any) => [dateTime(a.created_at), a.admin, a.action, a.target, a.detail, a.ip])} />}</Load>
}

export default function Admin() {
  const { tab = '' } = useParams()
  const { user } = useAuth()
  if (!user?.is_admin) return <Note bad>Admin access required.</Note>
  const views: Record<string, React.ReactNode> = { '': <Overview />, users: <Users />, apis: <Approvals />, orders: <Orders />, refunds: <Refunds />, withdrawals: <Withdrawals />, reports: <Reports />, audit: <Audit /> }
  return (
    <div className="space-y-6">
      <h1>Admin</h1>
      <Tabs base="/admin" tabs={[['', 'Overview'], ['users', 'Users'], ['apis', 'API approvals'], ['orders', 'Orders'], ['refunds', 'Refunds'], ['withdrawals', 'Withdrawals'], ['reports', 'Reports'], ['audit', 'Audit log']]} />
      {views[tab] ?? views['']}
    </div>
  )
}
