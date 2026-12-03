import { useEffect, useState } from 'react'
import { api } from './api'

type Track = { title: string; artist: string; album: string }
type TrackResult = { id: string; track: Track | null }

export function useNowPlaying(stationId?: string) {
  const [result, setResult] = useState<TrackResult | null>(null)

  useEffect(() => {
    if (!stationId) return
    const id = stationId
    const controller = new AbortController()

    async function refresh() {
      try {
        const track = await api<Track | null>('/stations/' + id + '/now-playing', { signal: controller.signal })
        if (!controller.signal.aborted) setResult({ id, track })
      } catch {
        if (!controller.signal.aborted) setResult({ id, track: null })
      }
    }

    void refresh()
    const timer = window.setInterval(refresh, 20000)
    return () => {
      controller.abort()
      window.clearInterval(timer)
    }
  }, [stationId])

  return result?.id === stationId ? result?.track : undefined
}

export function trackName(track: Track) {
  return [track.artist, track.title].filter(Boolean).join(' — ')
}
