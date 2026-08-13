import {onAuthStateChanged, signInWithEmailAndPassword, signOut, type User} from "firebase/auth";
import {useEffect, useState} from "react";
import {getFirebaseAuth} from "@/lib/firebase";

/**
 * Firebase Auth is the sole authoritative authentication source (PHASE 3/4
 * cutover - Supabase Auth is no longer used for login/session at all, see
 * README.md "Login / Session"). Signing in establishes:
 *   1. A Firebase client SDK session (for getFirebaseIdToken(), used by
 *      every direct API call from the browser).
 *   2. A first-party httpOnly session cookie on this app's own domain,
 *      minted via POST /api/session (a Next.js Route Handler, not the
 *      backend directly - see app/api/session/route.ts for why), which
 *      is what proxy.ts / the dashboard layout check for page access.
 */
export async function signInWithFirebase(email: string, password: string): Promise<void> {
  await signInWithEmailAndPassword(getFirebaseAuth(), email, password);
  const idToken = await getFirebaseAuth().currentUser?.getIdToken();
  if (!idToken) throw new Error("Sign-in succeeded but no ID token was issued");
  const response = await fetch("/api/session", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({idToken}),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || "Could not establish session");
  }
}

export async function signOutOfFirebase(): Promise<void> {
  await fetch("/api/session", {method: "DELETE"}).catch(() => undefined);
  await signOut(getFirebaseAuth()).catch(() => undefined);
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
