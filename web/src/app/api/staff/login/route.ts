import { logIn } from "@/lib/staff";

export async function POST(request: Request) {
  const body = await request.json().catch(() => ({}));
  if (typeof body?.username !== "string" || typeof body?.password !== "string") {
    return Response.json({ detail: "username and password are required" }, { status: 422 });
  }
  return logIn(body.username, body.password);
}
