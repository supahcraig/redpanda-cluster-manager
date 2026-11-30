import { BrowserRouter, Routes, Route } from 'react-router-dom'
import { MetaProvider } from './context/MetaContext.jsx'
import Layout from './components/Layout.jsx'
import ClustersPage from './pages/ClustersPage.jsx'
import SettingsPage from './pages/SettingsPage.jsx'

export default function App() {
  return (
    <MetaProvider>
      <BrowserRouter>
        <Layout>
          <Routes>
            <Route path="/" element={<ClustersPage />} />
            <Route path="/settings" element={<SettingsPage />} />
          </Routes>
        </Layout>
      </BrowserRouter>
    </MetaProvider>
  )
}
