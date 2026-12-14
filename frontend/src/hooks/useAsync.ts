import { useCallback, useEffect, useState } from "react";

export interface AsyncState<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
}

interface Settled<T> {
  key: string;
  data: T | null;
  error: string | null;
}

/**
 * Run an async loader whenever `deps` change (deps must be JSON-serialisable primitives).
 * `loading` is derived: true until the result for the current deps has arrived. Data from the
 * previous deps stays visible while reloading, and results from stale calls are ignored.
 */
export function useAsync<T>(loader: () => Promise<T>, deps: unknown[]): AsyncState<T> {
  const [tick, setTick] = useState(0);
  const key = JSON.stringify([deps, tick]);
  const [settled, setSettled] = useState<Settled<T> | null>(null);
  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    let alive = true;
    loader().then(
      (data) => alive && setSettled({ key, data, error: null }),
      (e: unknown) =>
        alive && setSettled((prev) => ({ key, data: prev?.data ?? null, error: e instanceof Error ? e.message : String(e) })),
    );
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const current = settled?.key === key;
  return {
    data: settled?.data ?? null,
    error: current ? settled.error : null,
    loading: !current,
    reload,
  };
}
