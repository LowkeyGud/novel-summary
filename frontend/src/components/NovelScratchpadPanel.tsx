import { useEffect, useState } from 'react';
import type { Novel } from '../../../contracts/entities';
import { Button, Card, SettingRow } from './ui';

export interface NovelScratchpadPanelProps {
  novel: Novel;
  onSaveScratchpad: (text: string) => void;
  onSaveDefaults: (defaults: {
    default_preset_id: string | null;
    default_language: string | null;
  }) => void;
  onExportState: () => void;
  onImportStateFile: (file: File) => void;
  isSaving?: boolean;
}

export function NovelScratchpadPanel({
  novel,
  onSaveScratchpad,
  onSaveDefaults,
  onExportState,
  onImportStateFile,
  isSaving = false,
}: NovelScratchpadPanelProps) {
  const [scratchpad, setScratchpad] = useState(novel.story_so_far ?? '');
  const [language, setLanguage] = useState(novel.default_language ?? novel.language ?? 'en');

  useEffect(() => {
    setScratchpad(novel.story_so_far ?? '');
    setLanguage(novel.default_language ?? novel.language ?? 'en');
  }, [novel]);

  return (
    <div className="detail__scratchpad-stack">
      <Card>
        <div className="detail__panel-head">
          <h4>Story so far (local scratchpad)</h4>
          <Button
            size="sm"
            variant="primary"
            disabled={isSaving}
            onClick={() => onSaveScratchpad(scratchpad)}
          >
            Save notes
          </Button>
        </div>
        <p className="detail__muted-hint">
          Plain markdown stored locally in SQLite. Never sent to any AI.
        </p>
        <textarea
          className="detail__scratchpad-textarea"
          rows={6}
          value={scratchpad}
          onChange={(e) => setScratchpad(e.target.value)}
          placeholder="Keep track of characters, factions, arcs, or reminders..."
          aria-label="Story so far scratchpad"
        />
      </Card>

      <Card>
        <div className="detail__panel-head">
          <h4>Per-novel scrape &amp; summary defaults</h4>
          <Button
            size="sm"
            variant="secondary"
            disabled={isSaving}
            onClick={() =>
              onSaveDefaults({
                // Per-novel presets were removed; always clear the column.
                default_preset_id: null,
                default_language: language.trim() || null,
              })
            }
          >
            Save defaults
          </Button>
        </div>
        <SettingRow
          label="Language"
          description="Target summary language"
          control={
            <input
              className="detail__inline-input"
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              placeholder="en"
              aria-label="Default summary language"
            />
          }
        />
      </Card>

      <Card>
        <div className="detail__panel-head">
          <h4>Reading state backup (JSON)</h4>
          <div className="detail__action-row">
            <Button size="sm" variant="secondary" onClick={onExportState}>
              Export JSON
            </Button>
            <label className="detail__file-btn">
              Import JSON
              <input
                type="file"
                accept="application/json,.json"
                hidden
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) onImportStateFile(file);
                  e.currentTarget.value = '';
                }}
              />
            </label>
          </div>
        </div>
        <p className="detail__muted-hint">
          Exports read flags, stars, chapter notes, and your Story so far scratchpad.
        </p>
      </Card>
    </div>
  );
}
