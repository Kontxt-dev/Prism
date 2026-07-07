"use client";

import { useEffect, useRef, useState } from "react";
import { formatApiError } from "@/lib/api-client";

export function useAsyncData<T>(
  loader: () => Promise<T>,
  deps: unknown[] = [],
): {
  data: T | null;
  loading: boolean;
  reloading: boolean;
  error: string | null;
  reload: () => void;
} {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [reloading, setReloading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const hasDataRef = useRef(false);

  useEffect(() => {
    let cancelled = false;
    const isRefresh = hasDataRef.current;
    if (isRefresh) {
      setReloading(true);
    } else {
      setLoading(true);
    }
    setError(null);

    void loader()
      .then((result) => {
        if (!cancelled) {
          setData(result);
          hasDataRef.current = true;
        }
      })
      .catch((err) => {
        if (!cancelled) setError(formatApiError(err, "Something went wrong"));
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
          setReloading(false);
        }
      });

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tick, ...deps]);

  return {
    data,
    loading,
    reloading,
    error,
    reload: () => setTick((t) => t + 1),
  };
}
