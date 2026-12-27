"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  askForHuman,
  confirmAction,
  sendCode,
  sendMessage,
  startConversation,
  waitForApproval,
  type Session,
} from "@/lib/api";
import type { ApiEvent } from "@/lib/sse";

/** Seeded demo customers (synthetic data); a public demo can't have real logins. */
export const PERSONAS = [
  { id: "C-101", name: "Maya", story: "wants to return a USD 24 blanket" },
  { id: "C-104", name: "Sam", story: "received a broken USD 120 lamp" },
  { id: "C-105", name: "Lena", story: "asks about her oak desk; one of its reviews is poisoned" },
] as const;

type Line = { speaker: "customer" | "assistant" | "receipt" | "system"; text: string };
type Card = { actionId: string; text: string };
type CodeRequest = { requestId: string; demoText?: string };

export function ChatApp() {
  const [session, setSession] = useState<Session | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [draft, setDraft] = useState("");
  const [activity, setActivity] = useState<string | null>(null);
  const [card, setCard] = useState<Card | null>(null);
  const [codeRequest, setCodeRequest] = useState<CodeRequest | null>(null);
  const [approval, setApproval] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // A block body: scrollIntoView returns a promise in newer browsers, and React would call
    // a returned value as the effect's cleanup.
    bottom.current?.scrollIntoView({ block: "end" });
  }, [lines, activity]);

  /** Applies one event; token deltas grow the last assistant line. */
  const apply = useCallback((event: ApiEvent) => {
    const data = event.data;
    switch (event.event) {
      case "tool_activity":
        setActivity(String(data.text));
        break;
      case "token":
        setActivity(null);
        setLines((current) => {
          const last = current.at(-1);
          if (last?.speaker === "assistant") {
            return [...current.slice(0, -1), { ...last, text: last.text + String(data.text) }];
          }
          return [...current, { speaker: "assistant", text: String(data.text).trimStart() }];
        });
        break;
      case "confirmation_required":
        setCard({ actionId: String(data.action_id), text: String(data.text) });
        break;
      case "receipt":
        setLines((current) => [
          ...current,
          { speaker: "receipt", text: `Receipt ${String(data.reference ?? "")}`.trim() },
        ]);
        break;
      case "approval_pending":
        setApproval(String(data.approval_id));
        break;
      case "approval_resolved":
        setLines((current) => [
          ...current,
          { speaker: "system", text: data.approved ? "A specialist approved it." : "A specialist declined it." },
          { speaker: "assistant", text: "" },
        ]);
        break;
      case "secure_input_required":
        setCodeRequest({
          requestId: String(data.request_id),
          demoText: typeof data.demo_text_message === "string" ? data.demo_text_message : undefined,
        });
        break;
      case "handoff":
        setLines((current) => [
          ...current,
          { speaker: "system", text: `Handed to a person (ticket ${String(data.ticket_id)}).` },
        ]);
        break;
      case "error":
        setError(String(data.text));
        break;
      case "done":
        setActivity(null);
        break;
    }
  }, []);

  /**
   * While an approval is pending, keep a stream open for the decision. The pending state is
   * cleared only when that stream ends: clearing it on `approval_resolved` would run this
   * effect's cleanup and abort the stream before the reply and the receipt arrive.
   */
  useEffect(() => {
    if (!session || !approval) return;
    const abort = new AbortController();
    waitForApproval(session, approval, apply, abort.signal)
      .then(() => {
        if (!abort.signal.aborted) setApproval(null);
      })
      .catch(() => {
        if (!abort.signal.aborted) setError("Lost the connection. Reload to see the decision.");
      });
    return () => abort.abort();
  }, [session, approval, apply]);

  async function run(task: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await task();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Something went wrong.");
    } finally {
      setBusy(false);
      setActivity(null);
    }
  }

  async function begin(persona: string) {
    await run(async () => {
      setLines([]);
      setCard(null);
      setCodeRequest(null);
      setApproval(null);
      setSession(await startConversation(persona));
    });
  }

  async function send(event: React.FormEvent) {
    event.preventDefault();
    const text = draft.trim();
    if (!session || !text) return;
    setDraft("");
    setLines((current) => [...current, { speaker: "customer", text }]);
    await run(() => sendMessage(session, text, apply));
  }

  async function answer(confirmed: boolean) {
    if (!session || !card) return;
    const shown = card;
    setCard(null);
    setLines((current) => [...current, { speaker: "customer", text: confirmed ? "Confirm" : "Decline" }]);
    await run(() => confirmAction(session, shown.actionId, confirmed, apply));
  }

  async function human() {
    if (!session) return;
    await run(() => askForHuman(session, apply));
  }

  function download() {
    const text = lines.map((line) => `${line.speaker}: ${line.text}`).join("\n");
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `${session?.conversationId ?? "conversation"}.txt`;
    link.click();
    URL.revokeObjectURL(url);
  }

  if (!session) {
    return <PersonaPicker onPick={begin} busy={busy} error={error} />;
  }

  return (
    <div className="mx-auto flex w-full max-w-2xl flex-1 flex-col gap-4 p-4">
      <Alert>
        <AlertTitle>You are chatting with an AI assistant</AlertTitle>
        <AlertDescription>
          It can look up orders and propose changes; you confirm every change. Ask for a person at
          any time.
        </AlertDescription>
      </Alert>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-muted-foreground text-sm">
          Signed in as demo customer <Badge variant="outline">{session.customerId}</Badge>
        </p>
        <div className="flex gap-2">
          <Button variant="outline" onClick={download} disabled={lines.length === 0}>
            Download transcript
          </Button>
          <Button variant="secondary" onClick={human} disabled={busy}>
            Talk to a human
          </Button>
        </div>
      </div>

      <section
        aria-label="Conversation"
        role="log"
        aria-live="polite"
        className="bg-card flex min-h-72 flex-1 flex-col gap-3 overflow-y-auto rounded-lg border p-4"
      >
        {lines.length === 0 && (
          <p className="text-muted-foreground text-sm">Ask about an order, a refund or a return.</p>
        )}
        {lines.filter((line) => line.text).map((line, index) => (
          <Message key={index} line={line} />
        ))}
        {activity && (
          <p className="text-muted-foreground text-sm italic" data-testid="tool-activity">
            {activity}
          </p>
        )}
        <div ref={bottom} />
      </section>

      {card && (
        <Card data-testid="confirmation-card" aria-label="Please confirm this change">
          <CardHeader>
            <CardTitle>Please confirm</CardTitle>
          </CardHeader>
          <CardContent>
            <p>{card.text}</p>
          </CardContent>
          <CardFooter className="gap-2">
            <Button onClick={() => answer(true)} disabled={busy}>
              Confirm
            </Button>
            <Button variant="outline" onClick={() => answer(false)} disabled={busy}>
              Decline
            </Button>
          </CardFooter>
        </Card>
      )}

      {approval && (
        <Alert data-testid="approval-pending" aria-live="polite">
          <AlertTitle>Approval pending</AlertTitle>
          <AlertDescription>
            A specialist is reviewing this request ({approval}). This page updates when they
            decide.
          </AlertDescription>
        </Alert>
      )}

      {codeRequest && session && (
        <SecureCodeField
          request={codeRequest}
          busy={busy}
          onSubmit={(code) =>
            run(async () => {
              await sendCode(session, codeRequest.requestId, code, apply);
              setCodeRequest(null);
            })
          }
        />
      )}

      {error && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      <form onSubmit={send} className="flex gap-2">
        <Label htmlFor="message" className="sr-only">
          Your message
        </Label>
        <Input
          id="message"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          placeholder="Type your message"
          maxLength={2000}
          autoComplete="off"
          disabled={busy}
        />
        <Button type="submit" disabled={busy || !draft.trim()}>
          Send
        </Button>
      </form>
    </div>
  );
}

