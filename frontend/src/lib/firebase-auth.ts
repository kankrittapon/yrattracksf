import {onAuthStateChanged, signInWithEmailAndPassword, type User} from "firebase/auth";
import {useEffect, useState} from "react";
import {getFirebaseAuth} from "@/lib/firebase";

/**
 * Transitional bridge (see README.md "Frontend Compatibility" /
 * COACH-OFFLINE-PACKAGE-DESIGN-PLANNED.md): page-level route protection
 * still runs on the existing Supabase SSR session (src/proxy.ts,
 * (dashboard)/layout.tsx) - that has NOT been replaced this session, since
 * doing so requires a parallel Firebase session-cookie + middleware
 * implementation that could not be safely built and verified without a
 * running browser/dev server and a configured Firebase project in this
 * session. Firebase Auth is wired in ADDITIONALLY, alongside Supabase, so
 * the frontend has a real Firebase ID token available for calling the new
 * Firebase-authenticated backend history APIs (require_race_access) -
 * signInToFirebase() is called with the same credentials right after a
 * successful Supabase sign-in (see app/login/page.tsx). This requires a
 * matching Firebase Auth user to exist for the same email - operator setup,
 * not yet automated.
 */
export async function signInToFirebase(email: string, password: string): Promise<void> {
  try {
    await signInWithEmailAndPassword(getFirebaseAuth(), email, password);
  } catch (error) {
    // Best-effort: Supabase remains the authoritative session for page
    // access. A Firebase sign-in failure (e.g. no matching Firebase user
    // yet) must not block login - it only means Firebase-authenticated
    // history API calls will fail until this is resolved.
    console.warn("Firebase sign-in failed (history API calls will be degraded):", error);
  }
}

export function useFirebaseUser(): User | null {
  const [user, setUser] = useState<User | null>(null);
  useEffect(() => onAuthStateChanged(getFirebaseAuth(), setUser), []);
  return user;
}

export async function getFirebaseIdToken(): Promise<string | null> {
  const user = getFirebaseAuth().currentUser;
  if (!user) return null;
  return user.getIdToken();
}
