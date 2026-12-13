# Keyboard Shortcuts and Accessibility

NovelSummary is designed to be fully navigable via keyboard, fully accessible to screen readers, and compliant with WCAG AA contrast standards.

## Command Palette (`Ctrl+Shift+P` / `F1`)

The **Command Palette** is your central hub for quick actions and keyboard-driven navigation:
- Press <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>P</kbd> (or <kbd>F1</kbd>) from anywhere in the app to open the palette.
- Type to search across all available commands:
  - **Navigation:** Switch between Library, Queue, Settings, Search, and Reader views.
  - **Novels:** Add novel by URL, import local EPUB or TXT, add the sample book, or check for chapter updates.
  - **Themes & Display:** Toggle Dark/Light/Sepia/Custom themes, zoom in/out, or reset zoom level.
  - **System & Help:** Open logs folder, view keyboard shortcuts, or launch the first-run wizard.
- Use <kbd>↑</kbd> and <kbd>↓</kbd> arrow keys to navigate the list, <kbd>Enter</kbd> to execute, and <kbd>Esc</kbd> to close.

## Shortcuts Cheatsheet (`?` / `Ctrl+/`)

Press <kbd>?</kbd> (when no text box is focused) or <kbd>Ctrl</kbd> + <kbd>/</kbd> to open the searchable shortcuts cheatsheet modal.

### Essential Hotkeys

| Action | Shortcut | Scope |
| :--- | :--- | :--- |
| **Command Palette** | <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>P</kbd> / <kbd>F1</kbd> | Global |
| **Keyboard Cheatsheet** | <kbd>?</kbd> / <kbd>Ctrl</kbd> + <kbd>/</kbd> | Global |
| **Global Search** | <kbd>Ctrl</kbd> + <kbd>K</kbd> | Global |
| **Go to Library** | <kbd>Ctrl</kbd> + <kbd>1</kbd> | Global |
| **Go to Queue** | <kbd>Ctrl</kbd> + <kbd>2</kbd> | Global |
| **Go to Settings** | <kbd>Ctrl</kbd> + <kbd>3</kbd> | Global |
| **Zoom In / Out / Reset** | <kbd>Ctrl</kbd> + <kbd>+</kbd> / <kbd>-</kbd> / <kbd>0</kbd> | Global |
| **Next / Previous Chapter** | <kbd>J</kbd> / <kbd>K</kbd> or <kbd>→</kbd> / <kbd>←</kbd> | Reader |
| **Toggle Reading Mode (Summary / Original)** | <kbd>Tab</kbd> | Reader |
| **Close / Exit Modal** | <kbd>Esc</kbd> | Modals |
| **Quit Application** | <kbd>Ctrl</kbd> + <kbd>Q</kbd> | Global |

## Accessibility & Keyboard Navigation

- **Visible Focus Ring:** All interactive elements feature a high-contrast focus ring (`2px solid var(--accent)`) with an offset and soft halo glow when navigated with the keyboard.
- **Skip to Content:** Pressing <kbd>Tab</kbd> from the top of any view reveals a "Skip to content" shortcut that jumps focus directly to the main content container.
- **Screen Reader Support:** All landmarks, progress bars, status badges, and icon buttons include explicit ARIA landmarks (`role="main"`, `role="navigation"`), labels, and accessible value ranges.
- **Reduced Motion:** If you have enabled "Reduce motion" in your Windows Settings, NovelSummary automatically disables animations and transition effects. You can also toggle this preference manually in **Settings → Appearance**.

## Themes & Contrast

NovelSummary offers four built-in color schemes, all audited to meet or exceed WCAG AA contrast standards (4.5:1 for text, 3:1 for UI boundaries and focus rings — verified per theme by an automated real-browser audit):
- **Dark (Default):** Deep midnight background (`#16141c`) with crisp white and cool gray typography (>13:1 contrast ratio).
- **Light:** Clean white and light gray surfaces with rich dark text (>14:1 contrast ratio).
- **Sepia:** Warm parchment tone (`#f4ecd8`) designed for long reading sessions, paired with deep espresso typography (`#2c2214`) providing a >12.5:1 contrast ratio.
- **Custom:** Cool slate surfaces (`#10171d`) with a bright teal accent — a high-contrast fourth option; cycle to it with the sidebar theme button or pick it in **Settings → Appearance**.

Disabled buttons stay legible in every theme (they no longer fade to near-invisible), and every icon target in the sidebar meets the 24×24 px minimum touch size.

## System Tray & Background Jobs

When background scraping or summarization jobs are in progress:
- Clicking the window close button (`X`) **minimizes NovelSummary to the system tray** rather than killing your in-flight work.
- Click the NovelSummary tray icon in the Windows notification area to restore the window.
- Right-click the tray icon to view the menu: **Show Window** or **Quit**.
