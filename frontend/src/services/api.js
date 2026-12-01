/**
 * Central API Client for BookMyShow Watcher Backend
 * Supports VITE_API_BASE_URL or defaults to empty string (same-origin / Vite proxy)
 */
const BASE_URL = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '')

async function handleResponse(res) {
  if (!res.ok) {
    let errMsg = `Request failed: ${res.status} ${res.statusText}`
    try {
      const errJson = await res.json()
      if (errJson && errJson.detail) {
        errMsg = typeof errJson.detail === 'string' ? errJson.detail : JSON.stringify(errJson.detail)
      }
    } catch {
      // not JSON
    }
    const error = new Error(errMsg)
    error.status = res.status
    throw error
  }
  return res.json()
}

export const api = {
  // Supported cities list
  async getCities(signal) {
    const res = await fetch(`${BASE_URL}/api/bms/cities`, { signal })
    return handleResponse(res)
  },

  // Movie discovery list
  async getMovies(regionCode = 'CHEN', city = '', signal) {
    let rc = regionCode
    let cn = city
    let sig = signal
    if (rc && typeof rc === 'object' && 'aborted' in rc) {
      sig = rc
      rc = 'CHEN'
      cn = ''
    }
    const params = new URLSearchParams()
    if (rc) params.set('region_code', rc)
    if (cn) params.set('city', cn)
    const qs = params.toString()
    const res = await fetch(`${BASE_URL}/api/bms/movies${qs ? `?${qs}` : ''}`, { signal: sig })
    return handleResponse(res)
  },

  // Movie synopsis & formats
  async getSynopsis(eventCode, regionCode = 'CHEN', city = '', signal) {
    let rc = regionCode
    let cn = city
    let sig = signal
    if (rc && typeof rc === 'object' && 'aborted' in rc) {
      sig = rc
      rc = 'CHEN'
      cn = ''
    }
    const params = new URLSearchParams({ eventcode: eventCode })
    if (rc) params.set('region_code', rc)
    if (cn) params.set('city', cn)
    const res = await fetch(
      `${BASE_URL}/api/bms/synopsis?${params.toString()}`,
      { signal: sig }
    )
    return handleResponse(res)
  },

  // List all watches
  async getWatches(signal) {
    const res = await fetch(`${BASE_URL}/watches`, { signal })
    return handleResponse(res)
  },

  // Create watch
  async createWatch(payload) {
    const res = await fetch(`${BASE_URL}/watches`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
    })
    return handleResponse(res)
  },

  // Delete watch
  async deleteWatch(watchId) {
    const res = await fetch(`${BASE_URL}/watches/${encodeURIComponent(watchId)}`, {
      method: 'DELETE',
    })
    return handleResponse(res)
  },

  // List venues for watch
  async getWatchVenues(watchId, signal) {
    const res = await fetch(
      `${BASE_URL}/watches/${encodeURIComponent(watchId)}/venues`,
      { signal }
    )
    return handleResponse(res)
  },

  // Trigger test mobile alarm for watch
  async triggerTestAlarm(watchId) {
    const res = await fetch(
      `${BASE_URL}/watches/${encodeURIComponent(watchId)}/test-alarm`,
      {
        method: 'POST',
      }
    )
    return handleResponse(res)
  },

  // Real-time activity logs
  async getLogs(limit = 50, signal) {
    const res = await fetch(`${BASE_URL}/logs?limit=${limit}`, { signal })
    return handleResponse(res)
  },

  // System health
  async getHealth(signal) {
    const res = await fetch(`${BASE_URL}/health`, { signal })
    return handleResponse(res)
  },
}
