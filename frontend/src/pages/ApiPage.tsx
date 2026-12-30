import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, date, rupees, useLoad } from '../lib/api'
import { useAuth } from '../lib/auth'
import { Action, Button, Code, Field, Form, Load, Note, Stars, Table, Turnstile, styles } from '../ui'

const LANGS = ['cURL', 'Python', 'JavaScript', 'PHP'] as const
const samplePath = (p: string) => p.replace(/\{(\w+)\}/g, '<$1>')

export function snippet(lang: (typeof LANGS)[number], method: string, url: string) {
  if (lang === 'cURL') return `curl -X ${method} "${url}" \\\n  -H "X-API-Key: $ANSHAPI_KEY"`
  if (lang === 'Python') return `import os, requests\n\nr = requests.request(\n    "${method}",\n    "${url}",\n    headers={"X-API-Key": os.environ["ANSHAPI_KEY"]},\n    timeout=30,\n)\nr.raise_for_status()\nprint(r.json())`
  if (lang === 'JavaScript') return `// Run on your server. Never ship your key to a browser.\nconst res = await fetch("${url}", {\n  method: "${method}",\n  headers: { "X-API-Key": process.env.ANSHAPI_KEY },\n});\nif (!res.ok) throw new Error(\`HTTP \${res.status}\`);\nconsole.log(await res.json());`
  return `<?php\n$ch = curl_init("${url}");\ncurl_setopt_array($ch, [\n  CURLOPT_CUSTOMREQUEST => "${method}",\n  CURLOPT_RETURNTRANSFER => true,\n  CURLOPT_HTTPHEADER => ["X-API-Key: " . getenv("ANSHAPI_KEY")],\n]);\necho curl_exec($ch);`
}

export const GATEWAY_ERRORS: [number, string, string][] = [
  [401, 'invalid_key', 'Missing, wrong or revoked key'],
  [403, 'not_subscribed', 'No active plan for this API'],
  [403, 'subscription_expired', 'The 30-day period has ended'],
  [403, 'ip_not_allowed', 'Your IP is not on the key allowlist'],
  [404, 'unknown_endpoint', 'Method and path do not match an endpoint'],
  [429, 'rate_limited', 'Too fast. Wait for Retry-After seconds'],
  [429, 'quota_exceeded', 'Monthly quota used up'],
  [502, 'upstream_error', 'The provider failed. Not charged'],
]

function TryIt({ a, ep }: { a: any; ep: any }) {
  const [result, setResult] = useState<any>()
  const names: string[] = [...ep.path.matchAll(/\{(\w+)\}/g)].map(m => m[1])
  const query = ep.params.filter((p: any) => p.in === 'query')
  return (
    <div className="space-y-3 border border-line bg-surface p-4">
      <h3>Try it</h3>
      <p className="text-sm text-muted">Sends a real request on your subscription and counts against your quota.</p>
      <Form submit="Send request" onSubmit={async f => {
        const path = ep.path.replace(/\{(\w+)\}/g, (_: string, n: string) => encodeURIComponent(String(f.get(`p:${n}`))))
        const q = Object.fromEntries(query.map((p: any) => [p.name, String(f.get(`q:${p.name}`))]).filter(([, v]: string[]) => v))
        setResult(await api(`/api/try/${a.provider}/${a.slug}`, 'POST', { method: ep.method, path, query: q, body: String(f.get('body') ?? '') }))
      }}>
        {names.map(n => <Field key={n} label={`${n} (path)`}><input name={`p:${n}`} required /></Field>)}
        {query.map((p: any) => <Field key={p.name} label={`${p.name} (query)`}><input name={`q:${p.name}`} required={p.required} /></Field>)}
        {['POST', 'PUT', 'PATCH'].includes(ep.method) && <Field label="JSON body"><textarea name="body" rows={4} className="font-mono" defaultValue="{}" /></Field>}
      </Form>
      {result && <Code label={`HTTP ${result.status}`}>{pretty(result.body)}</Code>}
    </div>
  )
}

const pretty = (s: string) => { try { return JSON.stringify(JSON.parse(s), null, 2) } catch { return s } }

