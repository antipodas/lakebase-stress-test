import { Component, type ErrorInfo, type ReactNode } from 'react';

interface Props {
  children: ReactNode;
  /** Change this (e.g. to the route path) to reset the boundary on navigation. */
  resetKey?: string;
}
interface State {
  error: Error | null;
}

/**
 * Catches render/runtime errors in a page subtree and shows a recoverable
 * message instead of unmounting the whole app to a blank screen. Resets when
 * `resetKey` changes (route navigation).
 */
export default class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // Surface to the console for diagnosis; never blank the UI.
    console.error('Page error caught by ErrorBoundary:', error, info.componentStack);
  }

  componentDidUpdate(prev: Props) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) {
      this.setState({ error: null });
    }
  }

  render() {
    if (this.state.error) {
      return (
        <div style={{ padding: 40, maxWidth: 720 }}>
          <div className="section-title" style={{ color: 'var(--accent, #B22222)' }}>
            This view hit an error
          </div>
          <p className="muted" style={{ marginTop: 8 }}>
            The rest of the app is still working, pick another tab, or reload. The
            error below is also in the browser console.
          </p>
          <pre
            style={{
              marginTop: 16,
              padding: 16,
              borderRadius: 8,
              background: 'var(--surface-2, rgba(0,0,0,0.06))',
              overflowX: 'auto',
              fontSize: 12,
              whiteSpace: 'pre-wrap',
            }}
          >
            {this.state.error.message}
          </pre>
          <button className="btn btn-sm" style={{ marginTop: 16 }} onClick={() => this.setState({ error: null })}>
            Try again
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
