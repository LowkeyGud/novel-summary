/**
 * EditNovelDialog — title, author and cover image for one novel (reader v4).
 *
 * The cover is a URL: the SIDECAR downloads it (never the WebView), validates
 * that it is really a raster image, caps it at 8 MB and stores it in the app
 * data directory. That is why a 403/hotlink-protected URL reports a clean
 * message here instead of silently rendering nothing.
 *
 * The live preview below the field is best-effort (a direct <img>): it may
 * fail for hotlink-protected URLs even though the sidecar would succeed, so a
 * failed preview is only a hint, never a save blocker.
 */

import { useEffect, useState, useRef } from 'react';
import type { Collection, NovelWithProgress } from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { apiErrorMessage } from '../lib/api';
import { Button } from './Button';
import { Dialog } from './Dialog';
import { Input } from './Input';
import { Select } from './Select';
import { NovelCover } from './NovelCover';

export interface EditNovelDialogProps {
  novel: NovelWithProgress;
  open: boolean;
  onClose: () => void;
  /** Called after a successful save so the app can refresh the detail. */
  onSaved: () => void;
}

const STATUS_OPTIONS = [
  { value: 'reading', label: 'Reading' },
  { value: 'on_hold', label: 'On Hold' },
  { value: 'completed', label: 'Completed' },
];

