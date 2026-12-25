"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { call, post } from "./call";

type Switches = {
  agent_enabled: boolean;
  write_tools_enabled: boolean;
  agents_running: boolean;
  agents_off_reason: string | null;
  spent_today_usd: string;
  daily_budget_usd: string;
  over_budget: boolean;
  updated_by: string | null;
  updated_at: string | null;
  cache_seconds: number;
  can_change: boolean;
};

type Count = { reason?: string; flag?: string; code?: string; count: number };

type Metrics = {
  days: number;
  conversations: number;
  containment_rate: number | null;
  escalation_rate: number | null;
  approval_rate: number | null;
  cost_per_conversation_usd: string;
  cost_usd: string;
  approvals: {
    approved: number;
    rejected: number;
    pending: number;
    approved_share: number | null;
    queue_minutes_median: number | null;
    queue_minutes_p90: number | null;
  };
  tools: { calls: number; error_rate: number | null; errors_by_code: Count[] };
  guards: { handoff_rejections: Count[]; risk_flags: Count[] };
};

/** What a lead is about to do, with the words the confirmation shows. */
type Pending = {
  label: string;
  explain: string;
  body: { agent?: boolean; write_tools?: boolean } | "reset";
};

const REFRESH_MS = 10_000;

function percent(value: number | null): string {
  return value === null ? "—" : `${Math.round(value * 1000) / 10}%`;
}

function minutes(value: number | null): string {
  return value === null ? "—" : `${value} min`;
}

