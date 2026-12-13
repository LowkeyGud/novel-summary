import { Component, type ErrorInfo, type ReactNode } from 'react';
import * as dataService from '../lib/dataService';
import { Button } from './Button';

interface Props {
  children: ReactNode;
  fallbackTitle?: string;
}

interface State {
  hasError: boolean;
  error: Error | null;
  copied: boolean;
}

export class ErrorBoundary extends Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = { hasError: false, error: null, copied: false };
  }

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error, copied: false };
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo): void {
    console.error('Unhandled React Error:', error, errorInfo);
  }

  componentDidMount(): void {
    window.addEventListener('error', this.handleWindowError);
    window.addEventListener('unhandledrejection', this.handleUnhandledRejection);
  }

  componentWillUnmount(): void {
    window.removeEventListener('error', this.handleWindowError);
    window.removeEventListener('unhandledrejection', this.handleUnhandledRejection);
  }

  handleWindowError = (event: ErrorEvent): void => {
    console.error('Global window error:', event.error ?? event.message);
  };

  handleUnhandledRejection = (event: PromiseRejectionEvent): void => {
    console.error('Unhandled Promise rejection:', event.reason);
  };

  handleReset = (): void => {
    this.setState({ hasError: false, error: null, copied: false });
  };

  handleReload = (): void => {
    window.location.reload();
  };

  handleCopyDiagnostics = async (): Promise<void> => {
    try {
      let sidecarInfo: unknown = 'unreachable';
      try {
        sidecarInfo = await dataService.getDiagnostics();
      } catch (err) {
        sidecarInfo = { error: String(err) };
      }

      const bundle = {
        timestamp: new Date().toISOString(),
        client: {
          userAgent: typeof navigator !== 'undefined' ? navigator.userAgent : 'unknown',
          url: typeof window !== 'undefined' ? window.location.href : 'unknown',
          error: this.state.error
            ? {
                name: this.state.error.name,
                message: this.state.error.message,
                stack: this.state.error.stack,
              }
            : null,
        },
        sidecar: sidecarInfo,
      };

      await navigator.clipboard.writeText(JSON.stringify(bundle, null, 2));
      this.setState({ copied: true });
      setTimeout(() => this.setState({ copied: false }), 3000);
    } catch (clipErr) {
      console.error('Failed to copy diagnostics:', clipErr);
    }
  };

  render(): ReactNode {
    if (this.state.hasError) {
      return (
        <div className="error-boundary-container" style={{ padding: '2rem', maxWidth: '640px', margin: '4rem auto', textAlign: 'center' }}>
          <h2 style={{ fontSize: '1.5rem', marginBottom: '1rem', color: 'var(--danger-fg)' }}>
            {this.props.fallbackTitle ?? 'Something went wrong'}
          </h2>
          <p style={{ color: 'var(--color-text-muted)', marginBottom: '1.5rem' }}>
            An unexpected error occurred in the user interface.
          </p>
          {this.state.error && (
            <pre
              style={{
                textAlign: 'left',
                background: 'var(--surface-2)',
                padding: '1rem',
                borderRadius: '6px',
                fontSize: '0.85rem',
                overflowX: 'auto',
                marginBottom: '1.5rem',
                color: 'var(--color-text)',
              }}
            >
              {this.state.error.message}
            </pre>
          )}
          <div style={{ display: 'flex', gap: '0.75rem', justifyContent: 'center', flexWrap: 'wrap' }}>
            <Button variant="secondary" onClick={this.handleReset}>
              Try Again
            </Button>
            <Button variant="secondary" onClick={() => void this.handleCopyDiagnostics()}>
              {this.state.copied ? 'Copied diagnostics!' : 'Copy diagnostics'}
            </Button>
            <Button variant="primary" onClick={this.handleReload}>
              Reload App
            </Button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
