import type { Metadata } from "next";
import "./globals.css";
import "../../../shared/portal.css";

export const metadata: Metadata = {
  title: "LoomCommerce · Admin & Learning Console",
  description: "Separate-origin learning governance, eval gates, releases, and analytics console",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-slate-100 text-slate-900 antialiased">{children}</body>
    </html>
  );
}
