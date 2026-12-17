"use client";

import { useEffect, useRef, useState } from "react";

export interface CopyLine {
  text: string;
  /** Trailing comment, shown dimmed and copied with the line. */
  comment?: string;
}

/** A code figure with a Copy button; copies the lines exactly as shown. */
export default function CopyBlock({ caption, lines, label }: { caption: string; lines: CopyLine[]; label: string }) {
  const [result, setResult] = useState<"idle" | "ok" | "fail">("idle");
  const [status, setStatus] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);

  const copy = () => {
    const text = lines.map((l) => (l.text + (l.comment ?? "")).replace(/\s+$/, "")).join("\n") + "\n";
    const done = (ok: boolean) => {
      setResult(ok ? "ok" : "fail");
      setStatus(ok ? "Workflow copied to the clipboard" : "Copy failed; select the text instead");
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setResult("idle"), 2000);
    };
    if (navigator.clipboard?.writeText) navigator.clipboard.writeText(text).then(() => done(true), () => done(false));
    else done(false);
  };

  return (
    <>
      <figure className="diff" style={{ margin: 0 }}>
        <figcaption className="diff-head mono">
          <span>{caption}</span>
          <button type="button" className="btn btn-ghost copy" onClick={copy}>
            {result === "ok" ? "Copied" : result === "fail" ? "Select and copy" : "Copy"}
          </button>
        </figcaption>
        <div className="diff-body" role="region" aria-label={label} tabIndex={0}>
          <code>
            {lines.map((l, i) => (
              <span key={i} className="ln">
                {l.text === "" ? " " : l.text}
                {l.comment ? <span className="c">{l.comment}</span> : null}
              </span>
            ))}
          </code>
        </div>
      </figure>
      <p className="sr-only" aria-live="polite">
        {status}
      </p>
    </>
  );
}
