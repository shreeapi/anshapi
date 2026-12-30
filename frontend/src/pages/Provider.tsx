import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, date, rupees, useLoad } from '../lib/api'
import { Action, Button, Code, Field, Form, Load, Note, Table, Tabs, styles } from '../ui'
import { Stat } from './Dashboard'

const CATEGORIES = ['AI and ML', 'Data', 'Developer tools', 'Finance', 'Location', 'Media', 'Messaging', 'Text and language', 'Utilities', 'Weather']

// Compact line formats keep the endpoint editor usable on a phone.
const paramsText = (p: any[]) => p.map(x => [x.name, x.in, x.type, x.required ? 'required' : 'optional', x.description].join(' | ')).join('\n')
const parseParams = (t: string) => t.split('\n').filter(l => l.trim()).map(l => {
  const [name, where = 'query', type = 'string', req = 'optional', ...d] = l.split('|').map(s => s.trim())
  return { name, in: where, type, required: req === 'required', description: d.join(' | ') }
})
const errorsText = (e: any[]) => e.map(x => `${x.status} ${x.meaning}`).join('\n')
const parseErrors = (t: string) => t.split('\n').filter(l => l.trim()).map(l => ({ status: parseInt(l), meaning: l.trim().replace(/^\d+\s*/, '') }))
const toDraft = (e: any) => ({ key: crypto.randomUUID(), method: e.method, path: e.path, summary: e.summary, params: paramsText(e.params), sample_response: e.sample_response, errors: errorsText(e.errors) })
const blank = () => ({ key: crypto.randomUUID(), method: 'GET', path: '/', summary: '', params: '', sample_response: '', errors: '' })

