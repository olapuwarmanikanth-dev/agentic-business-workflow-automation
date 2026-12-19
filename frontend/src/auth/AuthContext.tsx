import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { post, request, setUnauthorizedHandler, tokenStore } from "../api/client";
import type { Me, Role, Token } from "../api/types";

interface AuthState {
  user: Me | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  guestLogin: () => Promise<void>;
  switchOrg: (organizationId: number) => Promise<void>;
  logout: () => void;
  can: (...roles: Role[]) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<Me | null>(null);
  const [loading, setLoading] = useState<boolean>(() => tokenStore.get() !== null);

  const logout = useCallback(() => {
    tokenStore.clear();
    setUser(null);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => setUser(null));
    if (!tokenStore.get()) return;
    request<Me>("/api/v1/auth/me")
      .then(setUser)
      .catch(() => tokenStore.clear())
      .finally(() => setLoading(false));
  }, []);

  const applyToken = useCallback(async (t: Token) => {
    tokenStore.set(t.access_token);
    setUser(await request<Me>("/api/v1/auth/me"));
  }, []);

  const login = useCallback(
    async (email: string, password: string) => applyToken(await post<Token>("/api/v1/auth/login", { email, password })),
    [applyToken],
  );

  const guestLogin = useCallback(async () => applyToken(await post<Token>("/api/v1/auth/guest", {})), [applyToken]);

  const switchOrg = useCallback(
    async (organization_id: number) =>
      applyToken(await post<Token>("/api/v1/auth/switch-org", { organization_id })),
    [applyToken],
  );

  const value = useMemo<AuthState>(
    () => ({
      user,
      loading,
      login,
      guestLogin,
      switchOrg,
      logout,
      can: (...roles) => !!user && roles.includes(user.role),
    }),
    [user, loading, login, guestLogin, switchOrg, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
