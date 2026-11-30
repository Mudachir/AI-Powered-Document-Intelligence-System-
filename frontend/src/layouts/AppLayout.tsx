import { FileText } from 'lucide-react'
import { NavLink, Outlet } from 'react-router-dom'

const appName = 'DocIntel'

export function AppLayout() {
  return (
    <div className="app-shell">
      <header className="site-header">
        <div className="header-inner">
          <NavLink to="/" className="brand" aria-label={`${appName} home`}>
            <span className="brand-icon"><FileText size={19} strokeWidth={1.8} /></span>
            <span>{appName}</span>
          </NavLink>
          <nav aria-label="Primary navigation" className="primary-nav">
            <NavLink to="/" end>Overview</NavLink>
            <NavLink to="/documents">Search Documents</NavLink>
          </nav>
        </div>
      </header>
      <main className="main-content"><Outlet /></main>
    </div>
  )
}
