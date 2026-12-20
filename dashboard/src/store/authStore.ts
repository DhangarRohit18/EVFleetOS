import { create } from "zustand";
import { persist } from "zustand/middleware";
import { clearAuth, getStoredAuth, storeAuth } from "@/api/client";
import type { User } from "@/api/types";
import type { AuthUser } from "@/types/voltfleet";

interface AuthState {
  user: AuthUser | null;
  backendToken: string | null;
  backendUser: User | null;
  login: (u: AuthUser, backendAuth?: { token: string; user: User } | null) => void;
  setBackendSession: (token: string, user: User) => void;
  logout: () => void;
}

const initialBackend = getStoredAuth();

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      user: null,
      backendToken: initialBackend.token,
      backendUser: initialBackend.user,
      login: (u, backendAuth = null) => {
        if (backendAuth) {
          storeAuth(backendAuth.token, backendAuth.user);
          set({ user: u, backendToken: backendAuth.token, backendUser: backendAuth.user });
        } else {
          set({ user: u });
        }
      },
      setBackendSession: (token, bUser) => {
        storeAuth(token, bUser);
        set({ backendToken: token, backendUser: bUser });
      },
      logout: () => {
        clearAuth();
        set({ user: null, backendToken: null, backendUser: null });
      },
    }),
    {
      name: "voltfleet-auth",
      partialize: (state) => ({ user: state.user }),
    }
  )
);
