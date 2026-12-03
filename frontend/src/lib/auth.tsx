import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, getToken, setToken } from "./api";

interface AuthState {
  token: string | null;
  signIn: (email: string, password: string, mode: "login" | "register", code?: string) => Promise<void>;
  signOut: () => void;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setTokenState] = useState<string | null>(() => getToken());
  const queryClient = useQueryClient();

  const signOut = useCallback(() => {
    setToken(null);
    setTokenState(null);
    queryClient.clear();
  }, [queryClient]);

  useEffect(() => {
    const onLogout = () => signOut();
    window.addEventListener("acos:logout", onLogout);
    return () => window.removeEventListener("acos:logout", onLogout);
  }, [signOut]);

  const signIn = useCallback(async (email: string, password: string, mode: "login" | "register", code?: string) => {
    const body = mode === "register" ? { email, password, registration_code: code || null } : { email, password };
    const res = await api<{ access_token: string }>(`/auth/${mode}`, { method: "POST", body });
    setToken(res.access_token);
    setTokenState(res.access_token);
  }, []);

  const value = useMemo(() => ({ token, signIn, signOut }), [token, signIn, signOut]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
