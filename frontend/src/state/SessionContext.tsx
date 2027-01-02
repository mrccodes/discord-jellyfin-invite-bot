import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { api, ApiError, setCsrfToken } from "../api/client";
import type { SessionInfo } from "../api/types";
import { i18n } from "../i18n";

interface SessionContextValue {
  session: SessionInfo | null;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<SessionInfo | null>;
}

const SessionContext = createContext<SessionContextValue | null>(null);

const UNAUTHENTICATED_FALLBACK: SessionInfo = {
  authenticated: false,
  bootstrapped: true,
  csrf_token: "",
  setup_complete: false,
  user: null,
  expires_at: null,
};

function isSessionEndpointStatusError(error: unknown): error is ApiError {
  return error instanceof ApiError && (error.status === 401 || error.status === 405);
}

function isUnauthorizedSessionError(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status === 401;
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async (): Promise<SessionInfo | null> => {
    try {
      const next = await api.getSession();
      setSession(next);
      setCsrfToken(next.csrf_token || "");
      setError(null);
      return next;
    } catch (caught) {
      if (isSessionEndpointStatusError(caught)) {
        // A stale bundle or reverse proxy can answer /api/session with 401/405
        // during an upgrade. Re-read the session once. Only 401 means the
        // session is actually unauthenticated; a 405 keeps any existing session
        // and surfaces the error instead.
        try {
          const retry = await api.getSession();
          setSession(retry);
          setCsrfToken(retry.csrf_token || "");
          setError(null);
          return retry;
        } catch (retryCaught) {
          if (isUnauthorizedSessionError(retryCaught)) {
            setSession(UNAUTHENTICATED_FALLBACK);
            setCsrfToken("");
            setError(null);
            return UNAUTHENTICATED_FALLBACK;
          }
          const retryMessage =
            retryCaught instanceof Error
              ? retryCaught.message
              : i18n.t("common:session.loadFailed");
          setError(retryMessage);
          return null;
        }
      }
      const message =
        caught instanceof Error ? caught.message : i18n.t("common:session.loadFailed");
      setError(message);
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
    // No idle logout: keep the sliding session warm while the UI is open.
    const interval = setInterval(() => {
      void refresh();
    }, 60_000);
    return () => clearInterval(interval);
  }, [refresh]);

  const value = useMemo(
    () => ({ session, loading, error, refresh }),
    [session, loading, error, refresh],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionContextValue {
  const context = useContext(SessionContext);
  if (!context) {
    throw new Error("useSession must be used inside SessionProvider");
  }
  return context;
}
