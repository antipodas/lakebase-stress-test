import { useCallback, useEffect, useRef, useState } from 'react';
import { getDataSource, onDataSourceChange, type DataSource } from './api';

/** Fetch-on-mount hook with loading/error state and manual refetch. */
export function useAsync<T>(
  fn: (signal: AbortSignal) => Promise<T>,
  deps: unknown[] = []
): { data: T | null; loading: boolean; error: string | null; refetch: () => void } {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);

  const refetch = useCallback(() => setNonce((n) => n + 1), []);

  useEffect(() => {
    const ctrl = new AbortController();
    setLoading(true);
    setError(null);
    fn(ctrl.signal)
      .then((d) => {
        if (!ctrl.signal.aborted) setData(d);
      })
      .catch((e) => {
        if ((e as Error).name !== 'AbortError') setError((e as Error).message);
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false);
      });
    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nonce]);

  return { data, loading, error, refetch };
}

/** Poll a fetcher on an interval while `active`. */
export function usePoll<T>(
  fn: (signal: AbortSignal) => Promise<T>,
  intervalMs: number,
  active: boolean,
  deps: unknown[] = []
): { data: T | null; loading: boolean } {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const timer = useRef<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    const ctrl = new AbortController();

    const tick = async () => {
      try {
        const d = await fn(ctrl.signal);
        if (!cancelled) {
          setData(d);
          setLoading(false);
        }
      } catch {
        /* keep previous */
      }
    };

    tick();
    if (active) {
      timer.current = window.setInterval(tick, intervalMs);
    }
    return () => {
      cancelled = true;
      ctrl.abort();
      if (timer.current) window.clearInterval(timer.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, intervalMs, ...deps]);

  return { data, loading };
}

/** Subscribe to the live/mock data-source signal from the api client. */
export function useDataSource(): DataSource {
  const [src, setSrc] = useState<DataSource>(getDataSource());
  useEffect(() => onDataSourceChange(setSrc), []);
  return src;
}
