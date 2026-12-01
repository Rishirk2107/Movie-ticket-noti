export const CITY_STORAGE_KEY = 'showdrop_selected_city'

export const FALLBACK_CITIES = [
  { name: 'Chennai', code: 'CHEN', slug: 'chennai' },
  { name: 'Coimbatore', code: 'COIM', slug: 'coimbatore' },
  { name: 'Madurai', code: 'MADU', slug: 'madurai' },
  { name: 'Bengaluru', code: 'BANG', slug: 'bengaluru' },
  { name: 'Hyderabad', code: 'HYD', slug: 'hyderabad' },
  { name: 'Mumbai', code: 'MUMBAI', slug: 'mumbai' },
  { name: 'Delhi-NCR', code: 'NCR', slug: 'national-capital-region-ncr' },
  { name: 'Kochi', code: 'KOCH', slug: 'kochi' },
  { name: 'Pune', code: 'PUNE', slug: 'pune' },
  { name: 'Kolkata', code: 'KOLK', slug: 'kolkata' },
  { name: 'Ahmedabad', code: 'AHD', slug: 'ahmedabad' },
  { name: 'Chandigarh', code: 'CHD', slug: 'chandigarh' },
]

export const DEFAULT_CITY = FALLBACK_CITIES[0]

export function resolveCity(regionCode, cityName, cities = FALLBACK_CITIES) {
  const list = Array.isArray(cities) && cities.length > 0 ? cities : FALLBACK_CITIES
  if (regionCode) {
    const rc = String(regionCode).trim().toUpperCase()
    const match = list.find((c) => c.code.toUpperCase() === rc)
    if (match) return match
  }
  if (cityName) {
    const cn = String(cityName).trim().toLowerCase()
    const match = list.find(
      (c) => c.name.toLowerCase() === cn || c.slug.toLowerCase() === cn
    )
    if (match) return match
  }
  return DEFAULT_CITY
}

export function loadStoredCity(cities = FALLBACK_CITIES) {
  try {
    const raw = localStorage.getItem(CITY_STORAGE_KEY)
    if (!raw) return DEFAULT_CITY
    const parsed = JSON.parse(raw)
    return resolveCity(parsed?.code, parsed?.name, cities)
  } catch {
    return DEFAULT_CITY
  }
}

export function saveStoredCity(cityObj) {
  if (!cityObj) return
  try {
    localStorage.setItem(
      CITY_STORAGE_KEY,
      JSON.stringify({ code: cityObj.code, name: cityObj.name, slug: cityObj.slug })
    )
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}
