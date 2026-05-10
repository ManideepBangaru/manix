import type { Metadata } from "next";
import "./globals.css";
import { ToastHost } from "@/components/ui/Toast";

export const metadata: Metadata = {
  title: "Manix — Agent Harness",
  description: "Self-hosted multi-agent platform",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen">
        {children}
        <ToastHost />
      </body>
    </html>
  );
}
