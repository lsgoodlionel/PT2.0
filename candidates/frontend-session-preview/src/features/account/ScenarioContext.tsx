import { createContext, useContext, useState, type PropsWithChildren } from 'react'
import type { Scenario } from '../../api/types'

const ScenarioContext = createContext<{ scenario: Scenario; setScenario: (value: Scenario) => void }>({ scenario: 'l1', setScenario: () => {} })

export function ScenarioProvider({ children }: PropsWithChildren) {
  const [scenario, setScenario] = useState<Scenario>('l1')
  return <ScenarioContext.Provider value={{ scenario, setScenario }}>{children}</ScenarioContext.Provider>
}

export const useScenario = () => useContext(ScenarioContext)
