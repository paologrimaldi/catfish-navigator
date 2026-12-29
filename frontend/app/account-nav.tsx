"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { api, type User } from "@/lib/api";

export default function AccountNav() {
  const path = usePathname();
  const [user, setUser] = useState<User | null>(null);

  useEffect(() => {
    if (path !== "/login") api.me().then(setUser).catch(() => setUser(null));
  }, [path]);

  if (path === "/login" || !user) return null;
  return (
    <nav className="account">
      <span className="muted small account-email">{user.email}</span>
      <button className="btn btn-ghost btn-sm" onClick={() => api.logOut().then(() => window.location.assign("/login"))}>
        Sign out
      </button>
      <Link href="/new" className="btn btn-primary btn-sm">New check</Link>
    </nav>
  );
}
