import { useEffect, useRef, useState } from 'react'
import maplibregl, { type GeoJSONSource, type StyleSpecification, type SymbolLayerSpecification } from 'maplibre-gl'
import type { Feature, FeatureCollection, LineString, Point as GeoPoint } from 'geojson'
import { feature } from 'topojson-client'
import type { GeometryCollection, Topology } from 'topojson-specification'
import atlas from 'world-atlas/countries-110m.json'
import detailedAtlasUrl from 'world-atlas/countries-50m.json?url'
import placeLabelsUrl from './assets/place-labels.geojson?url'
import regionBoundariesUrl from './assets/region-boundaries.geojson?url'
import 'maplibre-gl/dist/maplibre-gl.css'
import { Minus, Plus, RotateCcw } from 'lucide-react'
import type { Point, Station } from './api'

const countries = atlas as unknown as Topology<{ countries: GeometryCollection; land: GeometryCollection }>
const graticule: FeatureCollection<LineString> = { type: 'FeatureCollection', features: [] }
for (let latitude = -60; latitude <= 60; latitude += 30) {
  graticule.features.push({
    type: 'Feature', properties: {},
    geometry: { type: 'LineString', coordinates: Array.from({ length: 73 }, (_, i) => [i * 5 - 180, latitude]) },
  })
}
for (let longitude = -180; longitude < 180; longitude += 30) {
  graticule.features.push({
    type: 'Feature', properties: {},
    geometry: { type: 'LineString', coordinates: Array.from({ length: 37 }, (_, i) => [longitude, i * 5 - 90]) },
  })
}

const empty: FeatureCollection = { type: 'FeatureCollection', features: [] }
const start: [number, number] = [-17, 25]
const startZoom = 1.65
const reliefZoom = 5
function mapLabel(
  kind: 'country' | 'region' | 'city',
  tier: number,
  minzoom: number,
  size: number,
  maxzoom?: number,
): SymbolLayerSpecification {
  const city = kind === 'city'
  return {
    id: `${kind}-labels-${tier}`,
    type: 'symbol',
    source: 'place-labels',
    minzoom,
    maxzoom,
    filter: ['all', ['==', ['get', 'kind'], kind], ['==', ['get', 'tier'], tier]],
    layout: {
      'symbol-sort-key': ['get', 'rank'],
      'text-field': ['get', 'name'],
      'text-font': ['Oswald', 'Arial'],
      'text-size': size,
      'text-transform': city ? 'none' : 'uppercase',
      'text-letter-spacing': city ? 0.01 : 0.065,
      'text-max-width': city ? 12 : 8,
      'text-padding': 4,
      'text-variable-anchor': city ? ['top', 'bottom', 'right', 'left'] : ['center'],
      'text-radial-offset': city ? 0.55 : 0,
    },
    paint: {
      'text-color': kind === 'country' ? '#fffdf7' : city ? '#eeeff8' : '#d5d7e8',
      'text-opacity': kind === 'country' && tier === 0
        ? ['interpolate', ['linear'], ['zoom'], startZoom, 0.67, 3.5, 1]
        : 1,
      'text-halo-color': '#141425',
      'text-halo-width': 1,
    },
  }
}

