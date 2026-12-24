import "server-only";

import { cookies } from "next/headers";

/**
 * The staff session lives in an httpOnly cookie that only these route handlers read,
 * so browser code never holds a staff token.
 */
export const STAFF_COOKIE = "relay_staff";

const API_URL = process.env.API_URL ?? process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

export async function staffToken(): Promise<string | undefined> {
  return (await cookies()).get(STAFF_COOKIE)?.value;
}

/** Calls the agent API as the signed-in staff member and passes its answer through. */
export async function asStaff(path: string, init: RequestInit = {}): Promise<Response> {
  const token = await staffToken();
  if (!token) return Response.json({ detail: "please sign in" }, { status: 401 });
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    cache: "no-store",
  });
  if (response.status === 401) (await cookies()).delete(STAFF_COOKIE);
  return new Response(response.body, {
    status: response.status,
    headers: { "Content-Type": response.headers.get("Content-Type") ?? "application/json" },
  });
}

export async function logIn(username: string, password: string): Promise<Response> {
  const response = await fetch(`${API_URL}/v1/staff/session`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
    cache: "no-store",
  });
  if (!response.ok) {
    return Response.json({ detail: "wrong username or password" }, { status: 401 });
  }
  const body = await response.json();
  (await cookies()).set(STAFF_COOKIE, body.session_token, {
    httpOnly: true,
    sameSite: "strict",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: 60 * 60,
  });
  return Response.json({ username: body.username, lead: body.lead });
}
