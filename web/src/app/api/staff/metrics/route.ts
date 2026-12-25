import { asStaff } from "@/lib/staff";

export async function GET(request: Request) {
  const days = Number(new URL(request.url).searchParams.get("days") ?? "7");
  const window = Number.isInteger(days) && days >= 1 && days <= 90 ? days : 7;
  return asStaff(`/v1/admin/metrics?days=${window}`);
}
