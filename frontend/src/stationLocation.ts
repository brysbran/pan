import type { Station } from './api'

type Coordinates = [longitude: number, latitude: number]

type ApproximateLocation = {
  name: string
  center: Coordinates
  precision: 'region' | 'country'
}

export type StationSelection = {
  station: Station
  approximateLocation?: ApproximateLocation | null
}

type CountryLocation = {
  name: string
  center: Coordinates
  regions?: Record<string, Coordinates>
}

export function stationCoordinates(station: Station): Coordinates | null {
  const { longitude, latitude } = station
  if (longitude === null || latitude === null) return null
  return [longitude, latitude]
}

export async function findApproximateLocation(station: Station): Promise<ApproximateLocation | null> {
  const countryCode = station.country_code.trim().toUpperCase()
  if (!/^[A-Z]{2}$/.test(countryCode)) return null

  try {
    const { default: locations } = await import('./assets/station-map-locations.json')
    const country = (locations as unknown as Record<string, CountryLocation | undefined>)[countryCode]
    if (!country) return null

    const region = station.region.trim()
    const regionKey = region.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
    if (country.regions && Object.hasOwn(country.regions, regionKey)) {
      return { name: region, center: country.regions[regionKey], precision: 'region' }
    }

    return { name: country.name, center: country.center, precision: 'country' }
  } catch {
    return null
  }
}
