import Link from "next/link";

import { buttonVariants } from "@/components/ui/button";

export default function Home() {
  return (
    <main className="mx-auto flex max-w-xl flex-1 flex-col justify-center gap-6 p-6">
      <h1 className="text-3xl font-semibold">Relay Support Agents</h1>
      <p className="text-muted-foreground">
        A demo of a multi-agent support assistant for a fictional store. Every customer, order and
        conversation is synthetic.
      </p>
      <nav aria-label="Demo" className="flex gap-3">
        <Link href="/chat" className={buttonVariants()}>
          Customer chat
        </Link>
        <Link href="/console" className={buttonVariants({ variant: "outline" })}>
          Approvals console
        </Link>
      </nav>
    </main>
  );
}
