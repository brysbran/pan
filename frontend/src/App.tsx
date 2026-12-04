import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { AudioLines, Bookmark, ChevronDown, Compass, Headphones, MapPin, Pause, Play, Search, Signal, UserRound, Volume2, VolumeX, X } from 'lucide-react'
import { api, location, type Account, type Point, type RankedStation, type Station, type StationPage } from './api'
import { Globe } from './Globe'
import panArtwork from './assets/pan-cast-silver.webp'
import { findApproximateLocation, stationCoordinates, type StationSelection } from './stationLocation'
import { usePlayback } from './usePlayback'
import { trackName, useNowPlaying } from './useNowPlaying'

const pageSize = 30
const number = new Intl.NumberFormat()
const colorClasses = ['peach', 'lavender', 'sage', 'blue']
const presets = [
  { id: '', label: 'All stations' },
  { id: 'college', label: 'College stations' },
  { id: 'community', label: 'Community radio' },
  { id: 'news-talk', label: 'News & talk' },
  { id: 'jazz', label: 'Jazz' },
  { id: 'classical', label: 'Classical' },
  { id: 'rock', label: 'Rock' },
  { id: 'pop', label: 'Pop' },
] as const
type Preset = typeof presets[number]

function stationParams(searchTerm: string, preset: Preset) {
  const params = new URLSearchParams({ q: searchTerm, limit: String(pageSize) })
  if (preset.id) params.set('preset', preset.id)
  return params
}

function stationColor(id: string) {
  return colorClasses[id.charCodeAt(0) % colorClasses.length]
}

function StationArtwork({ className, size, playing }: { className: string; size: number; playing: boolean }) {
  return <span className={className} aria-hidden="true">
    {playing ? <span className="playback-indicator">
      <i /><i /><i />
    </span> : <AudioLines size={size} />}
  </span>
}

