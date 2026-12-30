import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { date, rupees, useLoad } from '../lib/api'
import { Avatar, Button, Code, Load, Stars, styles } from '../ui'

export function ApiList({ items, empty }: { items: any[]; empty: string }) {
  if (!items.length) return <p className="border border-dashed border-line p-5 text-muted">{empty}</p>
  return (
    <ul className="border-t border-line">
      {items.map(a => (
        <li key={`${a.provider}/${a.slug}`} className="border-b border-line">
          <Link to={`/apis/${a.provider}/${a.slug}`} className="grid gap-1 py-4 hover:bg-surface sm:grid-cols-[1fr_10rem_8rem] sm:items-baseline sm:gap-4">
            <span>
              <span className="font-semibold text-accent">{a.name}</span> <span className="font-mono text-xs text-muted">{a.provider}/{a.slug}</span>
              <span className="block text-sm text-muted">{a.summary}</span>
            </span>
            <span className="text-sm text-muted">{a.category}<br />{a.rating ? <><Stars value={a.rating} /> ({a.reviews})</> : 'No reviews yet'}</span>
            <span className="text-sm sm:text-right">{a.min_price_paise === 0 ? 'Free plan' : a.min_price_paise ? `From ${rupees(a.min_price_paise)}/mo` : ''}</span>
          </Link>
        </li>
      ))}
    </ul>
  )
}

function Search({ initial = '' }: { initial?: string }) {
  const nav = useNavigate()
  return (
    <form role="search" className="flex max-w-xl gap-2" onSubmit={e => { e.preventDefault(); nav(`/apis?q=${encodeURIComponent(String(new FormData(e.currentTarget).get('q')))}`) }}>
      <input name="q" type="search" defaultValue={initial} aria-label="Search APIs" placeholder="Search APIs, e.g. currency rates" />
      <button className={styles.primary}>Search</button>
    </form>
  )
}

const CURL = `curl "https://anshapi.tech/gateway/{provider}/{api}/{path}" \\
  -H "X-API-Key: ansh_your_key"`
const LIMITED = `HTTP/1.1 429 Too Many Requests
Retry-After: 42
Content-Type: application/json

{"error":{"code":"rate_limited",
          "message":"Too many requests."}}`

function Section({ id, title, children }: { id?: string; title: string; children: React.ReactNode }) {
  return (
    <section id={id} className="grid gap-4 border-t border-line py-10 md:grid-cols-[14rem_1fr]">
      <h2>{title}</h2>
      <div className="min-w-0 space-y-4">{children}</div>
    </section>
  )
}

function Steps({ items }: { items: [string, string][] }) {
  return (
    <ol className="space-y-3">
      {items.map(([t, d], i) => (
        <li key={t} className="grid grid-cols-[2rem_1fr]"><span className="font-mono text-accent">{i + 1}.</span><span><strong className="font-semibold">{t}.</strong> <span className="text-muted">{d}</span></span></li>
      ))}
    </ol>
  )
}

