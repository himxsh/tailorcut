"use client";

import type { ReactNode } from "react";

/** "Scan a repo" on the landing page: scrolls the repo input into view and focuses it. */
export default function ScanLink({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <a
      href="#scan-form"
      className={className}
      onClick={(e) => {
        const input = document.getElementById("repo-input");
        if (!input) return;
        e.preventDefault();
        const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        input.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "center" });
        input.focus({ preventScroll: true });
      }}
    >
      {children}
    </a>
  );
}
