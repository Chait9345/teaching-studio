
import { useEffect, useState } from 'react'
import { useAuth } from '../context/useAuth'
import { apiRequest } from '../lib/api'
import DocumentsPanel from '../components/DocumentsPanel'

interface BackendUser {
  id: string
  email?: string
  role?: string
}

interface AuthResponse {
  authenticated: boolean
  user: BackendUser
}

interface UserProfile {
  id: string
  email: string | null
  display_name: string | null
  created_at: string
  updated_at: string
}

export default function Dashboard() {
  const { session, signOut } = useAuth()

  const [backendUser, setBackendUser] = useState<BackendUser | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [signingOut, setSigningOut] = useState(false)

  const [profile, setProfile] = useState<UserProfile | null>(null)
  const [profileLoading, setProfileLoading] = useState(false)
  const [profileError, setProfileError] = useState('')

  // Verify Supabase JWT with FastAPI
  useEffect(() => {
    let cancelled = false

    async function verifyBackendAuthentication() {
      if (!session?.access_token) {
        setError('No active access token found.')
        setLoading(false)
        return
      }

      try {
        const result = await apiRequest<AuthResponse>(
          '/api/v1/auth/me',
          { accessToken: session.access_token },
        )

        if (!cancelled) {
          setBackendUser(result.user)
          setError('')
        }
      } catch (err) {
        if (!cancelled) {
          setError(
            err instanceof Error
              ? err.message
              : 'Backend authentication verification failed.',
          )
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    verifyBackendAuthentication()

    return () => {
      cancelled = true
    }
  }, [session])

  // Retrieve or automatically create PostgreSQL profile
  async function loadProfile() {
    if (!session?.access_token) {
      setProfileError('No active access token found.')
      return
    }

    setProfileLoading(true)
    setProfileError('')

    try {
      const result = await apiRequest<UserProfile>(
        '/api/v1/profile/me',
        { accessToken: session.access_token },
      )

      setProfile(result)
    } catch (err) {
      setProfileError(
        err instanceof Error
          ? err.message
          : 'Profile request failed.',
      )
    } finally {
      setProfileLoading(false)
    }
  }

  // Sign out
  async function handleSignOut() {
    setSigningOut(true)
    setError('')

    try {
      await signOut()
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to sign out.',
      )
    } finally {
      setSigningOut(false)
    }
  }

  return (
    <main className="dashboard-page">
      <header className="dashboard-header">
        <div className="login-brand">
          <span className="brand-icon">TS</span>
          <span>Teaching Studio</span>
        </div>

        <button
          className="sign-out-button"
          onClick={handleSignOut}
          disabled={signingOut}
        >
          {signingOut ? 'Signing out...' : 'Sign out'}
        </button>
      </header>

      <section className="dashboard-content">
        <p className="dashboard-eyebrow">TEACHING WORKSPACE</p>

        <h1>Welcome to Teaching Studio</h1>

        <p className="dashboard-subtitle">
          Your teaching workspace is ready.
        </p>

        {/* Account information */}
        <div className="dashboard-card">
          <h2>Account information</h2>

          <p>
            <strong>Signed-in email:</strong>{' '}
            {session?.user.email ?? 'Not available'}
          </p>

          <p>
            <strong>Supabase user ID:</strong>{' '}
            {session?.user.id ?? 'Not available'}
          </p>
        </div>

        {/* Backend authentication */}
        <div className="dashboard-card">
          <h2>Backend authentication</h2>

          {loading ? (
            <p>Verifying your identity with the backend...</p>
          ) : error ? (
            <p className="login-error" role="alert">
              Verification failed: {error}
            </p>
          ) : (
            <>
              <p className="success-message">
                Backend successfully verified your Supabase JWT.
              </p>

              <p>
                <strong>Backend user ID:</strong>{' '}
                {backendUser?.id}
              </p>

              <p>
                <strong>Role:</strong>{' '}
                {backendUser?.role ?? 'Not provided'}
              </p>
            </>
          )}
        </div>

        {/* PostgreSQL user profile */}
        <div className="dashboard-card">
          <h2>User profile database test</h2>

          <p>
            Retrieve your profile from PostgreSQL or automatically
            create it if it does not exist.
          </p>

          <button
            onClick={loadProfile}
            disabled={profileLoading}
          >
            {profileLoading
              ? 'Loading profile...'
              : 'Create / Retrieve My Profile'}
          </button>

          {profileError && (
            <p className="login-error" role="alert">
              {profileError}
            </p>
          )}

          {profile && (
            <div>
              <p className="success-message">
                Profile successfully retrieved from PostgreSQL.
              </p>

              <p>
                <strong>Profile ID:</strong> {profile.id}
              </p>

              <p>
                <strong>Email:</strong>{' '}
                {profile.email ?? 'Not available'}
              </p>

              <p>
                <strong>Display name:</strong>{' '}
                {profile.display_name ?? 'Not set'}
              </p>

              <p>
                <strong>Created:</strong>{' '}
                {new Date(profile.created_at).toLocaleString()}
              </p>

              <p>
                <strong>Updated:</strong>{' '}
                {new Date(profile.updated_at).toLocaleString()}
              </p>
            </div>
          )}
        </div>
        <DocumentsPanel />
      </section>
    </main>
  )
}
