import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { ToastProvider, useToast } from './Toast';

type ToastOptions = Parameters<ReturnType<typeof useToast>['toast']>[0];

/**
 * Harness: one button per toast configuration, named fire-0, fire-1, … —
 * clicking fires that toast. Radix renders toasts into a body portal, so
 * plain screen queries work.
 */
function Harness({ optionsList }: { optionsList: ToastOptions[] }) {
  const { toast } = useToast();
  return (
    <>
      {optionsList.map((options, index) => (
        <button key={index} onClick={() => toast(options)}>
          fire-{index}
        </button>
      ))}
    </>
  );
}

function fireToast(index: number, times = 1) {
  for (let i = 0; i < times; i += 1) {
    fireEvent.click(screen.getByRole('button', { name: `fire-${index}` }));
  }
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  cleanup();
  document.body.textContent = '';
});

describe('ToastProvider error dedup', () => {
  it('shows an identical error only once within the 3 s window', () => {
    render(
      <ToastProvider>
        <Harness
          optionsList={[
            { variant: 'error', title: 'Could not save settings', description: 'boom' },
          ]}
        />
      </ToastProvider>,
    );
    fireToast(0, 3);
    expect(screen.getAllByText('Could not save settings')).toHaveLength(1);
  });

  it('shows the error again once 3 s have passed since the shown one', () => {
    render(
      <ToastProvider>
        <Harness
          optionsList={[
            { variant: 'error', title: 'Could not save settings', description: 'boom' },
          ]}
        />
      </ToastProvider>,
    );
    fireToast(0, 2);
    expect(screen.getAllByText('Could not save settings')).toHaveLength(1);
    vi.advanceTimersByTime(3100);
    fireToast(0, 1);
    expect(screen.getAllByText('Could not save settings')).toHaveLength(2);
  });

  it('a different description is a different message (both shown)', () => {
    render(
      <ToastProvider>
        <Harness
          optionsList={[
            { variant: 'error', title: 'Failed' },
            { variant: 'error', title: 'Failed', description: 'other' },
          ]}
        />
      </ToastProvider>,
    );
    fireToast(0);
    fireToast(1);
    expect(screen.getAllByText('Failed')).toHaveLength(2);
  });

  it('dedup does not touch non-error variants', () => {
    render(
      <ToastProvider>
        <Harness optionsList={[{ variant: 'success', title: 'Job created' }]} />
      </ToastProvider>,
    );
    fireToast(0, 2);
    expect(screen.getAllByText('Job created')).toHaveLength(2);
  });
});
