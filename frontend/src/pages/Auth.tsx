import { useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { Action, Field, Form, Note, Turnstile } from '../ui'

const Shell = ({ title, children }: { title: string; children: React.ReactNode }) => <div className="max-w-sm space-y-6"><h1>{title}</h1>{children}</div>

function VerifyEmail({ email }: { email: string }) {
  const { setUser } = useAuth()
  const nav = useNavigate()
  return (
    <Shell title="Check your email">
      <Form submit="Verify email" onSubmit={async f => { const d = await api('/api/auth/verify-email', 'POST', { email, code: f.get('code') }); setUser(d.user); nav('/dashboard') }}>
        <Field label="6-digit code" hint={`Sent to ${email}. It expires in 10 minutes.`}><input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="\d{6}" required /></Field>
      </Form>
      <Action label="Send a new code" run={() => api('/api/auth/resend', 'POST', { email })} />
    </Shell>
  )
}

export function Signup() {
  const [email, setEmail] = useState('')
  const [captcha, setCaptcha] = useState('')
  if (email) return <VerifyEmail email={email} />
  return (
    <Shell title="Create account">
      <Form submit="Create account" onSubmit={async f => {
        const file = f.get('avatar') as File
        if (file.size > 2 * 1024 * 1024) throw new Error('Profile picture must be 2 MB or smaller.')
        f.set('captcha', captcha)
        setEmail((await api('/api/auth/signup', 'POST', f)).email)
      }}>
        <Field label="Username" hint="3–30 characters. It appears in your API URLs."><input name="username" required pattern="[A-Za-z][A-Za-z0-9_\-]{2,29}" autoComplete="username" /></Field>
        <Field label="Gmail address"><input name="email" type="email" required autoComplete="email" /></Field>
        <Field label="Password" hint="At least 10 characters."><input name="password" type="password" required minLength={10} maxLength={128} autoComplete="new-password" /></Field>
        <Field label="Profile picture" hint="JPG, PNG or WebP, up to 2 MB."><input name="avatar" type="file" accept="image/jpeg,image/png,image/webp" required /></Field>
        <Turnstile onToken={setCaptcha} />
      </Form>
      <p className="text-sm text-muted">By creating an account you agree to the <Link className="underline" to="/terms">terms</Link> and <Link className="underline" to="/acceptable-use">acceptable use policy</Link>.</p>
    </Shell>
  )
}

export function Login() {
  const { setUser } = useAuth()
  const nav = useNavigate()
  const from = (useLocation().state as any)?.from ?? '/dashboard'
  const [captcha, setCaptcha] = useState('')
  const [totp, setTotp] = useState(false)
  const [verify, setVerify] = useState('')
  if (verify) return <VerifyEmail email={verify} />
  return (
    <Shell title="Sign in">
      <Form submit="Sign in" onSubmit={async f => {
        const d = await api('/api/auth/login', 'POST', { login: f.get('login'), password: f.get('password'), totp: f.get('totp') ?? '', captcha })
        if (d.totp_required) return setTotp(true)
        if (d.verify_email) return setVerify(d.verify_email)
        setUser(d.user); nav(from)
      }}>
        <Field label="Username or email"><input name="login" required autoComplete="username" /></Field>
        <Field label="Password"><input name="password" type="password" required autoComplete="current-password" /></Field>
        {totp && <Field label="Authenticator code"><input name="totp" inputMode="numeric" autoComplete="one-time-code" required autoFocus /></Field>}
        <Turnstile onToken={setCaptcha} />
      </Form>
      <p className="text-sm"><Link className="underline" to="/forgot">Forgot password?</Link> · <Link className="underline" to="/signup">Create account</Link></p>
    </Shell>
  )
}

export function Forgot() {
  const [email, setEmail] = useState('')
  const [captcha, setCaptcha] = useState('')
  const [done, setDone] = useState(false)
  if (done) return <Shell title="Password changed"><Note>All sessions were signed out. <Link className="underline" to="/login">Sign in</Link> with your new password.</Note></Shell>
  return (
    <Shell title="Reset password">
      {!email ? (
        <Form key="ask" submit="Email me a code" onSubmit={async f => { const e = String(f.get('email')); await api('/api/auth/forgot', 'POST', { email: e, captcha }); setEmail(e) }}>
          <Field label="Email"><input name="email" type="email" required /></Field>
          <Turnstile onToken={setCaptcha} />
        </Form>
      ) : (
        <Form key="set" submit="Set new password" onSubmit={async f => { await api('/api/auth/reset', 'POST', { email, code: f.get('code'), password: f.get('password') }); setDone(true) }}>
          <Note>If an account exists for {email}, a code is on its way.</Note>
          <Field label="6-digit code"><input name="code" inputMode="numeric" required /></Field>
          <Field label="New password"><input name="password" type="password" minLength={10} required autoComplete="new-password" /></Field>
        </Form>
      )}
    </Shell>
  )
}