export function EditNovelDialog({ novel, open, onClose, onSaved }: EditNovelDialogProps) {
  const [title, setTitle] = useState(novel.title);
  const [author, setAuthor] = useState(novel.author ?? '');
  const [status, setStatus] = useState<string>(novel.status ?? 'reading');
  const [tagsInput, setTagsInput] = useState<string>((novel.tags ?? []).join(', '));
  const [coverUrl, setCoverUrl] = useState('');
  const [allCollections, setAllCollections] = useState<Collection[]>([]);
  const [selectedCollections, setSelectedCollections] = useState<number[]>(novel.collections ?? []);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [previewBroken, setPreviewBroken] = useState(false);
  const coverFileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    setTitle(novel.title);
    setAuthor(novel.author ?? '');
    setStatus(novel.status ?? 'reading');
    setTagsInput((novel.tags ?? []).join(', '));
    setCoverUrl('');
    setSelectedCollections(novel.collections ?? []);
    setError(null);
    setPreviewBroken(false);

    dataService
      .listCollections()
      .then((res) => setAllCollections(res.collections))
      .catch(() => {});
  }, [novel, open]);

  async function handleSave() {
    if (saving) return;
    setSaving(true);
    setError(null);
    try {
      const parsedTags = tagsInput
        .split(',')
        .map((t) => t.trim())
        .filter((t) => t.length > 0);

      await dataService.updateNovel(novel.id, {
        title: title.trim(),
        author: author.trim(),
        status: status as 'reading' | 'on_hold' | 'completed',
        tags: parsedTags,
        ...(coverUrl.trim() === '' ? {} : { cover_url: coverUrl.trim() }),
      });

      // If user chose a local file for cover, upload it now
      const files = coverFileRef.current?.files;
      if (files && files.length > 0) {
        await dataService.uploadNovelCover(novel.id, files[0]);
      }

      // Update collections/shelves
      await dataService.setNovelCollections(novel.id, selectedCollections);

      onSaved();
      onClose();
    } catch (err: unknown) {
      setError(apiErrorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  async function handleRemoveCover() {
    if (saving) return;
    setSaving(true);
    setError(null);
    try {
      await dataService.updateNovel(novel.id, { cover_url: '' });
      onSaved();
      onClose();
    } catch (err: unknown) {
      setError(apiErrorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  const toggleCollection = (id: number) => {
    setSelectedCollections((prev) =>
      prev.includes(id) ? prev.filter((c) => c !== id) : [...prev, id],
    );
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && !saving) onClose();
      }}
      title="Edit novel"
      description="Change the title, author or cover image."
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button variant="primary" onClick={() => void handleSave()} disabled={saving}>
            {saving ? 'Saving…' : 'Save changes'}
          </Button>
        </>
      }
    >
      <div className="dialog-form">
        <div className="edit-novel__cover-row">
          <NovelCover novelId={novel.id} title={title || novel.title} className="novel-cover--edit" />
          <div className="edit-novel__cover-hint">
            <span className="field__label">Current cover</span>
            <span className="muted">
              Paste an image URL (PNG, JPEG, WebP or GIF, max 8 MB) to replace it.
            </span>
            {novel.cover_path !== null && (
              <Button variant="ghost" size="sm" onClick={() => void handleRemoveCover()} disabled={saving}>
                Remove cover
              </Button>
            )}
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.75rem' }}>
          <Input
            label="Cover image URL"
            value={coverUrl}
            placeholder="https://example.com/cover.jpg"
            onChange={(e) => {
              setCoverUrl(e.target.value);
              setPreviewBroken(false);
            }}
          />
          <div>
            <label style={{ display: 'block', fontSize: '0.85rem', marginBottom: '0.35rem', fontWeight: 500 }}>
              Or upload cover file
            </label>
            <input
              ref={coverFileRef}
              type="file"
              aria-label="Or upload cover file"
              accept="image/png,image/jpeg,image/webp,image/jpg"
              style={{
                display: 'block',
                width: '100%',
                padding: '0.4rem',
                borderRadius: '6px',
                border: '1px solid var(--color-border)',
                background: 'var(--color-bg-secondary)',
                fontSize: '0.85rem',
              }}
            />
          </div>
        </div>
        {coverUrl.trim() !== '' && !previewBroken && (
          <img
            className="edit-novel__preview"
            src={coverUrl.trim()}
            alt="Cover preview"
            onError={() => setPreviewBroken(true)}
          />
        )}
        {coverUrl.trim() !== '' && previewBroken && (
          <p className="field__hint muted">
            The preview could not load here (the image may block hotlinking). Saving may still
            work — the app downloads it itself.
          </p>
        )}

        <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', gap: '0.75rem' }}>
          <Input
            label="Title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={300}
          />
          <Select
            label="Status"
            value={status}
            onValueChange={setStatus}
            options={STATUS_OPTIONS}
          />
        </div>

        <Input
          label="Author"
          value={author}
          placeholder="Unknown author"
          onChange={(e) => setAuthor(e.target.value)}
          maxLength={200}
        />

        <Input
          label="Tags (comma-separated)"
          value={tagsInput}
          placeholder="e.g. fantasy, action, reincarnation"
          onChange={(e) => setTagsInput(e.target.value)}
        />

        {allCollections.length > 0 && (
          <div>
            <label style={{ display: 'block', fontSize: '0.85rem', marginBottom: '0.35rem', fontWeight: 500 }}>
              Shelves / Collections
            </label>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', maxHeight: '100px', overflowY: 'auto', padding: '0.5rem', background: 'var(--color-bg-secondary)', borderRadius: '6px' }}>
              {allCollections.map((col) => {
                const checked = selectedCollections.includes(col.id);
                return (
                  <button
                    key={col.id}
                    type="button"
                    onClick={() => toggleCollection(col.id)}
                    style={{
                      padding: '0.25rem 0.6rem',
                      borderRadius: '14px',
                      border: checked ? '1px solid var(--color-primary)' : '1px solid var(--color-border)',
                      background: checked ? 'var(--color-primary)' : 'transparent',
                      color: checked ? 'var(--on-accent)' : 'var(--color-text)',
                      fontSize: '0.8rem',
                      cursor: 'pointer',
                    }}
                  >
                    {col.name} {checked ? '✓' : '+'}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {error !== null && (
          <p className="field__error" role="alert">
            {error}
          </p>
        )}
      </div>
    </Dialog>
  );
}
