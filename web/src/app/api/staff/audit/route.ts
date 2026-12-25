import { asStaff } from "@/lib/staff";

/** The filters the API accepts, each checked against its ID format before it is passed on. */
const FILTERS: Record<string, RegExp> = {
  conversation_id: /^CV-[0-9]+$/,
  customer_id: /^C-[0-9]{3,}$/,
  tool: /^[a-z_]{1,64}$/,
};

export async function GET(request: Request) {
  const given = new URL(request.url).searchParams;
  const query = new URLSearchParams();
  for (const [name, pattern] of Object.entries(FILTERS)) {
    const value = given.get(name)?.trim();
    if (!value) continue;
    if (!pattern.test(value)) return Response.json({ detail: `check the ${name}` }, { status: 400 });
    query.set(name, value);
  }
  return asStaff(`/v1/audit?${query}`);
}
