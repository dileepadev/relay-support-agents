import type { Metadata } from "next";

import { ConsoleApp } from "@/components/console/console-app";

export const metadata: Metadata = { title: "Approvals console | Relay Support Agents (demo)" };

export default function ConsolePage() {
  return (
    <main className="flex flex-1 flex-col">
      <ConsoleApp />
    </main>
  );
}