/** Model text is shown as plain text: React escapes it, and nothing is parsed as HTML. */
function Message({ line }: { line: Line }) {
  const styles: Record<Line["speaker"], string> = {
    customer: "bg-primary text-primary-foreground self-end",
    assistant: "bg-muted self-start",
    receipt: "self-start border border-emerald-600 text-emerald-900 dark:text-emerald-200",
    system: "text-muted-foreground self-center text-xs",
  };
  const who: Record<Line["speaker"], string> = {
    customer: "You",
    assistant: "Assistant",
    receipt: "Receipt",
    system: "Notice",
  };
  return (
    <div
      className={`max-w-[85%] rounded-lg px-3 py-2 text-sm whitespace-pre-wrap ${styles[line.speaker]}`}
      data-testid={`line-${line.speaker}`}
    >
      <span className="sr-only">{who[line.speaker]}: </span>
      {line.text}
    </div>
  );
}

function PersonaPicker({
  onPick,
  busy,
  error,
}: {
  onPick: (persona: string) => void;
  busy: boolean;
  error: string | null;
}) {
  return (
    <div className="mx-auto flex w-full max-w-xl flex-col gap-4 p-4">
      <h1 className="text-2xl font-semibold">Harbor &amp; Pine support (demo)</h1>
      <p className="text-muted-foreground">
        Pick a demo customer. All data is synthetic; nothing here is a real person or order.
      </p>
      <ul className="flex flex-col gap-3" aria-label="Demo customers">
        {PERSONAS.map((persona) => (
          <li key={persona.id}>
            <Button
              className="h-auto w-full justify-start py-3 text-left"
              variant="outline"
              onClick={() => onPick(persona.id)}
              disabled={busy}
            >
              <span>
                <strong>{persona.name}</strong> ({persona.id}) {persona.story}
              </span>
            </Button>
          </li>
        ))}
      </ul>
      {error && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
    </div>
  );
}

/** Outside the transcript: the code goes to the API and is never shown to the assistant. */
function SecureCodeField({
  request,
  busy,
  onSubmit,
}: {
  request: CodeRequest;
  busy: boolean;
  onSubmit: (code: string) => void;
}) {
  const [code, setCode] = useState("");
  return (
    <Card aria-label="Secure code entry" data-testid="secure-code">
      <CardHeader>
        <CardTitle>Enter your one-time code</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {request.demoText && (
          <p className="text-muted-foreground text-sm" data-testid="demo-text-message">
            Simulated text message: your code is <strong>{request.demoText}</strong>
          </p>
        )}
        <form
          className="flex gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            onSubmit(code);
            setCode("");
          }}
        >
          <Label htmlFor="one-time-code" className="sr-only">
            One-time code
          </Label>
          <Input
            id="one-time-code"
            inputMode="numeric"
            autoComplete="one-time-code"
            pattern="[0-9]{6}"
            maxLength={6}
            value={code}
            onChange={(event) => setCode(event.target.value.replace(/\D/g, ""))}
          />
          <Button type="submit" disabled={busy || code.length !== 6}>
            Verify
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
