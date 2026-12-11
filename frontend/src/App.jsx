import { BrowserRouter, Routes, Route } from 'react-router-dom'
import { MetaProvider } from './context/MetaContext.jsx'
import Layout from './components/Layout.jsx'
import ClustersPage from './pages/ClustersPage.jsx'
import ClusterFormPage from './pages/ClusterFormPage.jsx'
import ClusterDetailPage from './pages/ClusterDetailPage.jsx'
import SettingsPage from './pages/SettingsPage.jsx'
import FamiliesPage from './pages/FamiliesPage.jsx'

export default function App() {
  return (
    <MetaProvider>
      <BrowserRouter>
        <Layout>
          <Routes>
            <Route path="/" element={<ClustersPage />} />
            <Route path="/clusters/new" element={<ClusterFormPage />} />
            <Route path="/clusters/:id" element={<ClusterDetailPage />} />
            <Route path="/clusters/:id/edit" element={<ClusterFormPage />} />
            <Route path="/families" element={<FamiliesPage />} />
            <Route path="/settings" element={<SettingsPage />} />
          </Routes>
        </Layout>
      </BrowserRouter>
    </MetaProvider>
  )
}
