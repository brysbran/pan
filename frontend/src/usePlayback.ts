import { useEffect, useRef, useState } from 'react'
import { api, type Station } from './api'

type Status = 'idle' | 'loading' | 'playing' | 'paused' | 'error'

export function usePlayback(sessionKey: string | null, onChange: () => void) {
  const audio = useRef<HTMLAudioElement>(null)
  const selection = useRef<Station | null>(null)
  const attempt = useRef(0)
  const activeStream = useRef<(() => void) | null>(null)
  const requests = useRef(Promise.resolve())
  const report = useRef(onChange)
  const [station, setStation] = useState<Station | null>(null)
  const [status, setStatus] = useState<Status>('idle')
  const [volume, setVolume] = useState(0.8)

  useEffect(() => { report.current = onChange }, [onChange])
  useEffect(() => { if (audio.current) audio.current.volume = volume }, [volume])

  useEffect(() => {
    if (!sessionKey || status !== 'playing' || !station) return
    const playbackId = crypto.randomUUID()
    const stationId = station.id
    let active = true

    function heartbeat() {
      requests.current = requests.current.then(async () => {
        if (!active) return
        await api('/listening', {
          method: 'POST', body: JSON.stringify({ playback_id: playbackId, station_id: stationId }),
        })
        report.current()
      }).catch(() => {})
    }
    heartbeat()
    const timer = window.setInterval(heartbeat, 15000)

    function stop() {
      if (!active) return
      active = false
      window.clearInterval(timer)
      requests.current = requests.current.then(async () => {
        await api('/listening/' + playbackId, { method: 'DELETE', keepalive: true })
        report.current()
      }).catch(() => {})
    }
    activeStream.current = stop
    return () => {
      stop()
      if (activeStream.current === stop) activeStream.current = null
    }
  }, [sessionKey, station, status])

  function fail() {
    activeStream.current?.()
    setStatus('error')
  }

  function play(next: Station) {
    const element = audio.current
    if (!element) return
    const playAttempt = ++attempt.current
    activeStream.current?.()
    if (selection.current?.id !== next.id || element.error || status === 'error') {
      element.src = next.stream_url
    }
    selection.current = next
    setStation(next)
    setStatus('loading')
    void element.play().catch(() => {
      if (attempt.current === playAttempt) fail()
    })
  }

  function toggle() {
    if (!station || !audio.current) return
    if (status === 'playing' || status === 'loading') {
      attempt.current++
      activeStream.current?.()
      setStatus('paused')
      audio.current.pause()
    } else {
      play(station)
    }
  }

  return {
    audio, station, status, volume, setVolume, play, toggle,
    events: {
      onPlaying: () => { if (!audio.current?.paused) setStatus('playing') },
      onWaiting: () => { if (!audio.current?.paused) setStatus('loading') },
      onPause: () => {
        activeStream.current?.()
        setStatus(current => current === 'error' || current === 'idle' ? current : 'paused')
      },
      onEnded: fail,
      onError: fail,
    },
  }
}
