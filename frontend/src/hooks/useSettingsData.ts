import { useCallback, useEffect, useState } from "react";

import { api } from "../api/client";
import type { SettingsResponse } from "../api/types";
import { errorToMessage } from "../utils/format";

export function useSettingsData() {
  const [data, setData] = useState<SettingsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const next = await api.getSettings();
      setData(next);
      setError(null);
    } catch (caught) {
      setError(errorToMessage(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  return { data, loading, error, reload };
}
