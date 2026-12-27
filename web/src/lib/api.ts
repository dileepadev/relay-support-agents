import { readEvents, type ApiEvent } from "./sse";

/** The agent API, called from the browser for the customer chat. */
export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

export type Session = { conversationId: string; customerId: string; token: string };

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function failed(response: Response): Promise<never> {
  let detail = "Something went wrong. Please try again.";
  try {
    const body = await response.json();
    if (typeof body?.detail === "string") detail = body.detail;
  } catch {
    // keep the generic message
  }
  throw new ApiError(response.status, detail);
}

export async function startConversation(persona: string): Promise<Session> {
  const response = await fetch(`${API_URL}/v1/conversations`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ persona }),
  });
  if (!response.ok) return failed(response);
  const body = await response.json();
  return {
    conversationId: body.conversation_id,
    customerId: body.customer_id,
    token: body.session_token,
  };
}

async function stream(
  session: Session,
  path: string,
  body: unknown,
  onEvent: (event: ApiEvent) => void,
): Promise<void> {
  const response = await fetch(`${API_URL}/v1/conversations/${session.conversationId}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${session.token}` },
    body: JSON.stringify(body ?? {}),
  });
  if (!response.ok) return failed(response);
  await readEvents(response, onEvent);
}

export const sendMessage = (s: Session, text: string, on: (e: ApiEvent) => void) =>
  stream(s, "/messages", { text }, on);

export const confirmAction = (
  s: Session,
  actionId: string,
  confirmed: boolean,
  on: (e: ApiEvent) => void,
) => stream(s, `/confirmations/${encodeURIComponent(actionId)}`, { confirmed }, on);

export const askForHuman = (s: Session, on: (e: ApiEvent) => void) =>
  stream(s, "/handoff", {}, on);

export const sendCode = (s: Session, requestId: string, code: string, on: (e: ApiEvent) => void) =>
  stream(s, `/secure-input/${encodeURIComponent(requestId)}`, { code }, on);

/** Waits for the specialist's decision; the stream ends after it arrives. */
export async function waitForApproval(
  session: Session,
  approvalId: string,
  onEvent: (event: ApiEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  // Naming the approval lets the server replay an outcome decided before the stream opened.
  const query = new URLSearchParams({ approval_id: approvalId });
  const url = `${API_URL}/v1/conversations/${session.conversationId}/events?${query}`;
  const response = await fetch(url, {
    headers: { Authorization: `Bearer ${session.token}` },
    signal,
  });
  if (!response.ok) return failed(response);
  await readEvents(response, onEvent);
}
