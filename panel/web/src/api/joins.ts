import { fetchJson } from '@/api/client'

export interface JoinRequest {
  id: string
  name: string
  hostname: string | null
  agent_version: string | null
  fingerprint: string
  created_at: string
  expires_at: string
}

const post = <T>(path: string, body?: unknown) =>
  fetchJson<T>(path, {
    method: 'POST',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })

export async function listJoinRequests(): Promise<JoinRequest[]> {
  const data = await fetchJson<{ requests: JoinRequest[] }>('/join-requests')
  return data.requests
}

export const approveJoin = (id: string, name: string) =>
  post<{ machine_id: number; name: string }>(`/join-requests/${id}/approve`, { name })

export const denyJoin = (id: string) => post<{ ok: boolean }>(`/join-requests/${id}/deny`)
