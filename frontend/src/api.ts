export type StreamSource = { url: string; hls: boolean; proxy?: boolean }

export interface Station {
  id: string
  name: string
  country: string
  country_code: string
  region: string
  language: string
  tags: string
  stream_url: string
  stream_sources?: StreamSource[]
  latitude: number | null
  longitude: number | null
}

export type Point = Pick<Station, 'id' | 'name'> & { latitude: number; longitude: number }
export type RankedStation = Station & { listeners: number }
export type Account = { id: string; email: string; display_name: string }
export type StationPage = { stations: Station[]; has_more: boolean; total: number }

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  if (options.body) headers.set('Content-Type', 'application/json')
  const response = await fetch('/api' + path, { ...options, headers })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new Error(typeof body?.detail === 'string' ? body.detail : 'Request failed. Please try again.')
  }
  if (response.status === 204) return undefined as T
  return response.json()
}

export function location(station: Station) {
  return [station.region, station.country].filter(Boolean).join(', ') || 'Location unavailable'
}