function ApiForm({ initial, onSaved }: { initial?: any; onSaved: (a: any) => void }) {
  const [seed, setSeed] = useState<any>(initial ?? {})
  const [version, setVersion] = useState(0)
  const [endpoints, setEndpoints] = useState(initial ? initial.endpoints.map(toDraft) : [blank()])
  const edit = (i: number, k: string, v: string) => setEndpoints(endpoints.map((e: any, j: number) => j === i ? { ...e, [k]: v } : e))

  return (
    <div className="space-y-6">
      <details className="border border-line p-3">
        <summary className="cursor-pointer font-medium">Import from OpenAPI</summary>
        <Form className="mt-3" submit="Fill the form" onSubmit={async f => {
          const file = f.get('file') as File
          const spec = file.size ? await file.text() : String(f.get('spec'))
          const d = await api('/api/provider/import', 'POST', { spec })
          setSeed({ ...seed, name: d.name, description: d.description, base_url: d.base_url })
          if (d.endpoints.length) setEndpoints(d.endpoints.map(toDraft))
          setVersion(v => v + 1)
          return `Imported ${d.endpoints.length} endpoints. Review them and save.`
        }}>
          <Field label="JSON or YAML file"><input type="file" name="file" accept=".json,.yaml,.yml" /></Field>
          <Field label="Or paste the document"><textarea name="spec" rows={5} className="font-mono" /></Field>
        </Form>
      </details>

      <Form key={version} submit={initial ? 'Save changes' : 'Save draft'} onSubmit={async f => {
        const lines = String(f.get('secret_headers')).split('\n').filter(l => l.trim())
        const secret_headers = lines.length ? Object.fromEntries(lines.map(l => [l.slice(0, l.indexOf(':')).trim(), l.slice(l.indexOf(':') + 1).trim()])) : initial ? null : {}
        const body = {
          ...Object.fromEntries(['name', 'slug', 'category', 'summary', 'description', 'docs', 'base_url'].map(k => [k, String(f.get(k))])),
          secret_headers,
          endpoints: endpoints.map((e: any) => ({ method: e.method, path: e.path, summary: e.summary, sample_response: e.sample_response, params: parseParams(e.params), errors: parseErrors(e.errors) })),
        }
        onSaved(await api(initial ? `/api/provider/apis/${initial.id}` : '/api/provider/apis', initial ? 'PUT' : 'POST', body))
        return 'Saved.'
      }}>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name"><input name="name" required minLength={3} maxLength={80} defaultValue={seed.name} /></Field>
          <Field label="Slug" hint="Lowercase letters, digits and dashes. Part of the public URL."><input name="slug" required pattern="[a-z0-9][a-z0-9\-]{1,49}" defaultValue={seed.slug} /></Field>
          <Field label="Category"><select name="category" defaultValue={seed.category ?? 'Data'}>{CATEGORIES.map(c => <option key={c}>{c}</option>)}</select></Field>
          <Field label="Base URL (private)" hint="HTTPS. Buyers never see it."><input name="base_url" type="url" required placeholder="https://api.example.com/v1" defaultValue={seed.base_url} /></Field>
        </div>
        <Field label="One-line summary"><input name="summary" required minLength={10} maxLength={200} defaultValue={seed.summary} /></Field>
        <Field label="Description"><textarea name="description" rows={4} maxLength={5000} defaultValue={seed.description} /></Field>
        <Field label="Documentation"><textarea name="docs" rows={5} maxLength={20000} defaultValue={seed.docs} /></Field>
        <Field label="Secret headers (private)" hint={initial?.secret_header_names.length ? `Stored: ${initial.secret_header_names.join(', ')}. Leave empty to keep them.` : 'One per line, as Name: value. Encrypted at rest.'}>
          <textarea name="secret_headers" rows={3} className="font-mono" autoComplete="off" spellCheck={false} />
        </Field>
        <h3>Endpoints</h3>
        {endpoints.map((e: any, i: number) => (
          <fieldset key={e.key} className="space-y-3 border border-line p-3">
            <legend className="px-1 font-mono text-sm">{e.method} {e.path}</legend>
            <div className="grid gap-3 sm:grid-cols-[8rem_1fr]">
              <Field label="Method"><select value={e.method} onChange={x => edit(i, 'method', x.target.value)}>{['GET', 'POST', 'PUT', 'PATCH', 'DELETE'].map(m => <option key={m}>{m}</option>)}</select></Field>
              <Field label="Path"><input className="font-mono" value={e.path} onChange={x => edit(i, 'path', x.target.value)} required /></Field>
            </div>
            <Field label="Summary"><input value={e.summary} onChange={x => edit(i, 'summary', x.target.value)} maxLength={200} /></Field>
            <Field label="Parameters" hint="name | query, path or body | type | required or optional | description"><textarea rows={3} className="font-mono" value={e.params} onChange={x => edit(i, 'params', x.target.value)} /></Field>
            <Field label="Sample response"><textarea rows={4} className="font-mono" value={e.sample_response} onChange={x => edit(i, 'sample_response', x.target.value)} maxLength={5000} /></Field>
            <Field label="Errors" hint="One per line: 404 Not found"><textarea rows={2} value={e.errors} onChange={x => edit(i, 'errors', x.target.value)} /></Field>
            {endpoints.length > 1 && <Button kind="danger" onClick={() => setEndpoints(endpoints.filter((_: any, j: number) => j !== i))}>Remove endpoint</Button>}
          </fieldset>
        ))}
        <Button onClick={() => setEndpoints([...endpoints, blank()])}>Add endpoint</Button>
      </Form>
    </div>
  )
}

function Plans({ a, done }: { a: any; done: () => void }) {
  const [plans, setPlans] = useState<any[]>(a.plans.length ? a.plans.map((p: any) => ({ ...p, price: p.price_paise / 100 })) : [{ name: 'Free', price: 0, monthly_quota: 100, rate_per_min: 10 }])
  const edit = (i: number, k: string, v: string) => setPlans(plans.map((p, j) => j === i ? { ...p, [k]: v } : p))
  return (
    <Form submit="Save plans" onSubmit={async () => {
      await api(`/api/provider/apis/${a.id}/plans`, 'PUT', { plans: plans.map(p => ({ name: p.name, price_paise: Math.round(Number(p.price) * 100), monthly_quota: Number(p.monthly_quota), rate_per_min: Number(p.rate_per_min) })) })
      done(); return 'Saved. Existing subscribers keep the plan they bought.'
    }}>
      {plans.map((p, i) => (
        <div key={i} className="grid grid-cols-2 items-end gap-3 sm:grid-cols-5">
          <Field label="Name"><input value={p.name} required onChange={e => edit(i, 'name', e.target.value)} /></Field>
          <Field label="₹ per 30 days"><input type="number" min={0} step="0.01" value={p.price} required onChange={e => edit(i, 'price', e.target.value)} /></Field>
          <Field label="Requests"><input type="number" min={1} value={p.monthly_quota} required onChange={e => edit(i, 'monthly_quota', e.target.value)} /></Field>
          <Field label="Per minute"><input type="number" min={1} max={3000} value={p.rate_per_min} required onChange={e => edit(i, 'rate_per_min', e.target.value)} /></Field>
          <Button kind="danger" disabled={plans.length === 1} onClick={() => setPlans(plans.filter((_, j) => j !== i))}>Remove</Button>
        </div>
      ))}
      {plans.length < 5 && <Button onClick={() => setPlans([...plans, { name: '', price: 199, monthly_quota: 10000, rate_per_min: 60 }])}>Add plan</Button>}
    </Form>
  )
}

