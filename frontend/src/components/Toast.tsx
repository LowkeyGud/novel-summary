import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import * as ToastPrimitive from '@radix-ui/react-toast';
import { cx } from '../lib/cx';

export type ToastVariant = 'info' | 'success' | 'warning' | 'error';

export interface ToastOptions {
  title: string;
  description?: string;
  variant?: ToastVariant;
}

interface ToastItem extends ToastOptions {
  id: number;
}

export interface ToastContextValue {
  toast: (options: ToastOptions) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

/**
 * Identical error toasts inside this window collapse to one (Phase 4-C).
 * The window is measured from the last SHOWN error, not refreshed by
 * suppressed ones — a problem recurring every 2 s keeps surfacing roughly
 * once per 3 s instead of hiding forever behind the first toast.
 */
const ERROR_DEDUP_WINDOW_MS = 3000;

/** Wrap the app once; views call `const { toast } = useToast()`. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const counter = useRef(0);
  const lastShownError = useRef<{ key: string; at: number } | null>(null);

  const dismiss = useCallback((id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const toast = useCallback((options: ToastOptions) => {
    if ((options.variant ?? 'info') === 'error') {
      const key = `${options.title}\n${options.description ?? ''}`;
      const now = Date.now();
      const last = lastShownError.current;
      if (last !== null && last.key === key && now - last.at < ERROR_DEDUP_WINDOW_MS) {
        return; // identical error already on screen — swallow the repeat
      }
      lastShownError.current = { key, at: now };
    }
    counter.current += 1;
    const item: ToastItem = { id: counter.current, ...options };
    setToasts((prev) => [...prev, item]);
  }, []);

  const contextValue = useMemo<ToastContextValue>(() => ({ toast }), [toast]);

  return (
    <ToastContext.Provider value={contextValue}>
      <ToastPrimitive.Provider swipeDirection="right">
        {children}
        {toasts.map((item) => (
          <ToastPrimitive.Root
            key={item.id}
            className={cx('toast', `toast--${item.variant ?? 'info'}`)}
            open
            duration={item.variant === 'error' ? 7000 : 4500}
            onOpenChange={(open) => {
              if (!open) dismiss(item.id);
            }}
          >
            <ToastPrimitive.Title className="toast__title">{item.title}</ToastPrimitive.Title>
            {item.description && (
              <ToastPrimitive.Description className="toast__desc">
                {item.description}
              </ToastPrimitive.Description>
            )}
          </ToastPrimitive.Root>
        ))}
        <ToastPrimitive.Viewport className="toast-viewport" />
      </ToastPrimitive.Provider>
    </ToastContext.Provider>
  );
}

/** Access the toast emitter. Must be used inside <ToastProvider>. */
export function useToast(): ToastContextValue {
  const context = useContext(ToastContext);
  if (!context) {
    throw new Error('useToast must be used within a ToastProvider');
  }
  return context;
}
