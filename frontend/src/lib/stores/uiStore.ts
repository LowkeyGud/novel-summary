import { create } from 'zustand';

export type LibraryViewMode = 'grid' | 'list';
export type NovelStatusFilter = 'all' | 'reading' | 'on_hold' | 'completed';
export type NovelSortMode = 'recent' | 'title' | 'progress' | 'custom';
export type ContentWidthMode = 'fit' | 'comfortable' | 'wide';
export type OnLaunchMode = 'library' | 'resume';

interface UIState {
  // Library view settings
  viewMode: LibraryViewMode;
  statusFilter: NovelStatusFilter;
  selectedCollectionId: number | null;
  selectedTag: string | null;
  sortMode: NovelSortMode;
  contentWidth: ContentWidthMode;
  onLaunch: OnLaunchMode;

  // Dialog & Modal states
  searchModalOpen: boolean;
  importModalOpen: boolean;
  createShelfModalOpen: boolean;
  commandPaletteOpen: boolean;
  shortcutsModalOpen: boolean;
  onboardingModalOpen: boolean;

  // Actions
  setViewMode: (mode: LibraryViewMode) => void;
  setStatusFilter: (status: NovelStatusFilter) => void;
  setSelectedCollectionId: (id: number | null) => void;
  setSelectedTag: (tag: string | null) => void;
  setSortMode: (mode: NovelSortMode) => void;
  setContentWidth: (mode: ContentWidthMode) => void;
  setOnLaunch: (mode: OnLaunchMode) => void;
  setSearchModalOpen: (open: boolean) => void;
  setImportModalOpen: (open: boolean) => void;
  setCreateShelfModalOpen: (open: boolean) => void;
  setCommandPaletteOpen: (open: boolean) => void;
  setShortcutsModalOpen: (open: boolean) => void;
  setOnboardingModalOpen: (open: boolean) => void;
}

const VIEW_MODE_KEY = 'ns.library.viewMode';
const SORT_MODE_KEY = 'ns.library.sortMode';
const CONTENT_WIDTH_KEY = 'ns.layout.contentWidth';
const ON_LAUNCH_KEY = 'ns.app.onLaunch';

function getStoredContentWidth(): ContentWidthMode {
  try {
    const val = localStorage.getItem(CONTENT_WIDTH_KEY);
    if (val === 'fit' || val === 'comfortable' || val === 'wide') return val;
  } catch {
    // ignore
  }
  return 'fit';
}

function getStoredOnLaunch(): OnLaunchMode {
  try {
    const val = localStorage.getItem(ON_LAUNCH_KEY);
    if (val === 'library' || val === 'resume') return val;
  } catch {
    // ignore
  }
  return 'library';
}

function getStoredViewMode(): LibraryViewMode {
  try {
    const val = localStorage.getItem(VIEW_MODE_KEY);
    if (val === 'list' || val === 'grid') return val;
  } catch {
    // ignore
  }
  return 'grid';
}

function getStoredSortMode(): NovelSortMode {
  try {
    const val = localStorage.getItem(SORT_MODE_KEY);
    if (val === 'recent' || val === 'title' || val === 'progress' || val === 'custom') return val;
  } catch {
    // ignore
  }
  return 'recent';
}

export const useUIStore = create<UIState>((set) => ({
  viewMode: getStoredViewMode(),
  statusFilter: 'all',
  selectedCollectionId: null,
  selectedTag: null,
  sortMode: getStoredSortMode(),
  contentWidth: getStoredContentWidth(),
  onLaunch: getStoredOnLaunch(),

  searchModalOpen: false,
  importModalOpen: false,
  createShelfModalOpen: false,
  commandPaletteOpen: false,
  shortcutsModalOpen: false,
  onboardingModalOpen: false,

  setViewMode: (mode) => {
    try {
      localStorage.setItem(VIEW_MODE_KEY, mode);
    } catch {
      // ignore
    }
    set({ viewMode: mode });
  },

  setStatusFilter: (status) => set({ statusFilter: status }),

  setSelectedCollectionId: (id) => set({ selectedCollectionId: id }),

  setSelectedTag: (tag) => set({ selectedTag: tag }),

  setSortMode: (mode) => {
    try {
      localStorage.setItem(SORT_MODE_KEY, mode);
    } catch {
      // ignore
    }
    set({ sortMode: mode });
  },

  setContentWidth: (mode) => {
    try {
      localStorage.setItem(CONTENT_WIDTH_KEY, mode);
    } catch {
      // ignore
    }
    set({ contentWidth: mode });
  },

  setOnLaunch: (mode) => {
    try {
      localStorage.setItem(ON_LAUNCH_KEY, mode);
    } catch {
      // ignore
    }
    set({ onLaunch: mode });
  },

  setSearchModalOpen: (open) => set({ searchModalOpen: open }),
  setImportModalOpen: (open) => set({ importModalOpen: open }),
  setCreateShelfModalOpen: (open) => set({ createShelfModalOpen: open }),
  setCommandPaletteOpen: (open) => set({ commandPaletteOpen: open }),
  setShortcutsModalOpen: (open) => set({ shortcutsModalOpen: open }),
  setOnboardingModalOpen: (open) => set({ onboardingModalOpen: open }),
}));
