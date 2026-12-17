"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";
import ScanLink from "./ScanLink";

const GITHUB = "https://github.com/himxsh/tailorcut";

/**
 * Sticky site header. On the landing page it turns solid once the page scrolls;
 * on the detail page it is always solid.
 */
export default function Header({ variant }: { variant: "landing" | "detail" }) {
  const ref = useRef<HTMLElement>(null);
  const landing = variant === "landing";

  useEffect(() => {
    const header = ref.current;
    if (!header || !landing) return;
    const onScroll = () => header.classList.toggle("scrolled", window.scrollY > 24);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, [landing]);

  return (
    <header id="site-header" ref={ref} className={landing ? undefined : "scrolled"}>
      <nav className="wrap" aria-label="Primary">
        {landing ? (
          <a href="#top" className="wordmark" aria-label="Tailorcut, back to top">
            tailorcut<span aria-hidden="true">.</span>
          </a>
        ) : (
          <Link href="/" className="wordmark" aria-label="Tailorcut, home">
            tailorcut<span aria-hidden="true">.</span>
          </Link>
        )}
        <div className="nav-links">
          {landing ? (
            <>
              <a href="#how" className="hide-sm">How it works</a>
              <a href="#proof" className="hide-sm">Proof</a>
            </>
          ) : (
            <Link href="/#how" className="hide-sm">How it works</Link>
          )}
          <a href={GITHUB} className="hide-sm" rel="noopener">GitHub</a>
          {landing ? (
            <ScanLink className="btn btn-primary btn-sm">Scan a repo</ScanLink>
          ) : (
            <Link href="/#scan-form" className="btn btn-primary btn-sm">Scan a repo</Link>
          )}
        </div>
      </nav>
    </header>
  );
}
