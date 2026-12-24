import { asStaff } from "@/lib/staff";

export async function GET(_request: Request, ctx: RouteContext<"/api/staff/approvals/[id]">) {
  const { id } = await ctx.params;
  return asStaff(`/v1/approvals/${encodeURIComponent(id)}`);
}
