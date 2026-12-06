import { get, write } from '../../api/client'
import type { Scenario } from '../../api/types'
import type { SharedNode } from './transport'

export interface ReceiveCode { receive_code: string; label: string; expires_at: string }
export interface InviteInput { expected_version: number; branch_root_id: string; receive_code: string; allow_copy: boolean; allow_export: boolean; expires_at?: string | null }
export interface AuthorPreview { schema_version: 1; tree_version: number; branch_root_id: string; recipient_label: string; allow_view: true; allow_copy: boolean; allow_export: boolean; expires_at?: string | null; nodes: SharedNode[] }
export interface AuthorShareItem { share_id: string; tree_version: number; branch_root_id: string; branch_title: string; recipient_label: string; allow_view: true; allow_copy: boolean; allow_export: boolean; revoked: boolean; expired?: boolean; expires_at?: string | null; created_at: string }
export interface AuthorShareList { items: AuthorShareItem[]; next_cursor: string | null }
export interface AuthorInvite { share_id: string; tree_id: string; tree_version: number; branch_root_id: string; recipient_label: string; allow_view: true; allow_copy: boolean; allow_export: boolean; revoked: false; expires_at?: string | null }

function preview(value: AuthorPreview): AuthorPreview {
  if (value?.schema_version !== 1 || value.allow_view !== true || !Array.isArray(value.nodes) || !value.nodes.length ||
      value.nodes[0].id !== value.branch_root_id || value.nodes[0].parent_id !== null ||
      !value.nodes.every((node) => typeof node.id === 'string' && typeof node.title === 'string' && typeof node.reference_unavailable === 'boolean' && !('note' in node))) throw new Error('服务端读者预览不符合接口合同')
  return { schema_version: 1, tree_version: value.tree_version, branch_root_id: value.branch_root_id,
    recipient_label: value.recipient_label, allow_view: true, allow_copy: value.allow_copy, allow_export: value.allow_export, expires_at: value.expires_at,
    nodes: value.nodes.map((node) => ({ id: node.id, parent_id: node.parent_id, title: node.title, sort_key: node.sort_key,
      concept_id: node.concept_id, snapshot_revision_id: node.snapshot_revision_id, reference_unavailable: node.reference_unavailable })) }
}

const q = encodeURIComponent
export const authorShares = {
  issueCode: (label: string) => write<ReceiveCode>('/api/v1/personal-tree-receive-codes', 'POST', { label }),
  preview: (treeId: string, input: InviteInput) => write<AuthorPreview>(`/api/v1/personal-trees/${q(treeId)}/shares/preview`, 'POST', input).then(preview),
  invite: (treeId: string, input: InviteInput, key: string) => write<AuthorInvite>(`/api/v1/personal-trees/${q(treeId)}/shares/by-code`, 'POST', input, key),
  list: (treeId: string, scenario: Scenario, cursor?: string) => get<AuthorShareList>(`/api/v1/personal-trees/${q(treeId)}/shares${cursor ? `?cursor=${q(cursor)}` : ''}`, scenario),
  ownerPreview: (shareId: string, scenario: Scenario) => get<AuthorPreview>(`/api/v1/personal-tree-shares/${q(shareId)}/owner-preview`, scenario).then(preview),
  revoke: (shareId: string, key: string) => write<{ share_id: string; revoked: boolean }>(`/api/v1/personal-tree-shares/${q(shareId)}/revoke`, 'POST', undefined, key),
}
