import { NavLink } from 'react-router-dom'
import { useMeta } from '../context/MetaContext.jsx'
import { buildLabel } from '../lib/format.js'

export default function Layout({ children }) {
  const meta = useMeta()
  const build = buildLabel(meta?.build)

  return (
    <div className="app-shell">
      <nav className="app-nav">
        <NavLink to="/" className="app-nav-brand">
          Redpanda <span>Cluster Manager</span>
        </NavLink>

        <div className="nav-links">
          <NavLink to="/" end className={({ isActive }) => 'nav-link' + (isActive ? ' active' : '')}>
            Clusters
          </NavLink>
          <NavLink to="/clusters/new" className={({ isActive }) => 'nav-link-sub' + (isActive ? ' active' : '')}>
            + New Cluster
          </NavLink>
        </div>

        <div className="nav-section-divider" />
        <div className="nav-section-label">Infrastructure</div>

        <div className="nav-links">
          {meta?.cloud === 'aws' && (
            <NavLink to="/families" className={({ isActive }) => 'nav-link' + (isActive ? ' active' : '')}>
              Machine families
            </NavLink>
          )}
          <NavLink to="/settings" className={({ isActive }) => 'nav-link' + (isActive ? ' active' : '')}>
            Settings
          </NavLink>
        </div>

        {build && (
          <div className="nav-version" data-testid="version" title={build.title}>{build.label}</div>
        )}
      </nav>

      <div className="app-right">
        <div className="region-bar" data-testid="region">
          <span className="region-bar-label">Region</span>
          <span className="region-bar-value">{meta?.region || '…'}</span>
          {meta?.project_id && (
            <>
              <span className="region-bar-label">Project</span>
              <span className="region-bar-value">{meta.project_id}</span>
            </>
          )}
        </div>
        <main className="app-content">
          {children}
        </main>
      </div>
    </div>
  )
}