export default function ApiPage() {
  const { provider, slug } = useParams()
  const base = `/api/apis/${provider}/${slug}`
  const s = useLoad(base)
  const { user } = useAuth()
  const nav = useNavigate()
  const [index, setIndex] = useState(0)
  const [lang, setLang] = useState<(typeof LANGS)[number]>('cURL')
  const [reporting, setReporting] = useState(false)
  const [captcha, setCaptcha] = useState('')

  return (
    <Load s={s}>{a => {
      const ep = a.endpoints[Math.min(index, a.endpoints.length - 1)]
      return (
        <div className="space-y-10">
          <header className="space-y-3">
            <p className="text-sm text-muted">{a.category} · by <Link className="underline" to={`/providers/${a.provider}`}>{a.provider}</Link></p>
            <h1>{a.name}</h1>
            <p className="max-w-2xl">{a.summary}</p>
            <Code label="Base URL">{a.gateway_url}</Code>
            <dl className="flex flex-wrap gap-x-8 gap-y-2 text-sm">
              {a.stats ? <>
                <div><dt className="text-muted">Uptime, 30 days</dt><dd className="font-mono">{a.stats.uptime}%</dd></div>
                <div><dt className="text-muted">Median latency</dt><dd className="font-mono">{a.stats.p50} ms</dd></div>
                <div><dt className="text-muted">95th percentile</dt><dd className="font-mono">{a.stats.p95} ms</dd></div>
                <div><dt className="text-muted">Calls measured</dt><dd className="font-mono">{a.stats.calls}</dd></div>
              </> : <div className="text-muted">No traffic in the last 30 days, so there is no uptime or latency figure yet.</div>}
            </dl>
          </header>

          {a.description && <section className="space-y-2"><h2>Description</h2><p className="max-w-3xl whitespace-pre-line">{a.description}</p></section>}

          <section className="space-y-3">
            <h2>Plans</h2>
            {a.is_owner && <Note>This is your API. Manage it from the <Link className="underline" to="/provider">provider tab</Link>.</Note>}
            <Table empty="No plans are on sale." head={['Plan', 'Price', 'Requests per 30 days', 'Per minute', '']} rows={a.plans.map((p: any) => [
              p.name, p.price_paise ? rupees(p.price_paise) : 'Free', p.monthly_quota.toLocaleString('en-IN'), p.rate_per_min,
              a.is_owner ? '' : !user ? <Button onClick={() => nav('/login', { state: { from: location.pathname } })}>Sign in to subscribe</Button> :
                <Action kind="primary" done={s.reload}
                  label={a.subscription?.plan_id === p.id ? (p.price_paise ? 'Renew' : 'Current plan') : 'Subscribe'}
                  confirm={p.price_paise ? `Pay ${rupees(p.price_paise)} from your wallet for 30 days? ${a.subscription ? 'Your current plan ends now and unused quota is not carried over.' : ''}` : undefined}
                  run={() => api('/api/subscriptions', 'POST', { plan_id: p.id, request_id: crypto.randomUUID() })} />,
            ])} />
            {a.subscription && <p className="text-sm text-muted">You have used {a.subscription.used} of {a.subscription.quota} until {date(a.subscription.period_end)}.</p>}
          </section>

          <section className="grid gap-6 lg:grid-cols-[16rem_1fr]">
            <div>
              <h2 className="mb-3">Endpoints</h2>
              <ul className="border border-line">
                {a.endpoints.map((e: any, i: number) => (
                  <li key={e.method + e.path} className="border-b border-line last:border-0">
                    <button type="button" aria-current={i === index} onClick={() => setIndex(i)} className={`w-full cursor-pointer px-3 py-2 text-left font-mono text-xs break-all ${i === index ? 'bg-code font-semibold' : 'hover:bg-surface'}`}>
                      <span className="mr-2 text-accent">{e.method}</span>{e.path}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
            {ep && <div className="min-w-0 space-y-5" key={ep.method + ep.path}>
              <div><h3 className="font-mono break-all">{ep.method} {ep.path}</h3><p className="text-muted">{ep.summary}</p></div>
              <div className="space-y-2"><h3>Parameters</h3>
                <Table empty="This endpoint takes no parameters." head={['Name', 'In', 'Type', 'Required', 'Description']} rows={ep.params.map((p: any) => [<code className="font-mono">{p.name}</code>, p.in, p.type, p.required ? 'Yes' : 'No', p.description])} />
              </div>
              <div>
                <div role="group" aria-label="Language" className="mb-2 flex flex-wrap gap-2">{LANGS.map(l => <Button key={l} aria-pressed={l === lang} className={l === lang ? 'border-ink' : ''} onClick={() => setLang(l)}>{l}</Button>)}</div>
                <Code label={lang}>{snippet(lang, ep.method, a.gateway_url + samplePath(ep.path))}</Code>
              </div>
              {ep.sample_response ? <Code label="Sample response from the provider">{ep.sample_response}</Code> : <p className="text-sm text-muted">The provider has not added a sample response.</p>}
              <div className="space-y-2"><h3>Errors</h3>
                <Table empty="" head={['Status', 'Code', 'When']} rows={[...ep.errors.map((e: any) => [e.status, 'upstream_rejected', e.meaning]), ...GATEWAY_ERRORS.map(e => [e[0], <code className="font-mono">{e[1]}</code>, e[2]])]} />
              </div>
              {a.subscription ? <TryIt a={a} ep={ep} /> : <Note>{user ? 'Subscribe to a plan to use “Try it”.' : 'Sign in and subscribe to use “Try it”.'}</Note>}
            </div>}
          </section>

          {a.docs && <section className="space-y-2"><h2>Documentation</h2><p className="max-w-3xl whitespace-pre-wrap">{a.docs}</p></section>}

          <section className="space-y-3">
            <h2>Reviews</h2>
            <p className="text-sm text-muted">Only subscribers who have made a successful call can review.</p>
            {a.reviews.length === 0 && <p className="text-muted">No reviews yet.</p>}
            {a.reviews.map((r: any) => <article key={r.username} className="border-b border-line pb-3"><p className="text-sm"><Stars value={r.rating} /> · {r.username} · {date(r.created_at)}</p><p>{r.body}</p></article>)}
            {a.can_review && <Form className="max-w-md" submit="Save review" onSubmit={async f => { await api(`${base}/reviews`, 'POST', { rating: Number(f.get('rating')), body: f.get('body') }); s.reload(); return 'Review saved.' }}>
              <Field label="Rating"><select name="rating" defaultValue="5">{[5, 4, 3, 2, 1].map(n => <option key={n}>{n}</option>)}</select></Field>
              <Field label="Review"><textarea name="body" maxLength={1000} rows={3} /></Field>
            </Form>}
          </section>

          <section className="space-y-3">
            <h2>Changelog</h2>
            {a.changelog.length === 0 && <p className="text-muted">No entries yet.</p>}
            {a.changelog.map((c: any, i: number) => <div key={i} className="grid gap-1 border-b border-line pb-3 sm:grid-cols-[10rem_1fr]"><p className="font-mono text-sm">{c.version}<br /><span className="text-muted">{date(c.created_at)}</span></p><p className="whitespace-pre-line">{c.body}</p></div>)}
          </section>

          <section className="space-y-3 border-t border-line pt-6">
            {!reporting ? <button type="button" className={styles.danger} onClick={() => setReporting(true)}>Report API</button> :
              <Form className="max-w-md" submit="Send report" onSubmit={async (f, el) => { await api(`${base}/report`, 'POST', { email: f.get('email'), reason: f.get('reason'), captcha }); el.reset(); return 'Report sent. An admin will look at it.' }}>
                <Field label="Your email (optional)"><input name="email" type="email" /></Field>
                <Field label="What is wrong?"><textarea name="reason" required minLength={10} maxLength={2000} rows={4} /></Field>
                <Turnstile onToken={setCaptcha} />
              </Form>}
          </section>
        </div>
      )
    }}</Load>
  )
}
