import {cookies} from "next/headers";
import {redirect} from "next/navigation";
import {DashboardShell} from "@/components/dashboard-shell";

/**
 * PHASE 4 (closeout session): authoritative session check. Runs server-side
 * on every dashboard page load (Node.js runtime, not Edge), calling the
 * backend's GET /api/auth/me with the first-party session-cookie value as
 * a Bearer token - the backend verifies it as a real Firebase session
 * cookie via the Admin SDK (checking revocation), not just checking that
 * *a* cookie exists the way proxy.ts's middleware does.
 */
export default async function Layout({children}: {children: React.ReactNode}) {
  const cookieStore = await cookies();
  const session = cookieStore.get("yrat_session")?.value;
  if (!session) redirect("/login");

  const api = process.env.NEXT_PUBLIC_CONTROL_API_URL;
  if (!api) redirect("/login");

  const response = await fetch(`${api.replace(/\/$/, "")}/api/auth/me`, {
    headers: {Authorization: `Bearer ${session}`},
    cache: "no-store",
  });
  if (!response.ok) redirect("/login");
  const me: {uid: string; email: string | null; role: string} = await response.json();

  return <DashboardShell role={me.role || "viewer"} email={me.email || undefined}>{children}</DashboardShell>;
}
