import '@fontsource/ibm-plex-sans/400.css'
import '@fontsource/ibm-plex-sans/500.css'
import '@fontsource/ibm-plex-sans/600.css'
import '@fontsource/ibm-plex-mono/400.css'
import '@fontsource/ibm-plex-mono/600.css'
import { StrictMode, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Link, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import './index.css'
import { AuthProvider, useAuth } from './lib/auth'
import Admin from './pages/Admin'
import ApiPage from './pages/ApiPage'
import { Forgot, Login, Signup } from './pages/Auth'
import { About, Aup, Contact, Docs, Privacy, Refund, Status, Terms } from './pages/Content'
import Dashboard from './pages/Dashboard'
import { Catalog, Home, Profile } from './pages/Public'
import Provider from './pages/Provider'
import { Layout } from './ui'

let theme: string | null = null
try { theme = localStorage.getItem('theme') } catch { /* private mode */ }
document.documentElement.dataset.theme = theme ?? (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')

function Private({ children }: { children: ReactNode }) {
  const { user, ready } = useAuth()
  const loc = useLocation()
  if (!ready) return <p role="status" className="text-muted">Loading…</p>
  return user ? children : <Navigate to="/login" replace state={{ from: loc.pathname }} />
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <Layout>
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/apis" element={<Catalog />} />
            <Route path="/apis/:provider/:slug" element={<ApiPage />} />
            <Route path="/providers/:username" element={<Profile />} />
            <Route path="/docs" element={<Docs />} />
            <Route path="/status" element={<Status />} />
            <Route path="/about" element={<About />} />
            <Route path="/contact" element={<Contact />} />
            <Route path="/terms" element={<Terms />} />
            <Route path="/privacy" element={<Privacy />} />
            <Route path="/refund" element={<Refund />} />
            <Route path="/acceptable-use" element={<Aup />} />
            <Route path="/signup" element={<Signup />} />
            <Route path="/login" element={<Login />} />
            <Route path="/forgot" element={<Forgot />} />
            <Route path="/dashboard/:tab?" element={<Private><Dashboard /></Private>} />
            <Route path="/provider/:tab?/:id?" element={<Private><Provider /></Private>} />
            <Route path="/admin/:tab?" element={<Private><Admin /></Private>} />
            <Route path="*" element={<div className="space-y-3"><h1>Page not found</h1><Link className="underline" to="/apis">Browse APIs</Link></div>} />
          </Routes>
        </Layout>
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
)
