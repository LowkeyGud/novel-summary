import { Dialog } from './Dialog';
import { Button } from './Button';

export interface WhatsNewDialogProps {
  open: boolean;
  onClose: () => void;
}

export function WhatsNewDialog({ open, onClose }: WhatsNewDialogProps) {
  return (
    <Dialog
      open={open}
      onOpenChange={(isOpen) => {
        if (!isOpen) onClose();
      }}
      title="What's new in NovelSummary"
      description="Round 2 highlights — calmer library, faster controls, and better diagnostics."
      footer={
        <Button variant="primary" onClick={onClose}>
          Got it
        </Button>
      }
    >
      <ul style={{ margin: 0, paddingLeft: 18, display: 'grid', gap: 8, fontSize: 'var(--text-sm)' }}>
        <li>
          <strong>Collapsible sidebar &amp; top bar:</strong> Quick breadcrumbs, global{' '}
          <kbd>Ctrl+K</kbd> command palette trigger, and live Queue activity badge.
        </li>
        <li>
          <strong>False-alarm quota escape:</strong> One-click{' '}
          <em>&ldquo;Ignore pattern and resume&rdquo;</em> right on paused Queue jobs.
        </li>
        <li>
          <strong>Browser &amp; Self-check settings:</strong> Pick separate browsers for scraping
          and AI automation, validate them live, and run system self-checks.
        </li>
        <li>
          <strong>Accessible primitives &amp; reduced motion:</strong> Radix UI controls and
          <code>prefers-reduced-motion</code> support across all 4 themes.
        </li>
      </ul>
    </Dialog>
  );
}
