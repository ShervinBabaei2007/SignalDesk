// Context for user preferences (layout, grouping, API token), saved in localStorage.
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { api, getToken, setToken, type Account } from '@/lib/api'

/** localStorage key for saved settings. */
const KEY = 'signaldesk-settings'

/** Settings values and their setters. */
interface SettingsValue {
  compact: boolean
  setCompact: (v: boolean) => void
  /** Group reports of the same event into one story card. */
  grouped: boolean
  setGrouped: (v: boolean) => void
  token: string
  saveToken: (v: string) => void
  /** The signed-in private account, or null for a guest/owner session. */
  account: Account | null
}

/** Context holding the settings value. */
const Ctx = createContext<SettingsValue | null>(null)

/** Read a saved boolean setting, falling back when it is missing, malformed or unreadable. */
function readSaved(key: string, fallback: boolean): boolean {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) ?? '{}')[key]
    return typeof v === 'boolean' ? v : fallback
  } catch {
    return fallback
  }
}

/** Persist one boolean setting while keeping the others already stored. */
function writeSaved(key: string, value: boolean) {
  try {
    const prev = JSON.parse(localStorage.getItem(KEY) ?? '{}')
    localStorage.setItem(KEY, JSON.stringify({ ...prev, [key]: value }))
  } catch {
    /* storage unavailable: the choice just won't persist */
  }
}

/** The starting compact setting, where `?compact=1` / `?compact=0` in the URL wins over the saved choice. */
function readCompact(): boolean {
  const q = new URLSearchParams(location.search)
  if (q.has('compact')) return q.get('compact') !== '0'
  return readSaved('compact', false)
}

/** Provides settings to the app. */
export function SettingsProvider({ children }: { children: ReactNode }) {
  const [compact, setCompactState] = useState(readCompact)
  const [token, setTokenState] = useState(getToken)
  const [grouped, setGroupedState] = useState(() => readSaved('grouped', true))
  const [account, setAccount] = useState<Account | null>(null)

  // Expose the density on <html> so the CSS can switch spacing.
  useEffect(() => {
    document.documentElement.dataset.compact = compact ? 'on' : 'off'
  }, [compact])

  /** Switch compact layout on or off and remember the choice. */
  const setCompact = useCallback((v: boolean) => {
    setCompactState(v)
    writeSaved('compact', v)
  }, [])

  /** Switch story grouping on or off and remember the choice. */
  const setGrouped = useCallback((v: boolean) => {
    setGroupedState(v)
    writeSaved('grouped', v)
  }, [])

  /** Store the API token (trimmed) and update the app with it. */
  const saveToken = useCallback((v: string) => {
    const trimmed = v.trim()
    setToken(trimmed)
    setTokenState(trimmed)
  }, [])

  // Ask the server who is signed in (token header or the HttpOnly Google session cookie).
  useEffect(() => {
    let alive = true
    void api.me()
      .then((res) => {
        if (!alive) return
        setAccount(res.user)
        if (!getToken() && res.token) saveToken(res.token)
      })
      .catch(() => {
        if (alive) setAccount(null)
      })
    return () => {
      alive = false
    }
  }, [token, saveToken])

  const value = useMemo(
    () => ({ compact, setCompact, grouped, setGrouped, token, saveToken, account }),
    [compact, setCompact, grouped, setGrouped, token, saveToken, account],
  )
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

/** Read settings; must be used inside SettingsProvider. */
export function useSettings(): SettingsValue {
  const v = useContext(Ctx)
  if (!v) throw new Error('useSettings must be used inside SettingsProvider')
  return v
}
