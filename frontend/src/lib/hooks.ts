import { useCallback, useEffect, useState } from "react";
import { api } from "./api";

interface Loaded<T> {
  key: string; // which request this answer belongs to
  data: T | null;
  error: string | null;
}

/** Load JSON from the API when `path` changes. `reload()` fetches again (the old data stays
 * on screen meanwhile); `setData` edits the local copy, e.g. after a 👍. A null path loads
 * nothing. `loading` is true until the answer for the current path arrives. */
export function useApi<T>(path: string | null) {
  const [version, setVersion] = useState(0);
  const [state, setState] = useState<Loaded<T>>({ key: "", data: null, error: null });
  const key = `${path}#${version}`;

  useEffect(() => {
    if (path === null) return;
    let cancelled = false;
    api<T>(path)
      .then((data) => !cancelled && setState({ key, data, error: null }))
      .catch((e: Error) => !cancelled && setState((s) => ({ ...s, key, error: e.message })));
    return () => {
      cancelled = true;
    };
  }, [path, key]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const setData = useCallback(
    (update: (prev: T | null) => T | null) => setState((s) => ({ ...s, data: update(s.data) })),
    [],
  );
  return {
    data: state.data,
    error: state.error,
    loading: path !== null && state.key !== key,
    setData,
    reload,
  };
}
