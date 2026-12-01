import AsyncStorage from '@react-native-async-storage/async-storage';

import { DEFAULT_CITY, FALLBACK_CITIES, resolveCity } from '../constants/cities';
import { DEFAULT_BACKEND_URL } from './api';

const KEYS = {
  BACKEND_URL: '@bms_alarm/backend_url',
  WATCH_ID: '@bms_alarm/watch_id',
  LINKED_STATE: '@bms_alarm/linked_state',
  PENDING_ALARM: '@bms_alarm/pending_alarm',
  CACHED_WATCHES: '@bms_alarm/cached_watches',
  SELECTED_CITY: '@showdrop/selected_city',
};

export async function loadSettings() {
  try {
    const entries = await AsyncStorage.multiGet([
      KEYS.BACKEND_URL,
      KEYS.WATCH_ID,
      KEYS.LINKED_STATE,
    ]);
    const map = Object.fromEntries(entries);
    let linked = false;
    try {
      linked = map[KEYS.LINKED_STATE] ? JSON.parse(map[KEYS.LINKED_STATE]) : false;
    } catch {
      linked = false;
    }
    const savedUrl = (map[KEYS.BACKEND_URL] || '').trim();
    return {
      backendUrl: savedUrl || DEFAULT_BACKEND_URL,
      watchId: map[KEYS.WATCH_ID] || '',
      isLinked: Boolean(linked),
    };
  } catch {
    return { backendUrl: DEFAULT_BACKEND_URL, watchId: '', isLinked: false };
  }
}

export async function saveSettings({ backendUrl, watchId, isLinked }) {
  const ops = [];
  if (typeof backendUrl === 'string') {
    ops.push([KEYS.BACKEND_URL, backendUrl.trim()]);
  }
  if (typeof watchId === 'string') {
    ops.push([KEYS.WATCH_ID, watchId.trim()]);
  }
  if (typeof isLinked === 'boolean') {
    ops.push([KEYS.LINKED_STATE, JSON.stringify(isLinked)]);
  }
  if (ops.length > 0) {
    await AsyncStorage.multiSet(ops);
  }
}

export async function savePendingAlarm(alarmPayload) {
  if (!alarmPayload) return;
  try {
    await AsyncStorage.setItem(KEYS.PENDING_ALARM, JSON.stringify(alarmPayload));
  } catch {
    // Ignore storage errors in background context
  }
}

export async function consumePendingAlarm() {
  try {
    const raw = await AsyncStorage.getItem(KEYS.PENDING_ALARM);
    if (!raw) return null;
    await AsyncStorage.removeItem(KEYS.PENDING_ALARM);
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export async function saveCachedWatches(watches) {
  try {
    await AsyncStorage.setItem(KEYS.CACHED_WATCHES, JSON.stringify(watches || []));
  } catch {
    // Ignore cache write errors
  }
}

export async function loadSelectedCity(cities = FALLBACK_CITIES) {
  try {
    const raw = await AsyncStorage.getItem(KEYS.SELECTED_CITY);
    if (!raw) return DEFAULT_CITY;
    const parsed = JSON.parse(raw);
    return resolveCity(parsed?.code, parsed?.name, cities);
  } catch {
    return DEFAULT_CITY;
  }
}

export async function saveSelectedCity(cityObj) {
  if (!cityObj) return;
  try {
    await AsyncStorage.setItem(
      KEYS.SELECTED_CITY,
      JSON.stringify({
        code: cityObj.code,
        name: cityObj.name,
        slug: cityObj.slug,
      })
    );
  } catch {
    // Ignore storage write errors
  }
}

export async function loadCachedWatches() {
  try {
    const raw = await AsyncStorage.getItem(KEYS.CACHED_WATCHES);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}
