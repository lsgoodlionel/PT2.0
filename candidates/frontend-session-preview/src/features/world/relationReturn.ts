import { createContext, useContext } from 'react'
import type { Direction } from '../../api/types'

export const ReaderIdentity = createContext('')
export const useReaderIdentity = () => useContext(ReaderIdentity)
export class RestoreBudgetError extends Error {}

export type RelationAnchor = {
  key: string
  sourceLocationKey: string
  sourceConceptId: string
  direction: Direction
  relationId: string
  relationDirection: 'in' | 'out'
  targetConceptId: string
  parentFrom: string
  pages: number
  scroll: number
  identity: string
  parentKey?: string
}

const anchors = new Map<string, RelationAnchor>()
const byLocation = new Map<string, string>()
const MAX_ANCHORS = 5
let budgetIdentity = ''
let autoGets = 0
let autoRelations = 0
let activeIdentity = ''

export function activateReaderIdentity(identity: string) {
  if (activeIdentity && activeIdentity !== identity) clearRelationAnchors()
  activeIdentity = identity
}

export function rememberRelation(anchor: Omit<RelationAnchor, 'key'>): string {
  const key = crypto.randomUUID()
  anchors.set(key, { ...anchor, key })
  byLocation.set(anchor.sourceLocationKey, key)
  while (anchors.size > MAX_ANCHORS) {
    const oldest = anchors.keys().next().value
    if (!oldest) break
    anchors.delete(oldest)
    for (const [location, value] of byLocation) if (value === oldest) byLocation.delete(location)
  }
  return key
}

export function relationAnchor(key: string | undefined, locationKey: string, identity: string, conceptId: string, direction: Direction): RelationAnchor | null {
  const candidate = sourceRelation(key, locationKey, identity, conceptId)
  return candidate?.direction === direction ? candidate : null
}

export function sourceRelation(key: string | undefined, locationKey: string, identity: string, conceptId: string): RelationAnchor | null {
  const explicit = key ? anchors.get(key) : undefined
  const candidate = explicit?.sourceConceptId === conceptId ? explicit : anchors.get(byLocation.get(locationKey) ?? '')
  return candidate?.identity === identity && candidate.sourceConceptId === conceptId ? candidate : null
}

export function incomingRelation(key: string | undefined, identity: string, targetConceptId?: string): RelationAnchor | null {
  const anchor = key ? anchors.get(key) : undefined
  return anchor?.identity === identity && (!targetConceptId || anchor.targetConceptId === targetConceptId) ? anchor : null
}

export function clearRelationAnchors() {
  anchors.clear()
  byLocation.clear()
  budgetIdentity = ''
  autoGets = 0
  autoRelations = 0
  activeIdentity = ''
}

// This is a client-side interaction cap, not a server-enforced rate limit.
export function claimAutomaticRead(identity: string, relationPage = true): boolean {
  if (budgetIdentity !== identity) {
    budgetIdentity = identity
    autoGets = 0
    autoRelations = 0
  }
  // The real adapter asks for 20 items; reserve the whole next page before reading it.
  if (autoGets >= 12 || (relationPage && autoRelations + 20 > 120)) return false
  autoGets += 1
  return true
}

export function recordAutomaticRelations(count: number): boolean {
  autoRelations += count
  return autoRelations <= 120
}
