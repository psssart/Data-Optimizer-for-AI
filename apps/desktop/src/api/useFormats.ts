import { useEffect, useState } from "react";

import { call, type ApiClient, type FormatInfo } from "./client";

/** The list does not change while the backend runs: it is fetched once per client. */
const cache = new WeakMap<ApiClient, Promise<FormatInfo[]>>();

/** The source formats the backend converts; `null` until they are loaded (or if they cannot be). */
export function useFormats(client: ApiClient | null): FormatInfo[] | null {
  const [formats, setFormats] = useState<FormatInfo[] | null>(null);
  useEffect(() => {
    if (!client) return;
    let current = true;
    let request = cache.get(client);
    if (!request) {
      request = call(client.GET("/api/v1/formats"));
      cache.set(client, request);
      // A failed request is tried again by the next screen that asks.
      request.catch(() => cache.delete(client));
    }
    request.then(
      (list) => current && setFormats(list),
      () => {},
    );
    return () => {
      current = false;
    };
  }, [client]);
  return formats;
}
