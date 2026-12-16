// Landing route after Google OAuth: exchanges the HttpOnly cookie session for the stored token, then opens the workspace.
import { useEffect } from 'react'
import { Loader2 } from 'lucide-react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { useSettings } from '@/hooks/useSettings'
import { api, setToken } from '@/lib/api'
import { markEntered } from '@/lib/entry'
import { navigateAbsolute } from '@/lib/nav'

/** Completes a Google sign-in and sends the browser to the private workspace. */
export function AuthComplete() {
  const { saveToken } = useSettings()
  const navigate = useNavigate()

  useEffect(() => {
    let alive = true
    // Clear any old guest token so the new session cookie is what /api/auth/me reads.
    setToken('')
    saveToken('')
    void api.me()
      .then((res) => {
        if (!alive) return
        saveToken(res.token)
        markEntered()
        toast.success(`Welcome, ${res.user.name || res.user.email}`)
        navigateAbsolute('/workspace')
      })
      .catch(() => {
        if (!alive) return
        toast.error('Google sign-in could not be completed. Please try again.')
        navigate('/welcome', { replace: true })
      })
    return () => {
      alive = false
    }
  }, [navigate, saveToken])

  return (
    <div className="grid min-h-dvh place-items-center text-sm text-muted-foreground">
      <span className="flex items-center gap-2">
        <Loader2 className="size-4 animate-spin" aria-hidden /> Finishing sign-in…
      </span>
    </div>
  )
}
