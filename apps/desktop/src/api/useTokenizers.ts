import { useCallback, useEffect, useState } from "react";

import { call, describeError, type ApiClient, type TokenizerStatus } from "./client";

/** The tokenizers for token estimates, with download and removal of their vocabularies. */
export function useTokenizers(client: ApiClient | null) {
  const [tokenizers, setTokenizers] = useState<TokenizerStatus[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** Id of the tokenizer being downloaded or removed. */
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!client) return;
    try {
      setTokenizers(await call(client.GET("/api/v1/tokenizers")));
      setError(null);
    } catch (exc) {
      setError(describeError(exc));
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load]);

  const download = useCallback(
    async (id: string) => {
      if (!client) return;
      setBusy(id);
      setError(null);
      try {
        await call(
          client.POST("/api/v1/tokenizers/{tokenizer_id}/download", {
            params: { path: { tokenizer_id: id } },
          }),
        );
      } catch (exc) {
        setError(`Cannot download ${id}: ${describeError(exc)}`);
      } finally {
        setBusy(null);
        await load();
      }
    },
    [client, load],
  );

  const remove = useCallback(
    async (id: string) => {
      if (!client) return;
      setBusy(id);
      setError(null);
      try {
        const { error: failure, response } = await client.DELETE(
          "/api/v1/tokenizers/{tokenizer_id}",
          { params: { path: { tokenizer_id: id } } },
        );
        if (!response.ok) throw new Error(describeError(failure ?? `HTTP ${response.status}`));
      } catch (exc) {
        setError(`Cannot remove ${id}: ${describeError(exc)}`);
      } finally {
        setBusy(null);
        await load();
      }
    },
    [client, load],
  );

  return { tokenizers, error, busy, download, remove };
}
