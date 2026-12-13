import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClientProvider } from '@tanstack/react-query';
import App from './App';
import { ToastProvider } from './components/Toast';
import { ErrorBoundary } from './components/ErrorBoundary';
import { queryClient } from './lib/queryClient';
// Fonts (boot speed, docs/perf/BOOT.md): latin subsets only, per weight —
// the default fontsource index imports every subset (greek, cyrillic,
// latin-ext) plus woff fallbacks. fontsource sets font-display: swap, so
// text paints with the fallback face and swaps when the subset arrives.
// --font-sans (Inter) intentionally stays a system-ui fallback: importing
// it would add bytes for a face the OS already ships.
import '@fontsource/literata/latin-400.css';
import '@fontsource/literata/latin-700.css';
import '@fontsource/atkinson-hyperlegible/latin-400.css';
import './i18n';
import './styles/tokens.css';
import './styles/base.css';
import './components/ui/ui.css';
import './app.css';
import './styles/views.css';
import './styles/reader.css';

const rootElement = document.getElementById('root');
if (!rootElement) {
  throw new Error('Missing #root element in index.html');
}

createRoot(rootElement).render(
  <StrictMode>
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <ToastProvider>
          <App />
        </ToastProvider>
      </QueryClientProvider>
    </ErrorBoundary>
  </StrictMode>,
);