export function App() {
  const [user, setUser] = useState<Account | null>(null)
  const [sessionReady, setSessionReady] = useState(false)
  const [saved, setSaved] = useState<Station[]>([])
  const [saving, setSaving] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [searchTerm, setSearchTerm] = useState('')
  const [preset, setPreset] = useState<Preset>(presets[0])
  const [selection, setSelection] = useState<StationSelection | null>(null)
  const [area, setArea] = useState<Station[] | null>(null)
  const [stations, setStations] = useState<Station[]>([])
  const [points, setPoints] = useState<Point[]>([])
  const [stationTotal, setStationTotal] = useState<number | null>(null)
  const [hasMore, setHasMore] = useState(false)
  const [catalogStatus, setCatalogStatus] = useState<'loading' | 'ready' | 'error'>('loading')
  const [board, setBoard] = useState<RankedStation[]>([])
  const [boardError, setBoardError] = useState(false)
  const [tab, setTab] = useState<'stations' | 'live'>('stations')
  const [profileOpen, setProfileOpen] = useState(false)
  const [authMode, setAuthMode] = useState<'login' | 'register'>('login')
  const [formBusy, setFormBusy] = useState(false)
  const [formError, setFormError] = useState('')
  const [notice, setNotice] = useState('')
  const [loadingMore, setLoadingMore] = useState(false)
  const [catalogRetry, setCatalogRetry] = useState(0)
  const catalogRequest = useRef<AbortController | null>(null)
  const boardVersion = useRef(0)
  const selectionVersion = useRef(0)
  const dialog = useRef<HTMLDialogElement>(null)
  const searchInput = useRef<HTMLInputElement>(null)
  const mapPanel = useRef<HTMLElement>(null)
  const selected = selection?.station
  const approximateLocation = selection?.approximateLocation

  const updateBoard = useCallback(async () => {
    const version = ++boardVersion.current
    try {
      const result = await api<RankedStation[]>('/leaderboard')
      if (version === boardVersion.current) {
        setBoard(result)
        setBoardError(false)
      }
    } catch {
      if (version === boardVersion.current) setBoardError(true)
    }
  }, [])

  const player = usePlayback(sessionReady ? user?.id ?? 'guest' : null, updateBoard)
  const playingStationId = player.status === 'playing' ? player.station?.id : undefined
  const playerTrack = useNowPlaying(player.station?.id)
  const otherTrack = useNowPlaying(selected?.id === player.station?.id ? undefined : selected?.id)
  const selectedTrack = selected?.id === player.station?.id ? playerTrack : otherTrack
  const currentCount = board.find(row => row.id === player.station?.id)?.listeners
  const totalListeners = board.reduce((total, row) => total + row.listeners, 0)

  useEffect(() => {
    const controller = new AbortController()
    api<{ user: Account | null }>('/session', { signal: controller.signal }).then(result => {
      setUser(result.user)
      setSessionReady(true)
    }).catch(() => { if (!controller.signal.aborted) setNotice('Could not start a session. Reload to enable listening stats and accounts.') })
    return () => controller.abort()
  }, [])

  useEffect(() => {
    void updateBoard()
    const timer = window.setInterval(updateBoard, 15000)
    return () => window.clearInterval(timer)
  }, [updateBoard])

  useEffect(() => {
    const timer = window.setTimeout(() => setSearchTerm(query.trim()), 230)
    return () => window.clearTimeout(timer)
  }, [query])

  useEffect(() => {
    const controller = new AbortController()
    catalogRequest.current = controller
    const params = stationParams(searchTerm, preset)
    let timer: number | undefined
    setCatalogStatus('loading')
    setStations([])
    setPoints([])
    setHasMore(false)
    setStationTotal(null)
    setLoadingMore(false)
    async function load() {
      try {
        const options = { signal: controller.signal }
        const [result, markers] = await Promise.all([
          api<StationPage>('/stations?' + params, options),
          api<Point[]>('/stations/map?' + params, options),
        ])
        if (controller.signal.aborted) return
        setStations(result.stations)
        setHasMore(result.has_more)
        setPoints(markers)
        if (typeof result.total === 'number') setStationTotal(result.total)
        if (searchTerm || preset.id || result.stations.length > 0) setCatalogStatus('ready')
        else timer = window.setTimeout(load, 3000)
      } catch {
        if (!controller.signal.aborted) setCatalogStatus('error')
      }
    }
    void load()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [searchTerm, preset, catalogRetry])

  useEffect(() => {
    setSaved([])
    if (!user) return
    const controller = new AbortController()
    api<Station[]>('/favorites', { signal: controller.signal }).then(setSaved).catch(() => {
      if (!controller.signal.aborted) setNotice('Could not load your saved stations.')
    })
    return () => controller.abort()
  }, [user])

  useEffect(() => {
    if (profileOpen) dialog.current?.showModal()
    else dialog.current?.close()
  }, [profileOpen])

  async function loadMore() {
    const signal = catalogRequest.current?.signal
    if (loadingMore || !signal || signal.aborted) return
    setLoadingMore(true)
    try {
      const params = stationParams(searchTerm, preset)
      params.set('offset', String(stations.length))
      const result = await api<StationPage>('/stations?' + params, { signal })
      if (!signal.aborted && searchInput.current?.value.trim() === searchTerm) {
        setStations(previous => [...previous, ...result.stations])
        setHasMore(result.has_more)
      }
    } catch {
      if (!signal.aborted) setNotice('Could not load more stations.')
    } finally {
      if (!signal.aborted) setLoadingMore(false)
    }
  }

  function selectStation(station: Station, refocus = false) {
    const version = ++selectionVersion.current
    setSelection(previous => !refocus && previous?.station === station ? previous : { station })
    setNotice('')
    return version
  }

  async function locateStation(station: Station) {
    const version = selectStation(station, true)
    if (!stationCoordinates(station)) {
      const approximateLocation = await findApproximateLocation(station)
      if (version !== selectionVersion.current) return
      setSelection({ station, approximateLocation })
      if (!approximateLocation) return
    }

    mapPanel.current?.scrollIntoView({ block: 'nearest' })
  }

  async function selectMap(ids: string[]) {
    const version = ++selectionVersion.current
    try {
      const matches = await Promise.all(ids.map(id => api<Station>('/stations/' + id)))
      if (version !== selectionVersion.current) return
      setArea(matches.length > 1 ? matches : null)
      setSelection({ station: matches[0] })
      setTab('stations')
      setNotice('')
    } catch {
      if (version === selectionVersion.current) setNotice('Could not load the station at that location.')
    }
  }

  function tune(station: Station) {
    selectStation(station)
    player.play(station)
  }

  function showProfile() {
    setAuthMode('login')
    setFormError('')
    setProfileOpen(true)
  }

  async function toggleFavorite(station: Station) {
    if (!user) {
      showProfile()
      return
    }
    if (saving) return
    const exists = saved.some(item => item.id === station.id)
    setSaving(station.id)
    setNotice('')
    try {
      await api('/favorites/' + station.id, { method: exists ? 'DELETE' : 'PUT' })
      setSaved(items => exists ? items.filter(item => item.id !== station.id) : [station, ...items])
    } catch (error) {
      setNotice((error as Error).message)
    } finally {
      setSaving(null)
    }
  }

  async function authenticate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = Object.fromEntries(new FormData(event.currentTarget))
    setFormBusy(true)
    setFormError('')
    try {
      const result = await api<{ user: Account }>('/' + authMode, { method: 'POST', body: JSON.stringify(values) })
      setUser(result.user)
    } catch (error) {
      setFormError((error as Error).message)
    } finally {
      setFormBusy(false)
    }
  }

  async function signOut() {
    setFormBusy(true)
    setFormError('')
    try {
      await api('/logout', { method: 'POST' })
      setUser(null)
      setProfileOpen(false)
    } catch (error) {
      setFormError((error as Error).message)
    } finally {
      setFormBusy(false)
    }
  }

  function changeQuery(value: string) {
    setQuery(value)
    resetStationSelection()
  }

  function changePreset(value: Preset) {
    if (value === preset) return
    catalogRequest.current?.abort()
    setPreset(value)
    setSearchTerm(query.trim())
    resetStationSelection()
  }

  function resetStationSelection() {
    selectionVersion.current++
    setArea(null)
    setSelection(null)
    setTab('stations')
  }

  function stationRow(station: Station, rank?: number, listeners?: number) {
    const isPlaying = playingStationId === station.id
    const isSelected = selected?.id === station.id
    return <li className="station-row" key={station.id}>
      {rank !== undefined && <span className="rank">{rank}</span>}
      <button className={'station-info' + (isSelected ? ' selected' : '')} onClick={() => void locateStation(station)}>
        <span className={'station-art ' + stationColor(station.id)}><AudioLines size={19} /></span>
        <span className="station-label">
          <strong>{station.name}</strong><small>{location(station)}</small>
          {isSelected && approximateLocation === null && <small role="status">No map location</small>}
        </span>
      </button>
      {listeners !== undefined && <span className="listener-count" title={listeners + ' listening'}><Headphones size={13} />{number.format(listeners)}</span>}
      <button className="row-play" aria-label={(isPlaying ? 'Pause ' : 'Play ') + station.name} onClick={() => isPlaying ? player.toggle() : tune(station)}>
        {isPlaying ? <Pause size={15} fill="currentColor" /> : <Play size={14} fill="currentColor" />}
      </button>
    </li>
  }

  const list = area ?? stations

  return <div className="app-shell">
    <header className="topbar">
      <div className="topbar-inner">
        <a className="brand" href="/" aria-label="pan home">
          <span className="brand-name">pan</span><span className="brand-mark">®</span>
        </a>
        <nav className="top-nav" aria-label="Primary">
          <a className="top-link" href="#explore" onClick={() => setTab('stations')}>Explore</a>
          <a className="top-link" href="#explore" onClick={() => setTab('live')}>Top stations</a>
          <button className="profile-button" onClick={showProfile}><UserRound size={15} /><span>{user ? user.display_name : 'Sign in'}</span></button>
        </nav>
      </div>
    </header>

    <main className="page">
      <section className="hero" aria-labelledby="hero-title">
        <div className="hero-inner">
          <div className="hero-copy">
            <p className="eyebrow eyebrow-light"><span className="signal-dot" /> Live radio, worldwide</p>
            <h1 id="hero-title">The world<br />is on air<span className="hero-dot">.</span></h1>
            <p className="hero-lede">Spin the globe and follow the music across borders.</p>
            <div className="hero-actions">
              <a className="button button-light" href="#explore"><Compass size={16} /> Start exploring</a>
              <a className="button button-ghost" href="#explore" onClick={() => setTab('live')}><Signal size={16} /> Top stations</a>
            </div>
            <dl className="hero-console" aria-label="Live radio stats">
              <div>
                <dt>Mapped stations</dt>
                <dd>{catalogStatus === 'ready' ? number.format(points.length) : '—'}</dd>
              </div>
              <div>
                <dt>Listening now</dt>
                <dd>{number.format(totalListeners)}</dd>
              </div>
              <div>
                <dt>Status</dt>
                <dd className="on-air"><span className="signal-dot" /> On air</dd>
              </div>
            </dl>
          </div>
          <figure className="hero-art-frame">
            <img className="hero-art" src={panArtwork} width="1536" height="1024" fetchPriority="high" alt="Polished silver sculpture of Pan playing reed pipes" />
          </figure>
        </div>
      </section>

      <div className="workspace">
        <section className="tuning-toolbar" id="explore" aria-labelledby="explore-title" tabIndex={-1}>
          <div className="section-intro">
            <p className="eyebrow"><span className="eyebrow-index">01</span> / Explore the directory</p>
            <h2 id="explore-title">Explore the globe<span className="sup">®</span></h2>
          </div>
          <label className="search">
            <Search size={20} />
            <input type="search" ref={searchInput} value={query} maxLength={120} placeholder="Search station, country, or genre" aria-label="Search station, country, language, or genre" onChange={event => changeQuery(event.target.value)} />
            {query && <button aria-label="Clear search" onClick={() => { changeQuery(''); searchInput.current?.focus() }}><X size={16} /></button>}
          </label>
          <div className="station-presets" role="group" aria-label="Station filters">
            {presets.map(option => <button key={option.id} type="button" aria-pressed={preset === option} onClick={() => changePreset(option)}>
              {option.label}
            </button>)}
          </div>
        </section>

        <div className="explorer">
          <section className="map-panel" ref={mapPanel} aria-label="Explore the globe">
            <Globe points={points} selection={selection} onSelect={selectMap} />
            <div className="map-label" role="status"><Compass size={15} /> <span>{approximateLocation ? `Approximate location · ${approximateLocation.name}` :
              catalogStatus === 'ready' ? number.format(points.length) + ' mapped stations' : 'Globe view'}</span></div>
            <div className="map-hint"><span /> Radio stations</div>
          </section>

          <aside className="side-panel" aria-label="Station directory and rankings">
            <div className="panel-tabs">
              <button className={tab === 'stations' ? 'active' : ''} aria-pressed={tab === 'stations'} onClick={() => setTab('stations')}><Compass size={16} /> Stations</button>
              <button className={tab === 'live' ? 'active' : ''} aria-pressed={tab === 'live'} onClick={() => setTab('live')}><Signal size={16} /> Top stations</button>
            </div>

            <div className="panel-content">
              {tab === 'stations' ? <>
                <div className="panel-heading">
                  <h2>{area ? 'Stations here' : searchTerm ? 'Search results' : preset.id ? preset.label : 'Discover stations'}</h2>
                  {area && <button className="text-button" onClick={() => setArea(null)}>Back to results</button>}
                </div>
                {!area && stationTotal !== null && catalogStatus === 'ready' && stationTotal > 0 &&
                  <p className="panel-description">{number.format(stationTotal)} {stationTotal === 1 ? 'station' : 'stations'}</p>}
                {selected && <div className="selection-card">
                  <StationArtwork className={'station-art ' + stationColor(selected.id)} size={22} playing={playingStationId === selected.id} />
                  <div className="selection-copy"><strong>{selected.name}</strong><small><MapPin size={12} /> {location(selected)}</small>
                    {selected.tags && <span>{selected.tags.split(',').slice(0, 2).join(' · ')}</span>}
                    {selectedTrack && <span className="track-line">On air · {trackName(selectedTrack)}</span>}
                    {selectedTrack?.album && <span>Album: {selectedTrack.album}</span>}
                    {selectedTrack === null && <span>Track info unavailable</span>}
                  </div>
                  <button className="icon-button" aria-label={saved.some(item => item.id === selected.id) ? 'Remove saved station' : 'Save station'} disabled={saving !== null}
                    onClick={() => void toggleFavorite(selected)}><Bookmark size={18} fill={saved.some(item => item.id === selected.id) ? 'currentColor' : 'none'} /></button>
                  <button className="icon-button" aria-label="Close station details" onClick={() => { selectionVersion.current++; setSelection(null) }}><X size={16} /></button>
                </div>}
                {catalogStatus === 'error' && <div className="empty-state"><p>Could not load the station directory.</p><button className="text-button" onClick={() => setCatalogRetry(value => value + 1)}>Try again</button></div>}
                {catalogStatus === 'loading' && list.length === 0 && <p className="empty-state" role="status">Loading stations…</p>}
                {catalogStatus === 'ready' && list.length === 0 && <p className="empty-state">No stations found. Try a different search or filter.</p>}
                <ul className="station-list">{list.map(station => stationRow(station))}</ul>
                {!area && hasMore && <button className="more-button" disabled={loadingMore} onClick={loadMore}>{loadingMore ? 'Loading…' : 'Load more stations'} <ChevronDown size={16} /></button>}
              </> : <>
                <div className="panel-heading"><h2>Top stations</h2><span className="live-label"><span className="signal-dot" /> Live</span></div>
                <p className="panel-description">{board.length === 20 ? 'Top 20 stations by active listeners' : number.format(totalListeners) + ' active ' + (totalListeners === 1 ? 'listener' : 'listeners')}</p>
                {boardError && <p className="empty-state">Live counts are temporarily unavailable.</p>}
                {!boardError && board.length === 0 && <p className="empty-state">No one is listening yet. Tune in to put a station on the board.</p>}
                <ul className="station-list">{board.map((station, index) => stationRow(station, index + 1, station.listeners))}</ul>
              </>}
            </div>
          </aside>
        </div>
        {notice && <p className="notice" role="status">{notice}</p>}

        <footer className="site-footer">
          <div className="footer-inner">
            <div className="footer-copy">
              <p className="eyebrow"><span className="eyebrow-index">02</span> / Pan</p>
              <p className="footer-tagline">The world is on air.</p>
            </div>
            <nav className="footer-links" aria-label="Footer">
              <a href="#explore">Explore</a>
              <a href="#explore" onClick={() => setTab('live')}>Top stations</a>
              <button onClick={showProfile}>{user ? 'Your profile' : 'Sign in'}</button>
            </nav>
          </div>
          <p className="footer-legal">
            <span>© 2026 pan — live radio from every corner.</span>
            <span>Made for listeners everywhere.</span>
          </p>
          <div className="footer-wordmark" aria-hidden="true">pan</div>
        </footer>
      </div>
    </main>

    <footer className="player">
      <audio ref={player.audio} preload="none" {...player.events} />
      <div className="player-content">
        <div className="player-station">
          <StationArtwork className={'player-art station-art ' + (player.station ? stationColor(player.station.id) : '')} size={23} playing={playingStationId !== undefined} />
          <div className="station-label"><strong>{player.station?.name ?? 'No station playing'}</strong>
            <small aria-live="polite">{player.status === 'error' ? 'Stream unavailable. Try again or choose another station.' :
              player.status === 'loading' ? 'Connecting to stream…' :
                player.station ? location(player.station) : 'Choose a station to listen'}</small>
            {playerTrack && <small className="track-line" title={trackName(playerTrack)}>
              {player.status === 'playing' ? 'Now playing' : 'On air'} · {trackName(playerTrack)}
            </small>}
          </div>
        </div>
        <div className="player-center">
          <button className="player-play" disabled={!player.station} aria-label={player.status === 'playing' || player.status === 'loading' ? 'Pause playback' : 'Start playback'} onClick={player.toggle}>
            {player.status === 'playing' || player.status === 'loading' ? <Pause size={20} fill="currentColor" /> : <Play size={19} fill="currentColor" />}
          </button>
          {currentCount !== undefined && <span className="player-listeners"><Headphones size={15} />{number.format(currentCount)} listening</span>}
        </div>
        <div className="player-actions">
          {player.station && <button className="icon-button player-save" aria-label="Toggle saved station" disabled={saving !== null} onClick={() => void toggleFavorite(player.station!)}>
            <Bookmark size={20} fill={saved.some(item => item.id === player.station?.id) ? 'currentColor' : 'none'} />
          </button>}
          <button className="icon-button" aria-label={player.volume ? 'Mute' : 'Unmute'} onClick={() => player.setVolume(player.volume ? 0 : 0.8)}>{player.volume ? <Volume2 size={21} /> : <VolumeX size={21} />}</button>
          <input aria-label="Volume" type="range" min="0" max="1" step="0.01" value={player.volume} onChange={event => player.setVolume(Number(event.target.value))} />
        </div>
      </div>
    </footer>

    <dialog ref={dialog} className="profile-dialog" onClose={() => setProfileOpen(false)}>
      <div className="dialog-heading">
        <h2>{user ? 'Your profile' : authMode === 'login' ? 'Sign in' : 'Create an account'}</h2>
        <button className="icon-button" aria-label="Close profile" onClick={() => setProfileOpen(false)}><X size={21} /></button>
      </div>
      {user ? <>
        <div className="profile-identity"><strong>{user.display_name}</strong><span>{user.email}</span></div>
        <h3>Saved stations</h3>
        {saved.length === 0 && <p className="panel-description">Save a station to find it here later.</p>}
        <ul className="station-list">
          {saved.map(station => <li className="station-row" key={station.id}>
            <button className="station-info" onClick={() => { tune(station); setProfileOpen(false) }}>
              <span className={'station-art ' + stationColor(station.id)}><Play size={16} /></span>
              <span className="station-label"><strong>{station.name}</strong><small>{location(station)}</small></span>
            </button>
            <button className="icon-button" aria-label={'Remove ' + station.name} disabled={saving !== null} onClick={() => void toggleFavorite(station)}><Bookmark size={18} fill="currentColor" /></button>
          </li>)}
        </ul>
        <button className="secondary-button" disabled={formBusy} onClick={signOut}>Sign out</button>
      </> : <>
        <p className="panel-description">Save stations and tune back in from any device.</p>
        <form key={authMode} className="auth-form" onSubmit={authenticate}>
          {authMode === 'register' && <label>Display name<input name="display_name" autoComplete="nickname" required maxLength={60} /></label>}
          <label>Email<input name="email" type="email" autoComplete="email" required /></label>
          <label>Password<input name="password" type="password" autoComplete={authMode === 'login' ? 'current-password' : 'new-password'} minLength={8} maxLength={128} required /></label>
          <button className="primary-button" disabled={formBusy}>{formBusy ? 'Please wait…' : authMode === 'login' ? 'Sign in' : 'Create account'}</button>
        </form>
        <button className="text-button" disabled={formBusy} onClick={() => { setFormError(''); setAuthMode(authMode === 'login' ? 'register' : 'login') }}>
          {authMode === 'login' ? 'Create an account' : 'Already have an account? Sign in'}
        </button>
      </>}
      {formError && <p className="form-error" role="alert">{formError}</p>}
    </dialog>
  </div>
}
