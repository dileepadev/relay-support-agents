/** One server-sent event from the agent API (design §10). */
export type ApiEvent = { event: string; data: Record<string, unknown> };

/**
 * Reads a `text/event-stream` body from `fetch` and calls `onEvent` for each event.
 * `EventSource` can't send a POST body or an Authorization header, so the chat reads the
 * stream itself. Comments (lines starting with ":") are skipped.
 */
export async function readEvents(
  response: Response,
  onEvent: (event: ApiEvent) => void,
): Promise<void> {
  if (!response.body) return;
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let end = buffer.indexOf("\n\n");
    while (end !== -1) {
      const parsed = parseBlock(buffer.slice(0, end));
      if (parsed) onEvent(parsed);
      buffer = buffer.slice(end + 2);
      end = buffer.indexOf("\n\n");
    }
  }
}

export function parseBlock(block: string): ApiEvent | null {
  let event = "";
  let data = "";
  for (const line of block.split("\n")) {
    if (line.startsWith("event: ")) event = line.slice(7);
    else if (line.startsWith("data: ")) data += line.slice(6);
  }
  if (!event) return null;
  try {
    return { event, data: data ? JSON.parse(data) : {} };
  } catch {
    return null;
  }
}