const style: StyleSpecification = {
  version: 8,
  projection: { type: 'globe' },
  sky: {
    'sky-color': '#10101a',
    'horizon-color': '#333965',
    'sky-horizon-blend': 0.25,
    'horizon-fog-blend': 0.1,
    'atmosphere-blend': ['interpolate', ['linear'], ['zoom'], 1, 0.28, 3.5, 0],
  },
  sources: {
    countries: { type: 'geojson', data: feature(countries, countries.objects.countries), attribution: 'Natural Earth' },
    coastlines: { type: 'geojson', data: feature(countries, countries.objects.land) },
    graticule: { type: 'geojson', data: graticule },
    'place-labels': { type: 'geojson', data: placeLabelsUrl },
    'region-boundaries': { type: 'geojson', data: regionBoundariesUrl, maxzoom: 9 },
    elevation: {
      type: 'raster-dem',
      tiles: ['https://tiles.mapterhorn.com/{z}/{x}/{y}.webp'],
      encoding: 'terrarium',
      tileSize: 512,
      attribution: '<a href="https://mapterhorn.com/attribution/">© Mapterhorn</a>',
    },
    stations: { type: 'geojson', data: empty, cluster: true, clusterRadius: 33, clusterMaxZoom: 8 },
    selected: { type: 'geojson', data: empty },
  },
  layers: [
    { id: 'ocean', type: 'background', paint: { 'background-color': '#141425' } },
    { id: 'grid', type: 'line', source: 'graticule', paint: { 'line-color': '#949cd3', 'line-opacity': 0.16, 'line-width': 0.6 } },
    { id: 'land', type: 'fill', source: 'countries', paint: { 'fill-color': '#353853' } },
    {
      id: 'topography', type: 'hillshade', source: 'elevation', minzoom: reliefZoom,
      paint: {
        'hillshade-exaggeration': ['interpolate', ['linear'], ['zoom'], reliefZoom, 0, 7, 0.52],
        'hillshade-highlight-color': '#c4c8e4',
        'hillshade-shadow-color': '#0f1020',
        'hillshade-accent-color': '#212338',
      },
    },
    {
      id: 'borders', type: 'line', source: 'countries',
      paint: {
        'line-color': '#8188b0',
        'line-width': 0.6,
        'line-opacity': ['interpolate', ['linear'], ['zoom'], startZoom, 0.28, 4.5, 0.66],
      },
    },
    {
      id: 'internal-boundaries', type: 'line', source: 'region-boundaries', minzoom: 4,
      paint: {
        'line-color': '#b9bac9',
        'line-width': ['interpolate', ['linear'], ['zoom'], 4, 0.5, 8, 1],
        'line-opacity': ['interpolate', ['linear'], ['zoom'], 4, 0.15, 6, 0.52],
      },
    },
    {
      id: 'coastlines', type: 'line', source: 'coastlines',
      paint: { 'line-color': '#7885bf', 'line-opacity': 0.55, 'line-width': 0.72 },
    },
    {
      id: 'clusters', type: 'circle', source: 'stations', filter: ['has', 'point_count'],
      paint: {
        'circle-radius': ['step', ['get', 'point_count'], 2.5, 15, 4.25, 75, 6, 300, 7.5],
        'circle-color': '#8794ff', 'circle-opacity': 0.9, 'circle-stroke-width': 6, 'circle-stroke-color': '#a2adff',
        'circle-stroke-opacity': 0.13,
      },
    },
    {
      id: 'station-points', type: 'circle', source: 'stations', filter: ['!', ['has', 'point_count']],
      paint: {
        'circle-color': '#c4ccff',
        'circle-radius': ['interpolate', ['linear'], ['zoom'], startZoom, 2, 4, 3.6],
        'circle-stroke-width': 2,
        'circle-stroke-color': '#6673ff',
        'circle-stroke-opacity': 0.5,
      },
    },
    mapLabel('country', 0, 1.35, 12, 5.7),
    mapLabel('country', 1, 2.45, 12, 6.1),
    mapLabel('country', 2, 3.45, 12, 7.2),
    mapLabel('region', 0, 4.3, 12, 9.5),
    mapLabel('region', 1, 5.4, 12),
    mapLabel('region', 2, 6.45, 12),
    mapLabel('city', 0, 3.4, 14),
    mapLabel('city', 1, 5.25, 13),
    mapLabel('city', 2, 6.85, 12),
    {
      id: 'selected-point', type: 'circle', source: 'selected',
      paint: { 'circle-color': '#f9f7ee', 'circle-radius': 6, 'circle-stroke-width': 4, 'circle-stroke-color': '#5361ff' },
    },
  ],
}

function pointFeature(point: Point): Feature<GeoPoint> {
  return {
    type: 'Feature', properties: { id: point.id, name: point.name },
    geometry: { type: 'Point', coordinates: [point.longitude, point.latitude] },
  }
}

