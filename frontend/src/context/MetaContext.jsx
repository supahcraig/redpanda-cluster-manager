import { createContext, useContext, useEffect, useState } from 'react'
import { getMeta } from '../api.js'

const MetaContext = createContext(null)

// What the install is: project, region, zones, machine sizes and disk counts.
export function MetaProvider({ children }) {
  const [meta, setMeta] = useState(null)
  useEffect(() => { getMeta().then(setMeta).catch(() => setMeta({})) }, [])
  return <MetaContext.Provider value={meta}>{children}</MetaContext.Provider>
}

export const useMeta = () => useContext(MetaContext)
