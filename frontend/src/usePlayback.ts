import { useEffect, useRef, useState } from 'react'
import type Hls from 'hls.js'
import { api, type Station, type StreamSource } from './api'

type Status = 'idle' | 'loading' | 'playing' | 'paused' | 'error'

const STREAM_TIMEOUT = 12000

type Connection = {
  source: StreamSource
  stationId: string
  timer?: number
  hls?: Hls
  started: boolean
  tryNext: () => void
}

function releaseConnection(connection: Connection) {
  window.clearTimeout(connection.timer)
  connection.hls?.destroy()
}

export function usePlayback(sessionKey: string | null, onChange: () => void) {
  const audio = useRef<HTMLAudioElement>(null)
  const connection = useRef<Connection | null>(null)
  const lastPlayed = useRef<{ stationId: string; url: string } | null>(null)
  const activeStream = useRef<(() => void) | null>(null)
  const requests = useRef(Promise.resolve())
  const report = useRef(onChange)
  const [station, setStation] = useState<Station | null>(null)
  const [status, setStatus] = useState<Status>('idle')
  const [volume, setVolume] = useState(0.8)

  useEffect(() => () => {
    const current = connection.current
    connection.current = null
    if (current) releaseConnection(current)
  }, [])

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

  function disconnect() {
    const current = connection.current
    connection.current = null
    if (current) releaseConnection(current)
    const element = audio.current
    if (element) {
      element.pause()
      element.removeAttribute('src')
      element.load()
    }
    activeStream.current?.()
  }

  function watchConnection(current: Connection) {
    if (current.timer === undefined) {
      current.timer = window.setTimeout(current.tryNext, STREAM_TIMEOUT)
    }
  }

  function play(next: Station) {
    const selectedAudio = audio.current
    if (!selectedAudio) return
    const element = selectedAudio
    const sources = (next.stream_sources?.length ? next.stream_sources : [{ url: next.stream_url, hls: false }])
      .map((source, index) => source.proxy
        ? { ...source, url: `/api/stations/${next.id}/stream/${index}` }
        : source)
    const reconnected = new Set<string>()
    const previous = lastPlayed.current
    if (previous?.stationId === next.id) {
      const index = sources.findIndex(source => source.url === previous.url)
      if (index > 0) sources.unshift(...sources.splice(index, 1))
    }
    setStation(next)

    function connect() {
      disconnect()
      const source = sources.shift()
      if (!source) {
        setStatus('error')
        return
      }

      const current: Connection = {
        source, stationId: next.id, started: false,
        tryNext: () => {
          if (connection.current !== current) return
          if (current.started && !reconnected.has(source.url)) {
            reconnected.add(source.url)
            sources.push(source)
          }
          connect()
        },
      }
      connection.current = current
      setStatus('loading')
      watchConnection(current)

      function startPlayback() {
        if (connection.current !== current) return
        void element.play().catch(error => {
          if (connection.current !== current) return
          if (error instanceof DOMException && error.name === 'NotAllowedError') {
            disconnect()
            setStatus('error')
          } else {
            current.tryNext()
          }
        })
      }

      if (!source.hls || element.canPlayType('application/vnd.apple.mpegurl')) {
        element.src = source.url
        startPlayback()
        return
      }

      void import('hls.js').then(({ default: HlsPlayer }) => {
        if (connection.current !== current) return
        if (!HlsPlayer.isSupported()) {
          current.tryNext()
          return
        }
        const hls = new HlsPlayer()
        current.hls = hls
        hls.on(HlsPlayer.Events.ERROR, (_event, data) => { if (data.fatal) current.tryNext() })
        hls.once(HlsPlayer.Events.MEDIA_ATTACHED, startPlayback)
        hls.loadSource(source.url)
        hls.attachMedia(element)
      }).catch(current.tryNext)
    }
    connect()
  }

  function toggle() {
    if (!station || !audio.current) return
    if (status === 'playing' || status === 'loading') {
      disconnect()
      setStatus('paused')
    } else {
      play(station)
    }
  }

  return {
    audio, station, status, volume, setVolume, play, toggle,
    events: {
      onPlaying: () => {
        const current = connection.current
        if (!current || audio.current?.paused !== false) return
        window.clearTimeout(current.timer)
        current.timer = undefined
        current.started = true
        lastPlayed.current = { stationId: current.stationId, url: current.source.url }
        setStatus('playing')
      },
      onWaiting: () => {
        const current = connection.current
        if (!current || audio.current?.paused !== false) return
        watchConnection(current)
        setStatus('loading')
      },
      onPause: () => {
        const current = connection.current
        const element = audio.current
        if (!current?.started || !element?.paused || element.ended || element.error) return
        disconnect()
        setStatus('paused')
      },
      onEnded: () => { if (audio.current?.ended) connection.current?.tryNext() },
      onError: () => { if (audio.current?.error) connection.current?.tryNext() },
    },
  }
}
