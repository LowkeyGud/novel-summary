import { useState, useRef } from 'react';
import type { ImportNovelResponse } from '../../../contracts/entities';
import { Dialog } from './Dialog';
import { Button } from './Button';
import { Input } from './Input';
import * as dataService from '../lib/dataService';
import { apiErrorMessage } from '../lib/api';
import { useToast } from './Toast';

export interface ImportNovelDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onImported: (result: ImportNovelResponse) => void;
}

export function ImportNovelDialog({ open, onOpenChange, onImported }: ImportNovelDialogProps) {
  const { toast } = useToast();
  const [fileType, setFileType] = useState<'epub' | 'txt'>('epub');
  const [title, setTitle] = useState('');
  const [author, setAuthor] = useState('');
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const files = fileInputRef.current?.files;
    if (!files || files.length === 0) {
      toast({ variant: 'error', title: 'Please select an EPUB or TXT file to import' });
      return;
    }

    const file = files[0];
    setImporting(true);
    setError(null);

    try {
      let res: ImportNovelResponse;
      if (fileType === 'epub') {
        res = await dataService.importEpub(file, title.trim() || undefined, author.trim() || undefined);
      } else {
        res = await dataService.importTxt(file, title.trim() || undefined, author.trim() || undefined);
      }

      toast({
        variant: 'success',
        title: `Imported "${res.title}"`,
        description: `Successfully parsed ${res.chapter_count} chapters (${res.total_words.toLocaleString()} words).`,
      });

      onImported(res);
      onOpenChange(false);
      setTitle('');
      setAuthor('');
    } catch (err: unknown) {
      const msg = apiErrorMessage(err);
      setError(msg);
      toast({
        variant: 'error',
        title: 'Import failed',
        description: msg,
      });
    } finally {
      setImporting(false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Import Novel (EPUB / TXT)"
      description="Import an existing novel file from your computer for reading and AI summarization."
    >
      <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
        <div style={{ display: 'flex', gap: '0.5rem', borderBottom: '1px solid var(--color-border)', paddingBottom: '0.5rem' }}>
          <button
            type="button"
            onClick={() => setFileType('epub')}
            style={{
              padding: '0.4rem 0.8rem',
              background: fileType === 'epub' ? 'var(--color-primary)' : 'transparent',
              color: fileType === 'epub' ? 'var(--on-accent)' : 'var(--color-text)',
              border: 'none',
              borderRadius: '4px',
              cursor: 'pointer',
              fontWeight: 500,
            }}
          >
            EPUB E-Book (.epub)
          </button>
          <button
            type="button"
            onClick={() => setFileType('txt')}
            style={{
              padding: '0.4rem 0.8rem',
              background: fileType === 'txt' ? 'var(--color-primary)' : 'transparent',
              color: fileType === 'txt' ? 'var(--on-accent)' : 'var(--color-text)',
              border: 'none',
              borderRadius: '4px',
              cursor: 'pointer',
              fontWeight: 500,
            }}
          >
            Plain Text (.txt)
          </button>
        </div>

        <div>
          <label style={{ display: 'block', fontSize: '0.85rem', marginBottom: '0.4rem', fontWeight: 500 }}>
            Select {fileType.toUpperCase()} File
          </label>
          <input
            ref={fileInputRef}
            type="file"
            aria-label="Novel file to import"
            accept={fileType === 'epub' ? '.epub,application/epub+zip' : '.txt,text/plain'}
            style={{
              display: 'block',
              width: '100%',
              padding: '0.5rem',
              borderRadius: '6px',
              border: '1px solid var(--color-border)',
              background: 'var(--color-bg-secondary)',
            }}
          />
          <p style={{ fontSize: '0.75rem', color: 'var(--color-text-muted)', marginTop: '0.25rem' }}>
            {fileType === 'epub'
              ? 'NovelSummary will extract chapters, table of contents, and embedded cover art.'
              : 'Chapters will be automatically split by headings (Chapter 1, Chapter 2, etc.) or length.'}
          </p>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.75rem' }}>
          <Input
            label="Title Override (optional)"
            placeholder={fileType === 'epub' ? 'Auto-detected from EPUB' : 'My Imported Novel'}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
          <Input
            label="Author Override (optional)"
            placeholder="Author name"
            value={author}
            onChange={(e) => setAuthor(e.target.value)}
          />
        </div>

        {error && (
          <p style={{ color: 'var(--danger-fg)', fontSize: '0.85rem', margin: 0 }}>
            {error}
          </p>
        )}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '0.5rem', marginTop: '0.5rem' }}>
          <Button variant="secondary" type="button" onClick={() => onOpenChange(false)} disabled={importing}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" disabled={importing}>
            {importing ? 'Importing & Parsing…' : 'Import Novel'}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
