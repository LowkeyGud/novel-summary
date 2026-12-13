/**
 * Full-screen modal EPUB reader (Phase 2 Agent B).
 *
 * Serves an authenticated export artifact: GET /api/exports/{id}/file sits
 * behind the bearer token, so a plain URL cannot be handed to epub.js.
 * Instead the bytes are fetched via dataService.fetchExportFile (typed HTTP
 * client) and passed to ReactReader as an ArrayBuffer — react-reader's
 * IEpubViewProps.url accepts string | ArrayBuffer, which epub.js opens via
 * JSZip without any network access.
 *
 * Reading position: react-reader reports CFI strings through locationChanged;
 * the latest one is persisted under `ns.epub.location.<exportId>` (guarded —
 * localStorage can throw in privacy modes) and forwarded to the optional
 * onLocationChange callback so callers can persist it per novel/job as well.
 *
 * EpubReader is presentational: it fetches only the bytes of the export it
 * is opened for (same pattern as views fetching their own data). It is NOT
 * wired into any view yet — the coordinator owns the integration.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { ReactReader } from 'react-reader';
import { apiErrorMessage } from '../lib/api';
import { fetchExportFile } from '../lib/dataService';
import { Button } from './Button';
import { ErrorState } from './ErrorState';
import { LoadingSkeleton } from './LoadingSkeleton';
import { XIcon } from './icons';
import '../styles/epub-reader.css';

export interface EpubReaderProps {
  open: boolean;
  exportId: number;
  /** Shown in the modal header (file name or novel title). */
  title?: string;
  onClose: () => void;
  /** Optional persisted position (CFI string). Overrides localStorage. */
  initialLocation?: string | null;
  /** Fires whenever the reader reports a new location (also persisted). */
  onLocationChange?: (location: string) => void;
}

/** localStorage key for the last reading position of one export. */
function locationStorageKey(exportId: number): string {
  return `ns.epub.location.${exportId}`;
}

function readStoredLocation(exportId: number): string | null {
  try {
    return window.localStorage.getItem(locationStorageKey(exportId));
  } catch {
    // localStorage unavailable (privacy modes) — start from the beginning.
    return null;
  }
}

function persistLocation(exportId: number, value: string): void {
  try {
    window.localStorage.setItem(locationStorageKey(exportId), value);
  } catch {
    // localStorage unavailable — the position simply does not persist.
  }
}

const READER_TITLE_ID = 'epub-reader-title';

export function EpubReader({
  open,
  exportId,
  title,
  onClose,
  initialLocation,
  onLocationChange,
}: EpubReaderProps) {
  const [bytes, setBytes] = useState<ArrayBuffer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [location, setLocation] = useState<string | number | null>(null);
  const [attempt, setAttempt] = useState(0);
  const overlayRef = useRef<HTMLDivElement | null>(null);

  // Fetch the artifact bytes whenever the reader opens for an export.
  // initialLocation is deliberately read as an INITIAL-only value (kept out
  // of the dependency list): a caller echoing persisted positions back
  // through onLocationChange must not re-trigger the fetch on every page
  // turn. The cancelled flag clears any fetch still in flight on close/
  // unmount/retry.
  useEffect(() => {
    if (!open || exportId <= 0) {
      return;
    }
    let cancelled = false;
    setBytes(null);
    setError(null);
    setLocation(initialLocation ?? readStoredLocation(exportId));
    fetchExportFile(exportId)
      .then((blob) => blob.arrayBuffer())
      .then((buffer) => {
        if (!cancelled) setBytes(buffer);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(apiErrorMessage(err));
      });
    return () => {
      cancelled = true;
    };
  }, [open, exportId, attempt]);

  // Release the fetched bytes when the reader closes (open=false keeps this
  // component mounted while the parent stops rendering the overlay tree).
  useEffect(() => {
    if (!open) {
      setBytes(null);
      setError(null);
      setLocation(null);
    }
  }, [open]);

  // Move focus into the overlay so Esc (and screen readers) work immediately.
  useEffect(() => {
    if (open) {
      overlayRef.current?.focus();
    }
  }, [open]);

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLDivElement>) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        onClose();
      }
    },
    [onClose],
  );

  const handleLocationChanged = useCallback(
    (value: string) => {
      setLocation(value);
      persistLocation(exportId, value);
      onLocationChange?.(value);
    },
    [exportId, onLocationChange],
  );

  const handleRetry = useCallback(() => {
    setAttempt((current) => current + 1);
  }, []);

  if (!open || exportId <= 0) {
    return null;
  }

  const headerTitle = title ?? 'EPUB reader';

  return (
    <div
      className="epub-reader"
      role="dialog"
      aria-modal="true"
      aria-labelledby={READER_TITLE_ID}
      tabIndex={-1}
      ref={overlayRef}
      onKeyDown={handleKeyDown}
    >
      <div className="epub-reader__panel">
        <header className="epub-reader__header">
          <h2 id={READER_TITLE_ID} className="epub-reader__title">
            {headerTitle}
          </h2>
          <Button variant="ghost" size="sm" onClick={onClose} aria-label="Close reader">
            <XIcon size={14} />
          </Button>
        </header>
        <div className="epub-reader__body">
          {error !== null ? (
            <ErrorState title="Could not open export" message={error} onRetry={handleRetry} />
          ) : bytes === null ? (
            <LoadingSkeleton variant="reader" className="epub-reader__loading" />
          ) : (
            <ReactReader
              url={bytes}
              location={location}
              locationChanged={handleLocationChanged}
              showToc
              errorView={
                <div className="epub-reader__book-error">
                  <ErrorState
                    title="Could not open book"
                    message="The EPUB file could not be loaded. It may be corrupted — try exporting it again."
                  />
                </div>
              }
            />
          )}
        </div>
      </div>
    </div>
  );
}
