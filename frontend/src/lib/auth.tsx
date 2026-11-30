import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, onTokenChange, setAccessToken, tryRestoreSession } from "./api";
import type { User } from "./types";

type AuthState = {
  user: User | null;
  loading: boolean;
  needsSetup: boolean;
  login: (email: string, password: string) => Promise<void>;
  setup: (email: string, fullName: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  can: (role: Role) => boolean;
};

export type Role = "viewer" | "operator" | "manager" | "admin";
const ORDER: Record<Role, number> = { viewer: 0, operator: 1, manager: 2, admin: 3 };

const AuthContext = createContext<AuthState | null>(null);

type TokenResponse = { access_token: string; user: User };

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [needsSetup, setNeedsSetup] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        const status = await api<{ needs_setup: boolean }>("/auth/setup");
        setNeedsSetup(status.needs_setup);
        if (!status.needs_setup && (await tryRestoreSession())) {
          setUser(await api<User>("/auth/me"));
        }
      } catch {
        /* backend unreachable: login page shows the error on submit */
      } finally {
        setLoading(false);
      }
    })();
    return onTokenChange((token) => {
      if (!token) setUser(null);
    });
  }, []);

  const handle = useCallback((r: TokenResponse) => {
    setAccessToken(r.access_token);
    setUser(r.user);
    setNeedsSetup(false);
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      user,
      loading,
      needsSetup,
      login: async (email, password) => handle(await api<TokenResponse>("/auth/login", { method: "POST", body: { email, password } })),
      setup: async (email, full_name, password) => handle(await api<TokenResponse>("/auth/setup", { method: "POST", body: { email, full_name, password } })),
      logout: async () => {
        await api("/auth/logout", { method: "POST" }).catch(() => undefined);
        setAccessToken(null);
        setUser(null);
      },
      can: (role) => !!user && ORDER[user.role as Role] >= ORDER[role],
    }),
    [user, loading, needsSetup, handle],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
