import { useEffect, useState } from "react";
import { api, ApiError, SIGNED_IN } from "./api";

export function useFetch<T>(path: string, params?: Record<string, string | number | undefined>) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const key = path + JSON.stringify(params ?? {}) + tick;
  useEffect(() => {
    let live = true;
    setLoading(true);
    setError(null);
    api<T>(path, { params })
      .then((d) => live && setData(d))
      .catch((e) => live && setError(e))
      .finally(() => live && setLoading(false));
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  const refused = error instanceof ApiError && error.status === 401;
  useEffect(() => {
    if (!refused) return;
    const again = () => setTick((t) => t + 1);
    window.addEventListener(SIGNED_IN, again);
    return () => window.removeEventListener(SIGNED_IN, again);
  }, [refused]);
  return { data, error, loading, reload: () => setTick((t) => t + 1) };
}
