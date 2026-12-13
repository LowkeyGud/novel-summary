import { useState, useRef } from 'react';
import { Dialog } from './Dialog';
import { Button } from './Button';
import { Input } from './Input';
import * as dataService from '../lib/dataService';
import { apiErrorMessage } from '../lib/api';
import { useToast } from './Toast';

export interface SetCoverDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  novelId: number;
  novelTitle: string;
  onCoverUpdated: () => void;
}

export function SetCoverDialog({
  open,
  onOpenChange,
  novelId,
  novelTitle,
  onCoverUpdated,
}: SetCoverDialogProps) {
  const { toast } = useToast();
  const [tab, setTab] = useState<'upload' | 'url'>('upload');
  const [url, setUrl] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleFileUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    const files = fileInputRef.current?.files;
    if (!files || files.length === 0) {
      toast({ variant: 'error', title: 'Please select an image file first' });
      return;
    }
    const file = files[0];
    setSubmitting(true);
    try {
      await dataService.uploadNovelCover(novelId, file);
      toast({ variant: 'success', title: 'Cover image updated' });
      onCoverUpdated();
      onOpenChange(false);
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Failed to upload cover',
        description: apiErrorMessage(err),
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleUrlSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!url.trim()) {
      toast({ variant: 'error', title: 'Please enter a valid image URL' });
      return;
    }
    setSubmitting(true);
    try {
      await dataService.fetchAndSetNovelCover(novelId, url.trim());
      toast({ variant: 'success', title: 'Cover image downloaded and set' });
      onCoverUpdated();
      onOpenChange(false);
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Failed to fetch cover from URL',
        description: apiErrorMessage(err),
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleRemoveCover = async () => {
    setSubmitting(true);
    try {
      await dataService.updateNovel(novelId, { cover_url: '' });
      toast({ variant: 'info', title: 'Cover removed' });
      onCoverUpdated();
      onOpenChange(false);
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Failed to remove cover',
        description: apiErrorMessage(err),
      });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Set Cover: ${novelTitle}`}
      description="Upload an image file or fetch a cover image from the web"
    >
      <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '1rem', borderBottom: '1px solid var(--color-border)' }}>
        <button
          type="button"
          onClick={() => setTab('upload')}
          style={{
            padding: '0.5rem 1rem',
            background: 'none',
            border: 'none',
            borderBottom: tab === 'upload' ? '2px solid var(--color-primary)' : '2px solid transparent',
            color: tab === 'upload' ? 'var(--color-primary)' : 'var(--color-text-muted)',
            fontWeight: 500,
            cursor: 'pointer',
          }}
        >
          Upload File
        </button>
        <button
          type="button"
          onClick={() => setTab('url')}
          style={{
            padding: '0.5rem 1rem',
            background: 'none',
            border: 'none',
            borderBottom: tab === 'url' ? '2px solid var(--color-primary)' : '2px solid transparent',
            color: tab === 'url' ? 'var(--color-primary)' : 'var(--color-text-muted)',
            fontWeight: 500,
            cursor: 'pointer',
          }}
        >
          Fetch from URL
        </button>
      </div>

      {tab === 'upload' ? (
        <form onSubmit={handleFileUpload} style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <div>
            <label style={{ display: 'block', fontSize: '0.85rem', marginBottom: '0.5rem', fontWeight: 500 }}>
              Choose cover file (PNG, JPEG, WEBP)
            </label>
            <input
              ref={fileInputRef}
              type="file"
              aria-label="Cover image file"
              accept="image/png,image/jpeg,image/webp,image/jpg"
              style={{
                display: 'block',
                width: '100%',
                padding: '0.5rem',
                borderRadius: '6px',
                border: '1px solid var(--color-border)',
                background: 'var(--color-bg-secondary)',
              }}
            />
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: '0.5rem' }}>
            <Button variant="danger" type="button" onClick={handleRemoveCover} disabled={submitting}>
              Remove Cover
            </Button>
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <Button variant="secondary" type="button" onClick={() => onOpenChange(false)} disabled={submitting}>
                Cancel
              </Button>
              <Button variant="primary" type="submit" disabled={submitting}>
                {submitting ? 'Uploading…' : 'Save Cover'}
              </Button>
            </div>
          </div>
        </form>
      ) : (
        <form onSubmit={handleUrlSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <Input
            label="Image URL"
            type="url"
            placeholder="https://example.com/cover.jpg"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
          />
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: '0.5rem' }}>
            <Button variant="danger" type="button" onClick={handleRemoveCover} disabled={submitting}>
              Remove Cover
            </Button>
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <Button variant="secondary" type="button" onClick={() => onOpenChange(false)} disabled={submitting}>
                Cancel
              </Button>
              <Button variant="primary" type="submit" disabled={submitting}>
                {submitting ? 'Fetching…' : 'Fetch & Save'}
              </Button>
            </div>
          </div>
        </form>
      )}
    </Dialog>
  );
}
