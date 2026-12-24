import { asStaff } from "@/lib/staff";

export async function POST(
  request: Request,
  ctx: RouteContext<"/api/staff/approvals/[id]/decision">,
) {
  const { id } = await ctx.params;
  const body = await request.json().catch(() => ({}));
  return asStaff(`/v1/approvals/${encodeURIComponent(id)}/decision`, {
    method: "POST",
    body: JSON.stringify({ approved: body?.approved === true, reason: String(body?.reason ?? "") }),
  });
}
