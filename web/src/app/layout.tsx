import type { Metadata } from "next";

import "./globals.css";

export const metadata: Metadata = {
  title: "Relay Support Agents (demo)",
  description: "A multi-agent customer support demo with synthetic data.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="flex min-h-full flex-col font-sans">{children}</body>
    </html>
  );
}