/** An inline confirmation; focus moves to it, Escape cancels. */
function Confirm({
  pending,
  busy,
  onConfirm,
  onCancel,
}: {
  pending: Pending;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const title = useId();
  const text = useId();
  const confirm = useRef<HTMLButtonElement>(null);
  useEffect(() => confirm.current?.focus(), []);

  return (
    <div
      role="alertdialog"
      aria-labelledby={title}
      aria-describedby={text}
      className="border-destructive space-y-3 rounded-md border p-4"
      onKeyDown={(event) => event.key === "Escape" && onCancel()}
    >
      <p id={title} className="font-medium">
        {pending.label}?
      </p>
      <p id={text} className="text-sm">
        {pending.explain}
      </p>
      <div className="flex gap-2">
        <Button ref={confirm} variant="destructive" disabled={busy} onClick={onConfirm}>
          Yes, {pending.label.toLowerCase()}
        </Button>
        <Button variant="outline" disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

function SwitchPanel({ switches, onChanged }: { switches: Switches; onChanged: () => void }) {
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const writes = switches.write_tools_enabled;
  const agents = switches.agent_enabled;
  const wait = `Running turns finish first; new turns see it within ${switches.cache_seconds} seconds.`;

  const choices: Pending[] = [
    writes
      ? {
          label: "Turn off write tools",
          explain: `Refunds, cancellations, address changes and store credit stop; customers who ask get a ticket instead. Support and Escalation keep working. ${wait}`,
          body: { write_tools: false },
        }
      : {
          label: "Turn on write tools",
          explain: `The Actions agent can change orders and money again, within policy. ${wait}`,
          body: { write_tools: true },
        },
    agents
      ? {
          label: "Stop all agents",
          explain: `Every new message gets a ticket for a person and no model is called. ${wait}`,
          body: { agent: false },
        }
      : {
          label: "Start the agents",
          explain: `The agents answer customers again. ${wait}`,
          body: { agent: true },
        },
    {
      label: "Reset the demo",
      explain:
        "The demo store goes back to the seed: conversations, refunds, tickets and the audit log are emptied. Only works where the demo reset is set up.",
      body: "reset",
    },
  ];

  async function run(choice: Pending) {
    setBusy(true);
    const path = choice.body === "reset" ? "/api/staff/reset-demo" : "/api/staff/switches";
    const { status, body } = await call<{ detail?: string }>(
      path,
      post(choice.body === "reset" ? undefined : choice.body),
    );
    setBusy(false);
    setPending(null);
    setMessage(status === 200 ? `Done: ${choice.label.toLowerCase()}.` : (body?.detail ?? "That didn't work."));
    onChanged();
  }

  return (
    <Card data-testid="switches">
      <CardHeader>
        <CardTitle>Kill switches</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-4">
          <div>
            <dt className="text-muted-foreground">Write tools</dt>
            <dd>
              <Badge variant={writes ? "secondary" : "destructive"}>{writes ? "on" : "off"}</Badge>
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Agents</dt>
            <dd>
              <Badge variant={switches.agents_running ? "secondary" : "destructive"}>
                {switches.agents_running ? "running" : `stopped (${switches.agents_off_reason})`}
              </Badge>
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Spent today</dt>
            <dd className="tabular-nums">
              ${switches.spent_today_usd} of ${switches.daily_budget_usd}
              {switches.over_budget && (
                <Badge variant="destructive" className="ml-2">
                  cap reached
                </Badge>
              )}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Last change</dt>
            <dd>{switches.updated_by ?? "—"}</dd>
          </div>
        </dl>
        {switches.can_change ? (
          pending ? (
            <Confirm
              pending={pending}
              busy={busy}
              onConfirm={() => run(pending)}
              onCancel={() => setPending(null)}
            />
          ) : (
            <div className="flex flex-wrap gap-2">
              {choices.map((choice) => (
                <Button key={choice.label} variant="outline" onClick={() => setPending(choice)}>
                  {choice.label}
                </Button>
              ))}
            </div>
          )
        ) : (
          <p className="text-muted-foreground text-sm">Only a lead can change these.</p>
        )}
        {message && (
          <Alert role="status">
            <AlertDescription>{message}</AlertDescription>
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}

function Counts({ title, rows, name }: { title: string; rows: Count[]; name: keyof Count }) {
  return (
    <section className="space-y-2">
      <h3 className="font-medium">{title}</h3>
      {rows.length === 0 ? (
        <p className="text-muted-foreground text-sm">None.</p>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>{String(name)}</TableHead>
              <TableHead className="text-right">count</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={String(row[name])}>
                <TableCell className="font-mono text-xs">{String(row[name])}</TableCell>
                <TableCell className="text-right tabular-nums">{row.count}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </section>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-md border p-3">
      <dt className="text-muted-foreground text-sm">{label}</dt>
      <dd className="text-xl font-semibold tabular-nums">{value}</dd>
    </div>
  );
}

function MetricsPanel({ metrics, days, onDays }: { metrics: Metrics; days: number; onDays: (d: number) => void }) {
  return (
    <Card data-testid="metrics">
      <CardHeader className="flex flex-row items-center justify-between">
        <CardTitle>Last {metrics.days} days</CardTitle>
        <div className="flex gap-1" role="group" aria-label="Time window">
          {[1, 7, 30].map((d) => (
            <Button
              key={d}
              size="sm"
              variant={d === days ? "default" : "outline"}
              aria-pressed={d === days}
              onClick={() => onDays(d)}
            >
              {d === 1 ? "24 h" : `${d} days`}
            </Button>
          ))}
        </div>
      </CardHeader>
      <CardContent className="space-y-6">
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat label="Conversations" value={String(metrics.conversations)} />
          <Stat label="Containment" value={percent(metrics.containment_rate)} />
          <Stat label="Escalation" value={percent(metrics.escalation_rate)} />
          <Stat label="Needed approval" value={percent(metrics.approval_rate)} />
          <Stat label="Approved (of decided)" value={percent(metrics.approvals.approved_share)} />
          <Stat label="Queue time, median" value={minutes(metrics.approvals.queue_minutes_median)} />
          <Stat label="Queue time, p90" value={minutes(metrics.approvals.queue_minutes_p90)} />
          <Stat label="Tool error rate" value={percent(metrics.tools.error_rate)} />
          <Stat label="Cost per conversation" value={`$${metrics.cost_per_conversation_usd}`} />
          <Stat label="Pending approvals" value={String(metrics.approvals.pending)} />
          <Stat label="Tool calls" value={String(metrics.tools.calls)} />
          <Stat label="Total cost" value={`$${metrics.cost_usd}`} />
        </dl>
        <div className="grid gap-6 md:grid-cols-3">
          <Counts title="Handoff guard rejections" rows={metrics.guards.handoff_rejections} name="reason" />
          <Counts title="Risk flags (input guard)" rows={metrics.guards.risk_flags} name="flag" />
          <Counts title="Tool errors" rows={metrics.tools.errors_by_code} name="code" />
        </div>
      </CardContent>
    </Card>
  );
}

export function OpsView() {
  const [switches, setSwitches] = useState<Switches | null>(null);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [days, setDays] = useState(7);

  const refresh = useCallback(async () => {
    const [state, numbers] = await Promise.all([
      call<Switches>("/api/staff/switches"),
      call<Metrics>(`/api/staff/metrics?days=${days}`),
    ]);
    if (state.status === 200) setSwitches(state.body);
    if (numbers.status === 200) setMetrics(numbers.body);
  }, [days]);

  useEffect(() => {
    // Polling an external system: the numbers live in the agent API.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    refresh();
    const poll = setInterval(refresh, REFRESH_MS);
    return () => clearInterval(poll);
  }, [refresh]);

  if (!switches || !metrics) return <p className="text-sm">Loading…</p>;
  return (
    <div className="space-y-6">
      <SwitchPanel switches={switches} onChanged={refresh} />
      <MetricsPanel metrics={metrics} days={days} onDays={setDays} />
    </div>
  );
}
