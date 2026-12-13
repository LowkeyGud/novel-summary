import { create } from 'zustand';
import type { View } from '../../types/nav';

export type SidebarNavId = View;

export interface SidebarItemConfig {
  id: SidebarNavId;
  visible: boolean;
  pinned: boolean;
}

export interface SidebarConfig {
  order: SidebarNavId[];
  hidden: SidebarNavId[];
  pinned: SidebarNavId[];
  collapsed: boolean;
  width: number;
}

export const SIDEBAR_DEFAULT_WIDTH = 240;
export const SIDEBAR_COLLAPSED_WIDTH = 64;
export const SIDEBAR_MIN_WIDTH = 180;
export const SIDEBAR_MAX_WIDTH = 360;

const STORAGE_KEY = 'ns.sidebar.config.v1';

const DEFAULT_CONFIG: SidebarConfig = {
  order: ['library', 'queue', 'search', 'settings'],
  hidden: [],
  pinned: [],
  collapsed: false,
  width: SIDEBAR_DEFAULT_WIDTH,
};

function loadStoredConfig(): SidebarConfig {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_CONFIG;
    const parsed = JSON.parse(raw) as Partial<SidebarConfig>;
    const validIds: SidebarNavId[] = ['library', 'queue', 'search', 'settings'];
    const order = Array.isArray(parsed.order)
      ? [
          ...parsed.order.filter((id): id is SidebarNavId => validIds.includes(id)),
          ...validIds.filter((id) => !parsed.order?.includes(id)),
        ]
      : DEFAULT_CONFIG.order;
    const hidden = Array.isArray(parsed.hidden)
      ? parsed.hidden.filter((id): id is SidebarNavId => validIds.includes(id) && id !== 'settings')
      : [];
    const pinned = Array.isArray(parsed.pinned)
      ? parsed.pinned.filter((id): id is SidebarNavId => validIds.includes(id))
      : [];
    const collapsed = Boolean(parsed.collapsed);
    const width =
      typeof parsed.width === 'number' &&
      parsed.width >= SIDEBAR_MIN_WIDTH &&
      parsed.width <= SIDEBAR_MAX_WIDTH
        ? parsed.width
        : SIDEBAR_DEFAULT_WIDTH;
    return { order, hidden, pinned, collapsed, width };
  } catch {
    return DEFAULT_CONFIG;
  }
}

function saveConfig(config: SidebarConfig) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
  } catch {
    // ignore storage errors
  }
}

interface SidebarStore extends SidebarConfig {
  setOrder: (order: SidebarNavId[]) => void;
  moveItem: (id: SidebarNavId, direction: 'up' | 'down') => void;
  toggleVisible: (id: SidebarNavId) => void;
  togglePinned: (id: SidebarNavId) => void;
  setCollapsed: (collapsed: boolean) => void;
  setWidth: (width: number) => void;
  resetWidth: () => void;
  resetAll: () => void;
  hydrateFromServer: (rawJson: string | undefined) => void;
}

export const useSidebarStore = create<SidebarStore>((set, get) => ({
  ...loadStoredConfig(),

  setOrder: (order) => {
    const next = { ...get(), order };
    saveConfig(next);
    set({ order });
  },

  moveItem: (id, direction) => {
    const { order } = get();
    const idx = order.indexOf(id);
    if (idx === -1) return;
    const target = direction === 'up' ? idx - 1 : idx + 1;
    if (target < 0 || target >= order.length) return;
    const nextOrder = [...order];
    [nextOrder[idx], nextOrder[target]] = [nextOrder[target], nextOrder[idx]];
    get().setOrder(nextOrder);
  },

  toggleVisible: (id) => {
    if (id === 'settings') return; // Settings is always accessible
    const { hidden } = get();
    const nextHidden = hidden.includes(id) ? hidden.filter((x) => x !== id) : [...hidden, id];
    const next = { ...get(), hidden: nextHidden };
    saveConfig(next);
    set({ hidden: nextHidden });
  },

  togglePinned: (id) => {
    const { pinned } = get();
    const nextPinned = pinned.includes(id) ? pinned.filter((x) => x !== id) : [...pinned, id];
    const next = { ...get(), pinned: nextPinned };
    saveConfig(next);
    set({ pinned: nextPinned });
  },

  setCollapsed: (collapsed) => {
    const next = { ...get(), collapsed };
    saveConfig(next);
    set({ collapsed });
  },

  setWidth: (width) => {
    const clamped = Math.min(SIDEBAR_MAX_WIDTH, Math.max(SIDEBAR_MIN_WIDTH, Math.round(width)));
    const next = { ...get(), width: clamped };
    saveConfig(next);
    set({ width: clamped });
  },

  resetWidth: () => {
    const next = { ...get(), width: SIDEBAR_DEFAULT_WIDTH };
    saveConfig(next);
    set({ width: SIDEBAR_DEFAULT_WIDTH });
  },

  resetAll: () => {
    saveConfig(DEFAULT_CONFIG);
    set({ ...DEFAULT_CONFIG });
  },

  hydrateFromServer: (rawJson) => {
    if (!rawJson) return;
    try {
      const parsed = JSON.parse(rawJson) as Partial<SidebarConfig>;
      const merged: SidebarConfig = {
        order: Array.isArray(parsed.order) ? parsed.order : DEFAULT_CONFIG.order,
        hidden: Array.isArray(parsed.hidden) ? parsed.hidden : DEFAULT_CONFIG.hidden,
        pinned: Array.isArray(parsed.pinned) ? parsed.pinned : DEFAULT_CONFIG.pinned,
        collapsed: Boolean(parsed.collapsed),
        width:
          typeof parsed.width === 'number' &&
          parsed.width >= SIDEBAR_MIN_WIDTH &&
          parsed.width <= SIDEBAR_MAX_WIDTH
            ? parsed.width
            : SIDEBAR_DEFAULT_WIDTH,
      };
      saveConfig(merged);
      set(merged);
    } catch {
      // ignore invalid server JSON
    }
  },
}));
