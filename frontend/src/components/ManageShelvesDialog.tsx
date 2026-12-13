import { useState, useEffect } from 'react';
import type { Collection } from '../../../contracts/entities';
import { Dialog } from './Dialog';
import { Button } from './Button';
import { Input } from './Input';
import * as dataService from '../lib/dataService';
import { apiErrorMessage } from '../lib/api';
import { useToast } from './Toast';

export interface ManageShelvesDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onChanged: () => void;
}

export function ManageShelvesDialog({ open, onOpenChange, onChanged }: ManageShelvesDialogProps) {
  const { toast } = useToast();
  const [collections, setCollections] = useState<Collection[]>([]);
  const [loading, setLoading] = useState(false);
  const [newName, setNewName] = useState('');
  const [newDesc, setNewDesc] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const loadCollections = async () => {
    setLoading(true);
    try {
      const res = await dataService.listCollections();
      setCollections(res.collections);
    } catch {
      // ignore
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open) {
      loadCollections();
      setNewName('');
      setNewDesc('');
    }
  }, [open]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) {
      toast({ variant: 'error', title: 'Shelf name is required' });
      return;
    }
    setSubmitting(true);
    try {
      await dataService.createCollection({
        name: newName.trim(),
        description: newDesc.trim() || undefined,
      });
      toast({ variant: 'success', title: `Shelf "${newName.trim()}" created` });
      setNewName('');
      setNewDesc('');
      await loadCollections();
      onChanged();
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not create shelf',
        description: apiErrorMessage(err),
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async (id: number, name: string) => {
    try {
      await dataService.deleteCollection(id);
      toast({ variant: 'info', title: `Shelf "${name}" deleted` });
      await loadCollections();
      onChanged();
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not delete shelf',
        description: apiErrorMessage(err),
      });
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Manage Shelves / Collections"
      description="Create shelves to organize your novel library."
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: '1.5rem' }}>
        <form onSubmit={handleCreate} style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem', padding: '1rem', background: 'var(--color-bg-secondary)', borderRadius: '6px' }}>
          <h3 style={{ fontSize: '0.95rem', fontWeight: 600, margin: 0 }}>Create New Shelf</h3>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.75rem' }}>
            <Input
              label="Shelf Name"
              placeholder="e.g. Favorites, Cultivation, Sci-Fi"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
            />
            <Input
              label="Description (optional)"
              placeholder="Brief note about this shelf"
              value={newDesc}
              onChange={(e) => setNewDesc(e.target.value)}
            />
          </div>
          <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: '0.25rem' }}>
            <Button variant="primary" type="submit" disabled={submitting || !newName.trim()}>
              {submitting ? 'Creating…' : 'Add Shelf'}
            </Button>
          </div>
        </form>

        <div>
          <h3 style={{ fontSize: '0.95rem', fontWeight: 600, marginBottom: '0.5rem' }}>Existing Shelves</h3>
          {loading ? (
            <p style={{ color: 'var(--color-text-muted)', fontSize: '0.85rem' }}>Loading shelves…</p>
          ) : collections.length === 0 ? (
            <p style={{ color: 'var(--color-text-muted)', fontSize: '0.85rem' }}>No shelves created yet.</p>
          ) : (
            <ul style={{ listStyle: 'none', padding: 0, margin: 0, display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
              {collections.map((col) => (
                <li
                  key={col.id}
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    padding: '0.6rem 0.75rem',
                    background: 'var(--color-bg-secondary)',
                    borderRadius: '6px',
                  }}
                >
                  <div>
                    <span style={{ fontWeight: 600, marginRight: '0.5rem' }}>{col.name}</span>
                    <span style={{ fontSize: '0.75rem', color: 'var(--color-text-muted)' }}>
                      ({col.novel_count ?? 0} {col.novel_count === 1 ? 'novel' : 'novels'})
                    </span>
                    {col.description && (
                      <p style={{ fontSize: '0.8rem', color: 'var(--color-text-muted)', margin: '0.2rem 0 0' }}>
                        {col.description}
                      </p>
                    )}
                  </div>
                  <Button
                    variant="danger"
                    size="sm"
                    onClick={() => handleDelete(col.id, col.name)}
                  >
                    Delete
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </Dialog>
  );
}
