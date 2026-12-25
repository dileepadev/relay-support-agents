import { asStaff } from "@/lib/staff";

export async function POST() {
  return asStaff("/v1/admin/reset-demo", { method: "POST" });
}
