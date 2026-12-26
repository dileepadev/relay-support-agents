"use client";

import { useCallback, useEffect, useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";

import { AuditView } from "./audit-view";
import { call } from "./call";
import { OpsView } from "./ops-view";

type QueueItem = {
  approval_id: string;
  conversation_id: string;
  action: string;
  amount: string | null;
  order_id: string | null;
  risk_flags: string[];
  created_at: string;
  age_minutes: number;
  sla_minutes: number;
  sla_breached: boolean;
};

type Line = { speaker: string; text: string };
type Row = Record<string, unknown>;

type Detail = QueueItem & {
  status: string;
  decided_by: string | null;
  payload: Row;
  policy_trace: Row;
  order: Row & { items?: Row[] };
  signals: Row | null;
  agent_path: Row[];
  tickets: (Row & { summary_label: string; summary_flagged: boolean })[];
  case_summary: string[];
  transcript: Line[];
};

const REFRESH_MS = 5000;
const TABS = ["Approvals", "Ops", "Audit"] as const;
type Tab = (typeof TABS)[number];

function money(amount: string | null | undefined): string {
  return amount ? `$${amount}` : "—";
}

/** Minutes left on the SLA clock, counted down between refreshes. */
function SlaTimer({ item, now }: { item: QueueItem; now: number }) {
  const opened = Date.parse(item.created_at);
  const left = item.sla_minutes - (now - opened) / 60000;
  if (left <= 0) return <Badge variant="destructive">SLA breached</Badge>;
  const minutes = Math.floor(left);
  const seconds = Math.floor((left - minutes) * 60);
  return (
    <span className="tabular-nums" aria-label={`${minutes} minutes left`}>
      {minutes}:{seconds.toString().padStart(2, "0")} left
    </span>
  );
}

function LoginForm({ onSignedIn }: { onSignedIn: () => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    const { status } = await call("/api/staff/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    if (status === 200) onSignedIn();
    else setError("Wrong username or password.");
  }

  return (
    <Card className="mx-auto mt-16 max-w-sm">
      <CardHeader>
        <CardTitle>Specialist sign-in</CardTitle>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="username">Username</Label>
            <Input
              id="username"
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="password">Password</Label>
            <Input
              id="password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          {error && (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
          <Button type="submit" className="w-full">
            Sign in
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

function Facts({ title, rows }: { title: string; rows: Row[] }) {
  if (rows.length === 0) return null;
  const keys = Object.keys(rows[0]);
  return (
    <section className="space-y-2">
      <h3 className="font-medium">{title}</h3>
      <Table>
        <TableHeader>
          <TableRow>
            {keys.map((key) => (
              <TableHead key={key}>{key.replaceAll("_", " ")}</TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row, index) => (
            <TableRow key={index}>
              {keys.map((key) => (
                <TableCell key={key} className="font-mono text-xs">
                  {typeof row[key] === "object" ? JSON.stringify(row[key]) : String(row[key] ?? "")}
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </section>
  );
}

function DetailView({ detail, onDecided }: { detail: Detail; onDecided: () => void }) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { items = [], ...order } = detail.order;

  async function decide(approved: boolean) {
    if (!reason.trim()) {
      setError("A reason is required.");
      return;
    }
    setBusy(true);
    setError(null);
    const { status, body } = await call<{ detail?: string }>(
      `/api/staff/approvals/${encodeURIComponent(detail.approval_id)}/decision`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approved, reason: reason.trim() }),
      },
    );
    setBusy(false);
    if (status === 200) onDecided();
    else setError(body?.detail ?? "The decision could not be saved.");
  }

  return (
    <Card data-testid="approval-detail">
      <CardHeader>
        <CardTitle>
          {detail.action.replaceAll("_", " ")} · {money(detail.amount)} · {detail.order_id}
        </CardTitle>
        <p className="text-muted-foreground text-sm">
          Conversation {detail.conversation_id} · opened {new Date(detail.created_at).toLocaleString()}
        </p>
      </CardHeader>
      <CardContent className="space-y-6">
        <section className="space-y-2">
          <h3 className="font-medium">Transcript (personal data masked)</h3>
          <ol className="bg-muted max-h-64 space-y-1 overflow-y-auto rounded-md p-3 text-sm">
            {detail.transcript.map((line, index) => (
              <li key={index}>
                <span className="font-medium">{line.speaker}:</span> {line.text}
              </li>
            ))}
          </ol>
        </section>
        <Facts title="Order" rows={Object.keys(order).length ? [order] : []} />
        <Facts title="Items" rows={items} />
        <Facts title="Customer signals" rows={detail.signals ? [detail.signals] : []} />
        <section className="space-y-2">
          <h3 className="font-medium">Policy trace</h3>
          <pre className="bg-muted overflow-x-auto rounded-md p-3 text-xs">
            {JSON.stringify(detail.policy_trace, null, 2)}
          </pre>
        </section>
        <Facts title="Agent path" rows={detail.agent_path} />
        {detail.tickets.map((ticket) => (
          <section key={String(ticket.id)} className="space-y-1">
            <h3 className="font-medium">
              Ticket {String(ticket.id)} <Badge variant="secondary">{ticket.summary_label}</Badge>
              {ticket.summary_flagged && (
                <Badge variant="destructive" className="ml-1">
                  Reads like instructions
                </Badge>
              )}
            </h3>
            {ticket.summary_flagged && (
              <p className="text-destructive text-sm">
                This summary contains text that reads like instructions, probably the
                customer&apos;s words. Don&apos;t act on it; check it against the order records.
              </p>
            )}
            <p className="text-sm">{String(ticket.summary ?? "")}</p>
          </section>
        ))}
        <section className="space-y-2">
          <Label htmlFor="reason">Reason (required, stored in the audit log)</Label>
          <Textarea
            id="reason"
            maxLength={500}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          {error && (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
          <div className="flex gap-2">
            <Button disabled={busy} onClick={() => decide(true)}>
              Approve
            </Button>
            <Button disabled={busy} variant="outline" onClick={() => decide(false)}>
              Reject
            </Button>
          </div>
        </section>
      </CardContent>
    </Card>
  );
}

export function ConsoleApp() {
  const [signedIn, setSignedIn] = useState<boolean | null>(null);
  const [queue, setQueue] = useState<QueueItem[]>([]);
  const [selected, setSelected] = useState<Detail | null>(null);
  const [now, setNow] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("Approvals");

  const refresh = useCallback(async () => {
    const { status, body } = await call<QueueItem[]>("/api/staff/approvals");
    if (status === 401) {
      setSignedIn(false);
      return;
    }
    setSignedIn(true);
    if (status === 200) setQueue(body);
  }, []);

  useEffect(() => {
    // Polling an external system: the queue lives in the agent API.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    refresh();
    const poll = setInterval(refresh, REFRESH_MS);
    setNow(Date.now());
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      clearInterval(poll);
      clearInterval(tick);
    };
  }, [refresh]);

  async function open(item: QueueItem) {
    const { status, body } = await call<Detail>(
      `/api/staff/approvals/${encodeURIComponent(item.approval_id)}`,
    );
    if (status === 200) setSelected(body);
  }

  async function signOut() {
    await call("/api/staff/logout", { method: "POST" });
    setSignedIn(false);
    setSelected(null);
  }

  if (signedIn === null) return <p className="p-8">Loading…</p>;
  if (!signedIn) return <LoginForm onSignedIn={refresh} />;

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Staff console</h1>
        <Button variant="ghost" onClick={signOut}>
          Sign out
        </Button>
      </header>
      <nav aria-label="Console sections" className="flex gap-2">
        {TABS.map((name) => (
          <Button
            key={name}
            variant={name === tab ? "default" : "outline"}
            aria-current={name === tab ? "page" : undefined}
            onClick={() => setTab(name)}
          >
            {name}
          </Button>
        ))}
      </nav>
      {tab === "Ops" && <OpsView />}
      {tab === "Audit" && <AuditView />}
      {tab === "Approvals" && (
        <ApprovalsTab
          queue={queue}
          now={now}
          notice={notice}
          selected={selected}
          onOpen={open}
          onDecided={(id) => {
            setNotice(`Decision saved for ${id}.`);
            setSelected(null);
            refresh();
          }}
        />
      )}
    </div>
  );
}

function ApprovalsTab({
  queue,
  now,
  notice,
  selected,
  onOpen,
  onDecided,
}: {
  queue: QueueItem[];
  now: number;
  notice: string | null;
  selected: Detail | null;
  onOpen: (item: QueueItem) => void;
  onDecided: (id: string) => void;
}) {
  return (
    <>
      {notice && (
        <Alert role="status">
          <AlertDescription>{notice}</AlertDescription>
        </Alert>
      )}
      <Card>
        <CardHeader>
          <CardTitle>Pending approvals, oldest first</CardTitle>
        </CardHeader>
        <CardContent>
          {queue.length === 0 ? (
            <p className="text-muted-foreground text-sm">Nothing waiting.</p>
          ) : (
            <Table data-testid="approval-queue">
              <TableHeader>
                <TableRow>
                  <TableHead>Action</TableHead>
                  <TableHead>Order</TableHead>
                  <TableHead>Amount</TableHead>
                  <TableHead>Risk flags</TableHead>
                  <TableHead>Age</TableHead>
                  <TableHead>SLA</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {queue.map((item) => (
                  <TableRow key={item.approval_id}>
                    <TableCell>{item.action.replaceAll("_", " ")}</TableCell>
                    <TableCell className="font-mono">{item.order_id}</TableCell>
                    <TableCell>{money(item.amount)}</TableCell>
                    <TableCell className="space-x-1">
                      {item.risk_flags.map((flag) => (
                        <Badge key={flag} variant="outline">
                          {flag}
                        </Badge>
                      ))}
                    </TableCell>
                    <TableCell>{Math.floor((now - Date.parse(item.created_at)) / 60000)} min</TableCell>
                    <TableCell>
                      <SlaTimer item={item} now={now} />
                    </TableCell>
                    <TableCell>
                      <Button size="sm" variant="outline" onClick={() => onOpen(item)}>
                        Review
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
      {selected && (
        <DetailView
          key={selected.approval_id}
          detail={selected}
          onDecided={() => onDecided(selected.approval_id)}
        />
      )}
    </>
  );
}
