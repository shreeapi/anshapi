import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { api, loadCsrf } from './api'

export type User = { id: number; username: string; email: string; avatar: string | null; bio: string; is_admin: boolean; totp_enabled: boolean }
const Ctx = createContext<{ user: User | null; ready: boolean; setUser: (u: User | null) => void }>(null!)
export const useAuth = () => useContext(Ctx)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [ready, setReady] = useState(false)
  useEffect(() => {
    loadCsrf().then(() => api('/api/auth/me')).then(d => setUser(d.user)).catch(() => {}).finally(() => setReady(true))
  }, [])
  return <Ctx.Provider value={{ user, ready, setUser }}>{children}</Ctx.Provider>
}
