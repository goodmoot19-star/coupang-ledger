"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";

const TABS = [
  { href: "/", label: "이번 달" },
  { href: "/daily", label: "일별" },
  { href: "/products", label: "상품별" },
  { href: "/purchases", label: "매입·환율" },
  { href: "/inventory", label: "재고" },
  { href: "/payouts", label: "지급" },
  { href: "/status", label: "수집 상태" },
];

export default function BottomNav() {
  const pathname = usePathname();
  const month = useSearchParams().get("month");
  const query = month ? `?month=${month}` : "";
  if (pathname.startsWith("/login")) return null;
  return (
    <nav className="bottom-nav" aria-label="장부 메뉴">
      {TABS.map((tab) => {
        const active = tab.href === "/" ? pathname === "/" : pathname.startsWith(tab.href);
        return (
          <Link
            key={tab.href}
            href={`${tab.href}${["/", "/daily", "/products", "/payouts"].includes(tab.href) ? query : ""}`}
            className={active ? "tab active" : "tab"}
            aria-current={active ? "page" : undefined}
          >
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}
