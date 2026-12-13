/** View ids for the state-based router (no router library in Phase 0). */
export type View = 'library' | 'search' | 'queue' | 'settings';

export interface NavItem {
  id: View;
  label: string;
}
