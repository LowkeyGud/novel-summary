/**
 * readingProfiles — Saved Reading Profiles ("Night", "Commute", custom)
 * assignable globally, per novel, and per view mode, with JSON import/export.
 */

import type { ReaderSettings, ViewMode } from './readerSettings';

export interface ReadingProfile {
  id: string;
  name: string;
  builtIn?: boolean;
  settings: Partial<ReaderSettings>;
}

export interface ProfileAssignments {
  globalProfileId: string | null;
  novelProfiles: Record<number, string>;
  viewModeProfiles: Partial<Record<ViewMode, string>>;
}

export const PROFILES_STORAGE_KEY = 'ns.reader.profiles.v1';
export const PROFILE_ASSIGNMENTS_KEY = 'ns.reader.profile-assignments.v1';

export const BUILT_IN_PROFILES: ReadingProfile[] = [
  {
    id: 'night',
    name: 'Night',
    builtIn: true,
    settings: {
      theme: 'dark',
      dimOverlay: 0.25,
      warmFilter: 0.35,
      fontSize: 18,
      lineHeight: 1.75,
      autoHideChrome: true,
    },
  },
  {
    id: 'commute',
    name: 'Commute',
    builtIn: true,
    settings: {
      theme: 'sepia',
      fontSize: 20,
      lineHeight: 1.8,
      readingMode: 'paged',
      tapZones: true,
      bionicReading: true,
    },
  },
];

export function loadProfiles(): ReadingProfile[] {
  try {
    const raw = window.localStorage.getItem(PROFILES_STORAGE_KEY);
    if (!raw) return [...BUILT_IN_PROFILES];
    const parsed = JSON.parse(raw) as ReadingProfile[];
    if (!Array.isArray(parsed)) return [...BUILT_IN_PROFILES];
    const custom = parsed.filter((p) => p && typeof p.id === 'string' && !p.builtIn);
    return [...BUILT_IN_PROFILES, ...custom];
  } catch {
    return [...BUILT_IN_PROFILES];
  }
}

export function saveProfiles(profiles: ReadingProfile[]): void {
  try {
    const custom = profiles.filter((p) => !p.builtIn);
    window.localStorage.setItem(PROFILES_STORAGE_KEY, JSON.stringify(custom));
  } catch {
    // ignore quota errors
  }
}

export function loadProfileAssignments(): ProfileAssignments {
  try {
    const raw = window.localStorage.getItem(PROFILE_ASSIGNMENTS_KEY);
    if (!raw) return { globalProfileId: null, novelProfiles: {}, viewModeProfiles: {} };
    const parsed = JSON.parse(raw) as Partial<ProfileAssignments>;
    return {
      globalProfileId: parsed.globalProfileId ?? null,
      novelProfiles: parsed.novelProfiles ?? {},
      viewModeProfiles: parsed.viewModeProfiles ?? {},
    };
  } catch {
    return { globalProfileId: null, novelProfiles: {}, viewModeProfiles: {} };
  }
}

export function saveProfileAssignments(assignments: ProfileAssignments): void {
  try {
    window.localStorage.setItem(PROFILE_ASSIGNMENTS_KEY, JSON.stringify(assignments));
  } catch {
    // ignore
  }
}

export function exportProfilesJson(profiles: ReadingProfile[]): string {
  return JSON.stringify({ version: 1, profiles }, null, 2);
}

export function importProfilesJson(json: string): ReadingProfile[] {
  const parsed = JSON.parse(json) as { version?: number; profiles?: ReadingProfile[] } | ReadingProfile[];
  const list = Array.isArray(parsed) ? parsed : parsed?.profiles;
  if (!Array.isArray(list)) {
    throw new Error('Invalid profiles JSON');
  }
  return list
    .filter((p) => p && typeof p.id === 'string' && typeof p.name === 'string' && typeof p.settings === 'object')
    .map((p) => ({
      id: p.id,
      name: p.name,
      builtIn: false,
      settings: p.settings,
    }));
}
