"use client";

import { useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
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

import { call, post } from "./call";

type Entry = {
  id: number;
  ts: string;
  actor_type: string;
  actor_id: string;
  conversation_id: string | null;
  action: string;
  result_code: string;
  policy_version: string | null;
  row_hash: string;
};

type ChainCheck = {
  ok: boolean;
  rows_checked: number;
  first_broken_id: number | null;
  problem: string | null;
};

const FIELDS = [
  { name: "conversation_id", label: "Conversation", placeholder: "CV-…" },
  { name: "customer_id", label: "Customer", placeholder: "C-101" },
  { name: "tool", label: "Tool or action", placeholder: "request_refund" },
] as const;

type Filters = Record<(typeof FIELDS)[number]["name"], string>;

export function AuditView() {
  const [filters, setFilters] = useState<Filters>({ conversation_id: "", customer_id: "", tool: "" });
  const [entries, setEntries] = useState<Entry[] | null>(null);
  const [check, setCheck] = useState<ChainCheck | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function search(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    const query = new URLSearchParams(
      Object.entries(filters).filter(([, value]) => value.trim() !== ""),
    );
    const { status, body } = await call<Entry[] | { detail?: string }>(`/api/staff/audit?${query}`);
    if (status === 200 && Array.isArray(body)) setEntries(body);
    else setError(!Array.isArray(body) && body?.detail ? body.detail : "The search didn't work.");
  }

  async function verify() {
    setBusy(true);
    const { status, body } = await call<ChainCheck>("/api/staff/audit/verify", post());
    setBusy(false);
    if (status === 200) setCheck(body);
    else setError("The chain check didn't run.");
  }

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <CardTitle>Audit log</CardTitle>
          <Button variant="outline" disabled={busy} onClick={verify}>
            Verify chain
          </Button>
        </CardHeader>
        <CardContent className="space-y-4">
          {check && (
            <Alert role="status" variant={check.ok ? "default" : "destructive"} data-testid="chain-check">
              <AlertTitle>
                {check.ok ? "The chain is intact" : `Row ${check.first_broken_id} doesn't fit the chain`}
              </AlertTitle>
              <AlertDescription>
                {check.ok
                  ? `${check.rows_checked} rows checked; every hash matches.`
                  : `${check.problem}. Rows after it can't be trusted either (${check.rows_checked} checked).`}
              </AlertDescription>
            </Alert>
          )}
          <form onSubmit={search} className="grid gap-3 sm:grid-cols-4 sm:items-end">
            {FIELDS.map((field) => (
              <div key={field.name} className="space-y-2">
                <Label htmlFor={`audit-${field.name}`}>{field.label}</Label>
                <Input
                  id={`audit-${field.name}`}
                  placeholder={field.placeholder}
                  value={filters[field.name]}
                  onChange={(e) => setFilters({ ...filters, [field.name]: e.target.value })}
                />
              </div>
            ))}
            <Button type="submit">Search</Button>
          </form>
          {error && (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
          {entries &&
            (entries.length === 0 ? (
              <p className="text-muted-foreground text-sm">No entries match.</p>
            ) : (
              <Table data-testid="audit-entries">
                <TableHeader>
                  <TableRow>
                    <TableHead>#</TableHead>
                    <TableHead>Time</TableHead>
                    <TableHead>Actor</TableHead>
                    <TableHead>Conversation</TableHead>
                    <TableHead>Action</TableHead>
                    <TableHead>Result</TableHead>
                    <TableHead>Policy</TableHead>
                    <TableHead>Row hash</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {entries.map((entry) => (
                    <TableRow key={entry.id}>
                      <TableCell className="tabular-nums">{entry.id}</TableCell>
                      <TableCell>{new Date(entry.ts).toLocaleString()}</TableCell>
                      <TableCell className="font-mono text-xs">{entry.actor_id}</TableCell>
                      <TableCell className="font-mono text-xs">{entry.conversation_id ?? "—"}</TableCell>
                      <TableCell className="font-mono text-xs">{entry.action}</TableCell>
                      <TableCell className="font-mono text-xs">{entry.result_code}</TableCell>
                      <TableCell className="font-mono text-xs">{entry.policy_version ?? "—"}</TableCell>
                      <TableCell className="font-mono text-xs" title={entry.row_hash}>
                        {entry.row_hash.slice(0, 12)}…
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ))}
        </CardContent>
      </Card>
    </div>
  );
}