const Step = ({ n, title, ok, children }: { n: number; title: string; ok?: boolean; children: React.ReactNode }) => (
  <section className="space-y-3 border-t border-line pt-6"><h2><span className="font-mono text-accent">{n}.</span> {title} {ok && <span className="text-sm font-normal text-muted">(done)</span>}</h2>{children}</section>
)

function Editor({ id }: { id: string }) {
  const s = useLoad('/api/provider/apis')
  const nav = useNavigate()
  const [test, setTest] = useState<any>()
  if (id === 'new') return <ApiForm onSaved={a => nav(`/provider/apis/${a.id}`)} />
  return (
    <Load s={s}>{rows => {
      const a = rows.find((x: any) => String(x.id) === id)
      if (!a) return <Note bad>API not found.</Note>
      const base = `/api/provider/apis/${a.id}`
      return (
        <div className="space-y-8">
          <div><h2>{a.name}</h2><p className="text-sm">Status: <strong>{a.status}</strong>{a.review_note && ` · ${a.review_note}`}</p></div>
          <Step n={1} title="Details"><ApiForm key={a.id} initial={a} onSaved={s.reload} /></Step>
          <Step n={2} title="Prove you own the domain" ok={a.verified}>
            <p>Use either method, then check.</p>
            <Code label={`DNS TXT record on ${a.verification.txt_name}`}>{a.verification.value}</Code>
            <Code label={`Or serve this text at ${a.verification.file_url}`}>{a.verification.value}</Code>
            <div className="flex gap-2">
              <Action label="Check DNS record" run={() => api(`${base}/verify`, 'POST', { method: 'dns' })} done={s.reload} />
              <Action label="Check file" run={() => api(`${base}/verify`, 'POST', { method: 'file' })} done={s.reload} />
            </div>
          </Step>
          <Step n={3} title="Plans" ok={a.plans.length > 0}><Plans key={a.plans.map((p: any) => p.id).join()} a={a} done={s.reload} /></Step>
          <Step n={4} title="Test call" ok={a.tested}>
            <Form className="max-w-xl" submit="Send test request" onSubmit={async f => {
              const [method] = String(f.get('endpoint')).split(' ')
              setTest(await api(`${base}/test`, 'POST', { method, path: f.get('path'), query: Object.fromEntries(new URLSearchParams(String(f.get('query')))), body: f.get('body') }))
              s.reload()
            }}>
              <Field label="Endpoint"><select name="endpoint">{a.endpoints.map((e: any) => <option key={e.method + e.path}>{e.method} {e.path}</option>)}</select></Field>
              <Field label="Actual path" hint="Replace {id} and similar with real values."><input name="path" className="font-mono" required defaultValue={a.endpoints[0]?.path} /></Field>
              <Field label="Query string"><input name="query" className="font-mono" placeholder="lang=en" /></Field>
              <Field label="Body"><textarea name="body" rows={3} className="font-mono" /></Field>
            </Form>
            {test && <Code label={test.status ? `HTTP ${test.status}, as a buyer would see it` : 'Request failed'}>{test.body}</Code>}
          </Step>
          <Step n={5} title="Review" ok={a.status === 'approved'}>
            {['draft', 'rejected'].includes(a.status)
              ? <Action kind="primary" label="Submit for review" run={() => api(`${base}/submit`, 'POST')} done={s.reload} />
              : <p className="text-muted">{a.status === 'pending' ? 'Waiting for an admin.' : a.status === 'approved' ? 'Live in the catalog.' : 'Suspended. Contact support.'}</p>}
          </Step>
          <Step n={6} title="Changelog">
            <Form className="max-w-xl" submit="Add entry" onSubmit={async (f, el) => { await api(`${base}/changelog`, 'POST', { version: f.get('version'), body: f.get('body') }); el.reset(); return 'Added.' }}>
              <Field label="Version"><input name="version" required maxLength={30} /></Field>
              <Field label="What changed"><textarea name="body" rows={3} required minLength={3} /></Field>
            </Form>
          </Step>
          <Action kind="danger" label={a.plans.length ? 'Unpublish' : 'Delete draft'} confirm="Are you sure? If anyone has paid, this only stops new sales." run={async () => { const d = await api(base, 'DELETE'); if (d.message) window.alert(d.message) }} done={() => nav('/provider')} />
        </div>
      )
    }}</Load>
  )
}

