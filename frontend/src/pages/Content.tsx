import { useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { api, dateTime, useLoad } from '../lib/api'
import { Code, Field, Form, Load, Table, Turnstile } from '../ui'
import { GATEWAY_ERRORS, snippet } from './ApiPage'

const Page = ({ title, children }: { title: string; children: ReactNode }) => <article className="prose-docs max-w-3xl space-y-4"><h1>{title}</h1>{children}</article>
const Part = ({ h, children }: { h: string; children: ReactNode }) => <section><h2 className="mt-6 mb-1">{h}</h2>{children}</section>

export function Docs() {
  return (
    <Page title="Docs">
      <Part h="Calling an API">
        <p>Every API is at <code className="font-mono">https://anshapi.tech/gateway/{'{provider}/{api}/{path}'}</code>. Send your key in the <code className="font-mono">X-API-Key</code> header. One key works for every API you subscribe to.</p>
        <Code label="Python">{snippet('Python', 'GET', 'https://anshapi.tech/gateway/{provider}/{api}/{path}')}</Code>
        <p>The gateway forwards the query string, the body and the Accept, Accept-Language and Content-Type headers. Other headers are dropped. Request bodies are limited to 1 MB and responses to 5 MB.</p>
      </Part>
      <Part h="Errors">
        <Code label="Error shape">{'{"error": {"code": "quota_exceeded", "message": "Monthly quota used up."}}'}</Code>
        <Table empty="" head={['Status', 'Code', 'When']} rows={GATEWAY_ERRORS.map(e => [e[0], <code className="font-mono">{e[1]}</code>, e[2]])} />
        <p>If the provider rejects a request with a 4xx, you receive the same status with code upstream_rejected. The provider’s error text is not passed on.</p>
      </Part>
      <Part h="Limits and quota">
        <p>Your plan sets requests per 30 days and per minute. A 429 response includes Retry-After in seconds. Timeouts and provider 5xx responses do not use quota; 4xx responses do.</p>
      </Part>
      <Part h="Keys">
        <p>Create keys in your <Link className="underline" to="/dashboard/keys">dashboard</Link>. A key is shown once. Keep it on your server, rotate it if it leaks, and add an IP allowlist if your server has a fixed address.</p>
      </Part>
      <Part h="Publishing">
        <p>Import an OpenAPI file or fill in the form. Before review you must verify your domain, make one successful test call and add a plan. Verification is either a DNS TXT record at <code className="font-mono">_anshapi.yourhost</code> or a file at <code className="font-mono">/.well-known/anshapi-verify.txt</code>.</p>
        <p>Your server must use HTTPS on port 443 with a domain name. Give the gateway its own secret header and reject requests without it, so buyers cannot bypass billing.</p>
        <p>Do not put your domain or company name inside images, PDFs or compressed files you return. The gateway can rewrite text, not pictures, and it blocks binary files that contain your domain.</p>
      </Part>
    </Page>
  )
}

export function Status() {
  const s = useLoad('/api/status')
  return (
    <Page title="Status">
      <Load s={s}>{d => <>
        <p className="text-sm text-muted">Checked {dateTime(d.checked_at)}</p>
        <Table empty="" head={['Service', 'State']} rows={Object.entries(d.services).map(([k, v]) => [k.replace('_', ' '), v ? 'Working' : <strong className="text-danger">Down</strong>])} />
        <h2>APIs, last 30 days</h2>
        <Table empty="No APIs published yet." head={['API', 'Uptime', 'Median latency']} rows={d.apis.map((a: any) => [<Link className="underline" to={`/apis/${a.provider}/${a.slug}`}>{a.name}</Link>, a.stats ? `${a.stats.uptime}%` : 'No traffic', a.stats ? `${a.stats.p50} ms` : '–'])} />
      </>}</Load>
    </Page>
  )
}

export function About() {
  return (
    <Page title="About">
      <p>AnshAPI is a marketplace at anshapi.tech where developers sell HTTP APIs and other developers buy them. We run the gateway between the two: it checks the key, counts the request, forwards it and removes the provider’s address from the answer.</p>
      <p>Prices are in Indian rupees and wallet top-ups go through ShreePay.</p>
    </Page>
  )
}

export function Contact() {
  const [captcha, setCaptcha] = useState('')
  return (
    <Page title="Contact">
      <p>Use this form for billing problems, account help or policy complaints. Include your order ID if it is about a payment.</p>
      <Form className="max-w-md" submit="Send message" onSubmit={async (f, el) => { await api('/api/contact', 'POST', { email: f.get('email'), reason: f.get('reason'), captcha }); el.reset(); return 'Message sent.' }}>
        <Field label="Your email"><input name="email" type="email" required /></Field>
        <Field label="Message"><textarea name="reason" rows={6} required minLength={10} maxLength={2000} /></Field>
        <Turnstile onToken={setCaptcha} />
      </Form>
    </Page>
  )
}

export function Terms() {
  return (
    <Page title="Terms of service">
      <Part h="The service"><p>AnshAPI lists APIs published by independent providers and meters access to them. The provider, not AnshAPI, is responsible for what an API returns.</p></Part>
      <Part h="Accounts"><p>You must be at least 18, give accurate details and keep your password and keys private. You are responsible for calls made with your keys.</p></Part>
      <Part h="Payments"><p>Wallet money can be spent on plans on AnshAPI. Paid plans last 30 days and do not renew automatically. Unused requests do not carry over.</p></Part>
      <Part h="Providers"><p>You confirm that you own or may resell what you publish, and that it follows the <Link className="underline" to="/acceptable-use">acceptable use policy</Link>. AnshAPI keeps the commission shown on the home page. Earnings can be withdrawn 7 days after a sale. Earnings from refunded purchases are reversed. An API with paid subscribers stays online until their periods end.</p></Part>
      <Part h="Suspension"><p>We may suspend an account or API that breaks these terms, harms others or is used for fraud.</p></Part>
      <Part h="Liability"><p>The service is provided as is. To the extent the law allows, our liability is limited to what you paid us in the previous 30 days.</p></Part>
    </Page>
  )
}

export function Privacy() {
  return (
    <Page title="Privacy">
      <Part h="What we store"><p>Username, email, profile picture, a password hash, sign-in sessions with IP address and browser, wallet and order records, and a log of each API call with its endpoint, status, time taken and time of day.</p><p>We do not store request or response bodies, or query strings, in call logs. Our web server’s access log records the address path, without the query string, and your IP address for security.</p></Part>
      <Part h="Who receives it"><p>The API provider receives the request you send, not your key, IP address or email. Providers can see the usernames and usage of their subscribers. ShreePay processes payments. Cloudflare Turnstile checks sign-up and sign-in forms. Our email provider delivers codes.</p></Part>
      <Part h="Your choices"><p>Ask us through the <Link className="underline" to="/contact">contact form</Link> for a copy or deletion of your data. Financial records are kept as long as the law requires.</p></Part>
    </Page>
  )
}

export function Refund() {
  return (
    <Page title="Refund policy">
      <p>A plan purchase can be refunded to your wallet if the API did not work as described. Ask within 7 days through the <Link className="underline" to="/contact">contact form</Link> with the API name and the date.</p>
      <p>Cancelling a plan stops access and does not refund it automatically. Requests that failed because of the provider are not counted against you.</p>
      <p>Money in your wallet that you have not spent can be returned to your bank on request.</p>
      <p>If you paid but your wallet was not credited, send us the order ID. We check it with ShreePay.</p>
    </Page>
  )
}

export function Aup() {
  return (
    <Page title="Acceptable use">
      <p>These APIs are not allowed, and buyers may not use any API for these purposes:</p>
      <ul className="list-disc space-y-1 pl-5">
        <li>Exposing personal data without consent, including Aadhaar lookup, finding the owner of a phone number or vehicle, and family or address lookups.</li>
        <li>Fraud tools: OTP interception or bombing, card testing, fake payment proofs, phishing, account checkers.</li>
        <li>Spam: unsolicited bulk messaging by SMS, email, call or social media.</li>
        <li>Pirated content or ways around licensing.</li>
        <li>Malware, or attacks on any system.</li>
      </ul>
      <p>Every API page has a Report API button. We review reports and may suspend an API or account without notice.</p>
    </Page>
  )
}
