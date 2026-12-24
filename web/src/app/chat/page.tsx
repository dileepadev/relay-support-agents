import type { Metadata } from "next";

import { ChatApp } from "@/components/chat/chat-app";

export const metadata: Metadata = { title: "Chat | Relay Support Agents (demo)" };

export default function ChatPage() {
  return (
    <main className="flex flex-1 flex-col">
      <ChatApp />
    </main>
  );
}