export function Globe({ points, station, onSelect }: {
  points: Point[]
  station: Station | null
  onSelect(ids: string[]): void
}) {
  const container = useRef<HTMLDivElement>(null)
  const map = useRef<maplibregl.Map | null>(null)
  const select = useRef(onSelect)
  const [ready, setReady] = useState(false)
  const [unavailable, setUnavailable] = useState(false)
  useEffect(() => { select.current = onSelect }, [onSelect])

  useEffect(() => {
    if (!container.current) return
    let instance: maplibregl.Map
    try {
      instance = new maplibregl.Map({
        container: container.current, style, center: start, zoom: startZoom,
        minZoom: 0.65, maxZoom: 11, maxPitch: 0, dragRotate: false,
        attributionControl: { compact: true },
      })
    } catch {
      setUnavailable(true)
      return
    }
    const details = new AbortController()
    let detailedGeographyRequested = false
    const loadDetailedGeography = async () => {
      if (detailedGeographyRequested || instance.getZoom() < 4) return
      detailedGeographyRequested = true
      try {
        const response = await fetch(detailedAtlasUrl, { signal: details.signal })
        if (!response.ok) throw new Error('Detailed geography is unavailable')
        const atlas: typeof countries = await response.json()
        if (!details.signal.aborted) {
          instance.getSource<GeoJSONSource>('countries')?.setData(feature(atlas, atlas.objects.countries))
          instance.getSource<GeoJSONSource>('coastlines')?.setData(feature(atlas, atlas.objects.land))
        }
      } catch {
        detailedGeographyRequested = false
      }
    }
    map.current = instance
    instance.on('load', () => setReady(true))
    instance.on('moveend', loadDetailedGeography)
    instance.on('click', async event => {
      const hits = instance.queryRenderedFeatures(event.point, { layers: ['station-points', 'clusters'] })
      const ids = Array.from(new Set(hits.filter(hit => hit.layer.id === 'station-points').map(hit => String(hit.properties.id))))
      if (ids.length) {
        select.current(ids)
        return
      }
      const cluster = hits.find(hit => hit.layer.id === 'clusters')
      if (cluster?.geometry.type !== 'Point') return
      const source = instance.getSource<GeoJSONSource>('stations')
      if (!source) return
      try {
        const zoom = await source.getClusterExpansionZoom(Number(cluster.properties.cluster_id))
        instance.easeTo({ center: cluster.geometry.coordinates as [number, number], zoom })
      } catch {
        // The search may have changed while the cluster was expanding.
      }
    })
    for (const layer of ['clusters', 'station-points']) {
      instance.on('mouseenter', layer, () => { instance.getCanvas().style.cursor = 'pointer' })
      instance.on('mouseleave', layer, () => { instance.getCanvas().style.cursor = '' })
    }
    return () => {
      details.abort()
      instance.remove()
      map.current = null
    }
  }, [])

  useEffect(() => {
    if (!ready) return
    map.current?.getSource<GeoJSONSource>('stations')?.setData({
      type: 'FeatureCollection', features: points.map(pointFeature),
    })
  }, [ready, points])

  useEffect(() => {
    if (!ready || !map.current) return
    const source = map.current.getSource<GeoJSONSource>('selected')
    if (!station || station.latitude === null || station.longitude === null) {
      source?.setData(empty)
      return
    }
    source?.setData({
      type: 'FeatureCollection',
      features: [pointFeature({ ...station, latitude: station.latitude, longitude: station.longitude })],
    })
    map.current.flyTo({
      center: [station.longitude, station.latitude], zoom: Math.max(map.current.getZoom(), 3.5),
      duration: 950, essential: false,
    })
  }, [ready, station])

  return <>
    <div className="map-container" ref={container} aria-label="Interactive globe with terrain, places, and radio stations" />
    {unavailable && <p className="map-notice" role="status">The globe needs WebGL. Use the station list to explore and listen.</p>}
    {ready && <div className="map-controls" aria-label="Map controls">
      <button title="Zoom in" aria-label="Zoom in" onClick={() => map.current?.zoomIn()}><Plus size={18} /></button>
      <button title="Zoom out" aria-label="Zoom out" onClick={() => map.current?.zoomOut()}><Minus size={18} /></button>
      <button title="Reset globe" aria-label="Reset globe" onClick={() => map.current?.flyTo({ center: start, zoom: startZoom })}><RotateCcw size={16} /></button>
    </div>}
  </>
}
