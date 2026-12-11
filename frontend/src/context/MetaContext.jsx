import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { getMeta } from '../api.js'

const MetaContext = createContext(null)
const ReloadContext = createContext(() => {})

// What the install is: cloud, region, zones, and the machines a cluster can be placed on.
export function MetaProvider({ children }) {
  const [meta, setMeta] = useState(null)
  const reload = useCallback(() => getMeta().then(setMeta).catch(() => setMeta({})), [])
  useEffect(() => { reload() }, [reload])
  return (
    <MetaContext.Provider value={meta}>
      <ReloadContext.Provider value={reload}>{children}</ReloadContext.Provider>
    </MetaContext.Provider>
  )
}

export const useMeta = () => useContext(MetaContext)
// Read the install's details again, after something in them was changed (the machine families).
export const useReloadMeta = () => useContext(ReloadContext)
