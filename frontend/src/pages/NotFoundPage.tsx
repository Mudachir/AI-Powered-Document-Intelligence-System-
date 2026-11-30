import { Link } from 'react-router-dom'

export function NotFoundPage() {
  return <div className="page-heading"><h1>Page not found</h1><p>The page you requested could not be found.</p><Link className="return-link" to="/">Back to Overview</Link></div>
}
