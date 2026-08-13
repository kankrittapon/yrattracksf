import {NextResponse, type NextRequest} from "next/server";

/**
 * PHASE 4 (closeout session): Firebase-session-cookie-based route gating,
 * replacing the previous Supabase SSR session check entirely.
 *
 * This is a fast, existence-only check (middleware runs on Vercel's Edge
 * runtime, which can't easily run the Firebase Admin SDK's Node-only
 * cryptographic verification) - it only confirms the first-party
 * `yrat_session` cookie is present, not that it's still valid/unexpired/
 * unrevoked. The AUTHORITATIVE check happens server-side in
 * `(dashboard)/layout.tsx` (a Node.js Server Component) on every dashboard
 * page load, which calls the backend's `GET /api/auth/me` with the cookie
 * value and redirects to /login if that rejects it. This two-tier model
 * (fast heuristic here, authoritative check in the layout) is a deliberate
 * trade-off, documented in README.md "Login / Session" - it was not
 * possible to verify end-to-end in a real browser during this session, so
 * this design should get a real browser smoke test before being fully
 * trusted in production.
 */
export function proxy(request: NextRequest) {
  const path = request.nextUrl.pathname;
  if (path === "/public" || path.startsWith("/public/")) return NextResponse.next();

  const hasSession = Boolean(request.cookies.get("yrat_session")?.value);

  if (!hasSession && path !== "/login") {
    const login = request.nextUrl.clone();
    login.pathname = "/login";
    return NextResponse.redirect(login);
  }
  if (hasSession && path === "/login") {
    const overview = request.nextUrl.clone();
    overview.pathname = "/overview";
    return NextResponse.redirect(overview);
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|api/session).*)"],
};
