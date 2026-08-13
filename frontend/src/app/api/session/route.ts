import {NextRequest, NextResponse} from "next/server";

/**
 * First-party session cookie issuance (PHASE 3/4 - Firebase Auth becomes
 * authoritative). This route runs on Vercel's own domain, so the cookie it
 * sets is a normal first-party cookie from the browser's point of view -
 * no cross-site/SameSite=None complications, even though the actual
 * session-cookie VALUE is minted by the backend (Tailscale Funnel domain)
 * via the Firebase Admin SDK. The backend never sets cookies directly.
 *
 * Flow: client signs into Firebase, gets an ID token, POSTs it here ->
 * this route exchanges it with the backend for a long-lived Firebase
 * session-cookie value -> sets that value as an httpOnly cookie on
 * yrattracksf.vercel.app. Middleware (proxy.ts) checks for the cookie's
 * presence as a fast heuristic; the dashboard layout (a Server Component)
 * re-verifies it against the backend on every load - that's the
 * authoritative check, not the middleware.
 */

const COOKIE_NAME = "yrat_session";

export async function POST(request: NextRequest) {
  const api = process.env.NEXT_PUBLIC_CONTROL_API_URL;
  if (!api) {
    return NextResponse.json({detail: "Control API URL not configured"}, {status: 500});
  }
  const body = await request.json().catch(() => null);
  const idToken = body?.idToken;
  if (!idToken || typeof idToken !== "string") {
    return NextResponse.json({detail: "idToken required"}, {status: 400});
  }

  const backendResponse = await fetch(`${api.replace(/\/$/, "")}/api/auth/session`, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({id_token: idToken}),
  });
  if (!backendResponse.ok) {
    const detail = await backendResponse.json().catch(() => ({}));
    return NextResponse.json({detail: detail.detail || "Session creation failed"}, {status: backendResponse.status});
  }
  const {sessionCookie, maxAgeSeconds} = await backendResponse.json();

  const response = NextResponse.json({ok: true});
  response.cookies.set(COOKIE_NAME, sessionCookie, {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax", // first-party cookie - Lax is sufficient, no cross-site POST/GET involved
    path: "/",
    maxAge: maxAgeSeconds,
  });
  return response;
}

export async function DELETE(request: NextRequest) {
  const api = process.env.NEXT_PUBLIC_CONTROL_API_URL;
  const cookie = request.cookies.get(COOKIE_NAME)?.value;
  if (api && cookie) {
    // Best-effort revocation server-side; logout must succeed for the
    // client regardless (cookie is cleared below either way).
    await fetch(`${api.replace(/\/$/, "")}/api/auth/session`, {
      method: "DELETE",
      headers: {Authorization: `Bearer ${cookie}`},
    }).catch(() => undefined);
  }
  const response = NextResponse.json({ok: true});
  response.cookies.delete(COOKIE_NAME);
  return response;
}