function MyApis() {
  const s = useLoad('/api/provider/apis')
  return (
    <div className="space-y-4">
      <Link className={styles.primary} to="/provider/apis/new">Publish an API</Link>
      <Load s={s}>{rows => <Table empty="You have not added an API." head={['API', 'Status', 'Note', '']} rows={rows.map((a: any) => [a.name, a.status, a.review_note, <Link className="underline" to={`/provider/apis/${a.id}`}>Edit</Link>])} />}</Load>
    </div>
  )
}

function Subscribers() {
  const s = useLoad('/api/provider/subscribers')
  return <Load s={s}>{rows => <Table empty="No subscribers yet." head={['User', 'API', 'Plan', 'Used', 'Ends']} rows={rows.map((x: any) => [x.username, x.api, x.plan, `${x.used} / ${x.quota}`, date(x.period_end)])} />}</Load>
}

function Earnings() {
  const s = useLoad('/api/me/earnings')
  return (
    <Load s={s}>{d => (
      <div className="space-y-8">
        <dl className="flex gap-8"><Stat label="Available" value={rupees(d.available_paise)} /><Stat label="In 7-day refund window" value={rupees(d.pending_paise)} /><Stat label="Commission" value={`${d.commission_bps / 100}%`} /></dl>
        <Form className="max-w-md" submit="Request withdrawal" onSubmit={async (f, el) => {
          await api('/api/me/withdrawals', 'POST', { amount_paise: Math.round(Number(f.get('amount')) * 100), upi_id: f.get('upi'), password: f.get('password') })
          el.reset(); s.reload(); return 'Requested. It is paid after the 7-day hold.'
        }}>
          <Field label="Amount (₹)" hint={`Minimum ${rupees(d.min_withdrawal_paise)}`}><input name="amount" type="number" step="0.01" min={d.min_withdrawal_paise / 100} required /></Field>
          <Field label="UPI ID"><input name="upi" required placeholder="name@bank" /></Field>
          <Field label="Your password"><input name="password" type="password" required /></Field>
        </Form>
        <div className="space-y-2"><h2>Withdrawals</h2><Table empty="None yet." head={['Requested', 'Amount', 'UPI', 'Status', 'Payable from', 'Reference']} rows={d.withdrawals.map((w: any) => [date(w.created_at), rupees(w.amount_paise), w.upi_id, w.status, date(w.payable_at), w.utr || w.note])} /></div>
        <div className="space-y-2"><h2>Earnings statement</h2><Table empty="No earnings yet." head={['Date', 'Description', 'Amount']} rows={d.entries.map((e: any) => [date(e.created_at), e.memo, <span className="font-mono">{rupees(e.amount_paise)}</span>])} /></div>
      </div>
    )}</Load>
  )
}

export default function Provider() {
  const { tab = '', id } = useParams()
  return (
    <div className="space-y-6">
      <h1>Provider</h1>
      <Tabs base="/provider" tabs={[['', 'My APIs'], ['subscribers', 'Subscribers'], ['earnings', 'Earnings and withdrawals']]} />
      {tab === 'apis' && id ? <Editor key={id} id={id} /> : tab === 'subscribers' ? <Subscribers /> : tab === 'earnings' ? <Earnings /> : <MyApis />}
    </div>
  )
}
