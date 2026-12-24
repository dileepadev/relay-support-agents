import { cookies } from "next/headers";

import { STAFF_COOKIE } from "@/lib/staff";

export async function POST() {
  (await cookies()).delete(STAFF_COOKIE);
  return new Response(null, { status: 204 });
}
