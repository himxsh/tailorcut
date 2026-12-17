"use client";

import { useEffect } from "react";

/** Reveals `.r` elements inside `scope` as they scroll in. Content is visible without JS (see layout.tsx). */
export default function Reveal({ scope }: { scope: string }) {
  useEffect(() => {
    const els = document.querySelectorAll<HTMLElement>(`${scope} .r`);
    if (!("IntersectionObserver" in window)) {
      els.forEach((el) => el.classList.add("in"));
      return;
    }
    const io = new IntersectionObserver(
      (entries) => {
        entries.forEach((en) => {
          if (en.isIntersecting) {
            en.target.classList.add("in");
            io.unobserve(en.target);
          }
        });
      },
      { rootMargin: "0px 0px -6% 0px", threshold: 0.06 },
    );
    els.forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, [scope]);
  return null;
}
