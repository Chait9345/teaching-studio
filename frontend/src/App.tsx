
import { useAuth } from './context/useAuth'
import Login from './pages/Login'
import Dashboard from './pages/Dashboard'
import './App.css'

function App() {
  const { session, loading } = useAuth()

  if (loading) {
    return (
      <main className="loading-page">
        <div className="loading-spinner" />
        <p>Loading Teaching Studio...</p>
      </main>
    )
  }

  return session ? <Dashboard /> : <Login />
}

export default App