export function Home() {
  const s = useLoad('/api/home')
  const fee = s.data ? `${s.data.commission_bps / 100}%` : 'a commission'
  const min = s.data ? rupees(s.data.withdraw_min_paise) : 'the minimum'
  const faq: [string, string][] = [
    ['Do buyers ever see the provider’s server?', 'No. Requests go to anshapi.tech. The gateway rewrites URLs in responses and drops identifying headers.'],
    ['Am I charged when an API fails?', 'A timeout, connection failure or 5xx from the provider does not use your quota.'],
    ['How do I pay?', 'Add money to your wallet through ShreePay, then buy a plan from the balance.'],
    ['Do plans renew by themselves?', 'No. A paid plan lasts 30 days. Nothing is charged until you buy again.'],
    ['Can I publish an API I do not host?', 'No. You must prove you control the domain with a DNS record or a file on the server.'],
  ]
  return (
    <>
      <div className="grid gap-8 pb-10 lg:grid-cols-[1.1fr_1fr]">
        <div className="space-y-5">
          <h1>Buy an API. Call it with one key. Or sell your own.</h1>
          <p className="max-w-lg text-muted">AnshAPI is a marketplace for HTTP APIs, priced in rupees. Buyers call every API through the same address and header. Providers get metering, rate limits and billing without exposing their servers.</p>
          <Search />
          <p className="text-sm"><Link className="underline" to="/apis">Browse all APIs</Link> or <Link className="underline" to="/docs">read the docs</Link>.</p>
        </div>
        <div className="min-w-0 space-y-3">
          <Code label="Every API is called like this">{CURL}</Code>
          <Code label="What you get when you go over your limit">{LIMITED}</Code>
        </div>
      </div>
      <Load s={s}>{d => <>
        <Section title="Categories">
          <ul className="grid border-t border-l border-line sm:grid-cols-2 lg:grid-cols-3">
            {d.categories.map((c: any) => (
              <li key={c.name} className="border-r border-b border-line">
                <Link className="flex justify-between px-3 py-2.5 hover:bg-surface" to={`/apis?category=${encodeURIComponent(c.name)}`}><span>{c.name}</span><span className="font-mono text-sm text-muted">{c.count}</span></Link>
              </li>
            ))}
          </ul>
        </Section>
        <Section title="Trending this week"><ApiList items={d.trending} empty="No calls in the last 7 days yet." /></Section>
        <Section title="Newly published"><ApiList items={d.newest} empty="No APIs have been published yet. Yours can be the first." /></Section>
      </>}</Load>
      <Section id="buy" title="How to buy">
        <Steps items={[['Create an account', 'Sign up with a Gmail address and confirm the code we email you.'], ['Add money', 'Top up your wallet through ShreePay.'], ['Pick a plan', 'Each plan states its monthly quota and per-minute limit.'], ['Create a key', 'It is shown once. Send it as X-API-Key.']]} />
      </Section>
      <Section id="sell" title="How to sell">
        <Steps items={[['Describe the API', 'Fill in the form or import an OpenAPI file.'], ['Prove the domain is yours', 'Add a DNS TXT record or upload a small text file.'], ['Make a test call', 'The gateway calls your server with your secret headers.'], ['Submit for review', 'An admin checks it against the acceptable use policy.']]} />
      </Section>
      <Section title="Pricing and commission">
        <p>Buyers pay the plan price shown on each API page. AnshAPI keeps {fee} of each paid plan and the provider receives the rest. There is no listing fee.</p>
        <p className="text-muted">Each sale can be withdrawn 7 days after it is made. Withdrawals start at {min}, are held for 7 days and are paid by UPI by an admin.</p>
      </Section>
      <Section title="Security">
        <ul className="list-disc space-y-1 pl-5 text-muted">
          <li>API keys are stored as hashes. You can rotate them and restrict them to your IP addresses.</li>
          <li>Provider secrets are encrypted in the database.</li>
          <li>The gateway only connects to public HTTPS servers and checks DNS again on every call.</li>
          <li>Passwords use Argon2id. Two-factor sign-in is available.</li>
        </ul>
      </Section>
      <Section title="FAQ">
        {faq.map(([q, a]) => <details key={q} className="border-b border-line pb-3"><summary className="cursor-pointer font-medium">{q}</summary><p className="mt-2 text-muted">{a}</p></details>)}
      </Section>
    </>
  )
}

export function Catalog() {
  const [params, setParams] = useSearchParams()
  const s = useLoad(`/api/apis?${params}`)
  const set = (k: string, v: string) => { const p = new URLSearchParams(params); v ? p.set(k, v) : p.delete(k); if (k !== 'page') p.delete('page'); setParams(p) }
  const select = (key: string, label: string, options: [string, string][]) => (
    <label className="block text-sm"><span className="mb-1 block font-medium">{label}</span>
      <select value={params.get(key) ?? ''} onChange={e => set(key, e.target.value)}>{options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
    </label>
  )
  const page = Number(params.get('page') ?? 1)
  return (
    <div className="space-y-6">
      <h1>APIs</h1>
      <Search key={params.get('q') ?? ''} initial={params.get('q') ?? ''} />
      <div className="grid gap-6 md:grid-cols-[14rem_1fr]">
        <aside className="grid grid-cols-2 content-start gap-3 md:grid-cols-1">
          {select('category', 'Category', [['', 'All'], ...((s.data?.categories ?? []) as string[]).map(c => [c, c] as [string, string])])}
          {select('max_price', 'Starting price', [['', 'Any'], ['0', 'Has a free plan'], ['19900', 'Up to ₹199'], ['99900', 'Up to ₹999']])}
          {select('min_rating', 'Rating', [['', 'Any'], ['4', '4 and up'], ['3', '3 and up']])}
          {select('sort', 'Sort by', [['', 'Trending'], ['newest', 'Newest'], ['rating', 'Rating'], ['price', 'Lowest price']])}
        </aside>
        <Load s={s}>{d => (
          <div className="space-y-4">
            <p className="text-sm text-muted">{d.total} {d.total === 1 ? 'API' : 'APIs'}</p>
            <ApiList items={d.items} empty="Nothing matches. Try fewer filters." />
            {d.total > 24 && <div className="flex gap-2"><Button disabled={page <= 1} onClick={() => set('page', String(page - 1))}>Previous</Button><Button disabled={page * 24 >= d.total} onClick={() => set('page', String(page + 1))}>Next</Button></div>}
          </div>
        )}</Load>
      </div>
    </div>
  )
}

export function Profile() {
  const { username } = useParams()
  const s = useLoad(`/api/providers/${username}`)
  return (
    <Load s={s}>{d => (
      <div className="space-y-6">
        <div className="flex items-center gap-4"><Avatar name={d.avatar} size={72} /><div><h1>{d.username}</h1><p className="text-sm text-muted">Joined {date(d.joined)}</p></div></div>
        {d.bio && <p className="max-w-2xl">{d.bio}</p>}
        <h2>APIs</h2>
        <ApiList items={d.apis} empty="This person has not published an API." />
      </div>
    )}</Load>
  )
}
