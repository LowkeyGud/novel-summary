import { useState, useEffect, useRef } from 'react';
import type { BackupInfo } from '../../../contracts/entities';
import { Button } from './Button';
import { Checkbox } from './Checkbox';
import * as dataService from '../lib/dataService';
import { apiErrorMessage } from '../lib/api';
import { useToast } from './Toast';

export function BackupPanel() {
  const { toast } = useToast();
  const [includeCache, setIncludeCache] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const [backups, setBackups] = useState<BackupInfo[]>([]);
  const [lastWeeklyAt, setLastWeeklyAt] = useState<string | null>(null);
  const [loadingBackups, setLoadingBackups] = useState(false);
  const restoreFileRef = useRef<HTMLInputElement>(null);

  const loadBackups = async () => {
    if (typeof dataService.listBackups !== 'function') return;
    setLoadingBackups(true);
    try {
      const res = await dataService.listBackups();
      setBackups(res.backups);
      setLastWeeklyAt(res.last_weekly_backup_at ?? null);
    } catch {
      // degrade gracefully
    } finally {
      setLoadingBackups(false);
    }
  };

  useEffect(() => {
    loadBackups();
  }, []);

  const handleExport = async () => {
    if (exporting) return;
    setExporting(true);
    try {
      const blob = await dataService.exportBackup(includeCache);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      const timestamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
      a.href = url;
      a.download = `novel-summary-backup-${timestamp}.zip`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);

      toast({
        variant: 'success',
        title: 'Backup exported',
        description: 'Saved library database and settings as zip.',
      });
      await loadBackups();
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Export backup failed',
        description: apiErrorMessage(err),
      });
    } finally {
      setExporting(false);
    }
  };

  const handleRestore = async (e: React.FormEvent) => {
    e.preventDefault();
    const files = restoreFileRef.current?.files;
    if (!files || files.length === 0) {
      toast({ variant: 'error', title: 'Please select a backup zip file first' });
      return;
    }
    const file = files[0];
    if (!window.confirm('Restoring a backup will overwrite your current library database and settings. Continue?')) {
      return;
    }

    setRestoring(true);
    try {
      const res = await dataService.restoreBackup(file);
      toast({
        variant: 'success',
        title: 'Library restored',
        description: `${res.message} (schema v${res.restored_version}). Reloading app…`,
      });
      setTimeout(() => {
        window.location.reload();
      }, 1500);
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Restore failed',
        description: apiErrorMessage(err),
      });
    } finally {
      setRestoring(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '1.5rem' }}>
      <p className="field__hint" style={{ margin: 0 }}>
        Export or restore your entire novel library, chapter text, summaries, glossaries,
        and settings as a single version-stamped zip archive.
      </p>

      {/* Export Section */}
      <div style={{ padding: '1rem', background: 'var(--color-bg-secondary)', borderRadius: '6px' }}>
        <h3 style={{ fontSize: '0.95rem', fontWeight: 600, margin: '0 0 0.5rem 0' }}>
          One-Click Library Export
        </h3>
        <p style={{ fontSize: '0.85rem', color: 'var(--color-text-muted)', marginBottom: '0.75rem' }}>
          Creates a point-in-time backup containing your SQLite database, configuration files, and covers.
        </p>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '1rem' }}>
          <Checkbox
            label="Include cached files in zip"
            checked={includeCache}
            onCheckedChange={setIncludeCache}
            description="Includes raw scraper HTML and transient summaries"
          />
          <Button variant="primary" onClick={() => void handleExport()} disabled={exporting}>
            {exporting ? 'Exporting…' : 'Export Backup (.zip)'}
          </Button>
        </div>
      </div>

      {/* Restore Section */}
      <div style={{ padding: '1rem', background: 'var(--color-bg-secondary)', borderRadius: '6px' }}>
        <h3 style={{ fontSize: '0.95rem', fontWeight: 600, margin: '0 0 0.5rem 0' }}>
          Restore Library from Backup
        </h3>
        <p style={{ fontSize: '0.85rem', color: 'var(--color-text-muted)', marginBottom: '0.75rem' }}>
          Upload a previously exported NovelSummary backup zip file.
        </p>
        <form onSubmit={handleRestore} style={{ display: 'flex', gap: '1rem', alignItems: 'flex-end', flexWrap: 'wrap' }}>
          <div style={{ flex: 1, minWidth: '220px' }}>
            <label style={{ display: 'block', fontSize: '0.8rem', fontWeight: 500, marginBottom: '0.35rem' }}>
              Select Backup Zip
            </label>
            <input
              ref={restoreFileRef}
              type="file"
              aria-label="Backup archive to restore"
              accept=".zip,application/zip"
              style={{
                display: 'block',
                width: '100%',
                padding: '0.45rem',
                borderRadius: '6px',
                border: '1px solid var(--color-border)',
                background: 'var(--color-surface)',
                fontSize: '0.85rem',
              }}
            />
          </div>
          <Button variant="danger" type="submit" disabled={restoring}>
            {restoring ? 'Restoring…' : 'Restore Library'}
          </Button>
        </form>
      </div>

      {/* Weekly backups info */}
      <div>
        <h3 style={{ fontSize: '0.95rem', fontWeight: 600, margin: '0 0 0.5rem 0' }}>
          Automatic Backups
        </h3>
        <p style={{ fontSize: '0.85rem', color: 'var(--color-text-muted)', margin: '0 0 0.75rem 0' }}>
          {lastWeeklyAt
            ? `Last automatic weekly backup: ${new Date(lastWeeklyAt).toLocaleString()}`
            : 'NovelSummary automatically creates a weekly backup of your database.'}
        </p>
        {loadingBackups ? (
          <p style={{ fontSize: '0.8rem', color: 'var(--color-text-muted)' }}>Loading backup records…</p>
        ) : backups.length > 0 ? (
          <ul style={{ listStyle: 'none', padding: 0, margin: 0, display: 'flex', flexDirection: 'column', gap: '0.4rem' }}>
            {backups.map((b) => (
              <li
                key={b.filename}
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  padding: '0.5rem 0.75rem',
                  background: 'var(--color-bg-secondary)',
                  borderRadius: '4px',
                  fontSize: '0.85rem',
                }}
              >
                <span>
                  <strong>{b.filename}</strong> (v{b.version})
                </span>
                <span style={{ color: 'var(--color-text-muted)' }}>
                  {(b.size_bytes / 1024).toFixed(1)} KB · {new Date(b.created_at).toLocaleDateString()}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p style={{ fontSize: '0.8rem', color: 'var(--color-text-muted)' }}>No local backups found on disk yet.</p>
        )}
      </div>
    </div>
  );
}
