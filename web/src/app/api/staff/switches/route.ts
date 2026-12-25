import { asStaff } from "@/lib/staff";

export async function GET() {
  return asStaff("/v1/admin/switches");
}

/** Only booleans pass through; the API checks that the caller is a lead. */
export async function POST(request: Request) {
  const body = await request.json().catch(() => ({}));
  const change: { agent?: boolean; write_tools?: boolean } = {};
  if (typeof body?.agent === "boolean") change.agent = body.agent;
  if (typeof body?.write_tools === "boolean") change.write_tools = body.write_tools;
  return asStaff("/v1/admin/kill-switch", { method: "POST", body: JSON.stringify(change) });
}
