import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: "Catfish Navigator",
  description: "Check that the person you're talking to is who they say they are.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header className="topbar">
          <Link href="/" className="brand">
            <span className="brand-mark" aria-hidden>◎</span> Catfish Navigator
          </Link>
          <nav>
            <Link href="/new" className="btn btn-primary btn-sm">New check</Link>
          </nav>
        </header>
        <main className="container">{children}</main>
        <footer className="footer">
          Public sources only · robots.txt respected · no addresses, phone numbers, family, health or finances
        </footer>
      </body>
    </html>
  );
}
