/**
 * NovelCover — the book's cover art with a graceful fallback.
 *
 * Covers are served by an AUTHENTICATED sidecar route, so a plain
 * `<img src="/api/...">` would 401 (no bearer header on an image request).
 * The bytes are fetched through the typed client and rendered from an object
 * URL instead; the URL is revoked on unmount so a library of covers cannot
 * leak memory.
 *
 * When the novel has no cover — or the stored file vanished — the original
 * generated gradient tile with the title initial is shown, so cards never
 * collapse or flash a broken-image icon.
 */

import { useEffect, useRef, useState } from 'react';
import * as dataService from '../lib/dataService';
import { cx } from '../lib/cx';

export interface NovelCoverProps {
  novelId: number;
  title: string;
  className?: string;
  /** Overrides the default 3-variant gradient tile. */
  gradientIndex?: number;
  /** Wrapper is a button (library card) when this is provided. */
  onClick?: () => void;
  /** Accessible label for the interactive variant. */
  ariaLabel?: string;
}

export function NovelCover({
  novelId,
  title,
  className,
  gradientIndex,
  onClick,
  ariaLabel,
}: NovelCoverProps) {
  const [objectUrl, setObjectUrl] = useState<string | null>(null);
  const urlRef = useRef<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    dataService
      .fetchNovelCover(novelId)
      .then((blob) => {
        if (cancelled) return;
        const url = URL.createObjectURL(blob);
        urlRef.current = url;
        setObjectUrl(url);
      })
      .catch(() => {
        // 404 = no cover; keep the generated tile.
      });
    return () => {
      cancelled = true;
      if (urlRef.current !== null) {
        URL.revokeObjectURL(urlRef.current);
        urlRef.current = null;
      }
    };
  }, [novelId]);

  const variant = gradientIndex ?? novelId % 3;
  const content =
    objectUrl !== null ? (
      <img className="novel-cover__img" src={objectUrl} alt="" loading="lazy" />
    ) : (
      <span>{title.slice(0, 1).toUpperCase()}</span>
    );

  const classes = cx('novel-cover', `novel-cover--${variant}`, className);

  if (onClick !== undefined) {
    return (
      <button type="button" className={classes} onClick={onClick} aria-label={ariaLabel ?? `Open ${title}`}>
        {content}
      </button>
    );
  }
  return <div className={classes}>{content}</div>;
}
