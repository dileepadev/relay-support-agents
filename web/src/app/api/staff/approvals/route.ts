import { asStaff } from "@/lib/staff";

export async function GET() {
  return asStaff("/v1/approvals?status=pending");
}
