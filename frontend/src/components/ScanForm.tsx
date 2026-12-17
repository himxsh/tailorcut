"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { scanRepo } from "@/lib/api";
import ScanResults, { type ScanState } from "./ScanResults";

const GITHUB = "https://github.com/himxsh/tailorcut";
const UNREACHABLE = "Could not reach the Tailorcut scan server. Please try again in a moment.";

/** Coming back from a call's detail page: /?repo=owner/name re-runs that scan (served from the API's cache). */
function RescanFromQuery({ onRepo }: { onRepo: (repo: string) => void }) {
  const again = useSearchParams().get("repo");
  useEffect(() => {
    if (again) onRepo(/^(https:\/\/)?github\.com\//.test(again) ? again : "github.com/" + again);
  }, [again, onRepo]);
  return null;
}

/** The hero's repo form (POST /api/scan) and the results under it. */
export default function ScanForm() {
  const [value, setValue] = useState("");
  const [state, setState] = useState<ScanState>({ kind: "idle" });
  const busy = useRef(false);
  const valueRef = useRef(value);
  const resultsRef = useRef<HTMLElement>(null);

  const run = useCallback(async (raw: string) => {
    if (busy.current) return;
    const repo = raw.trim();
    if (!repo) {
      setState({ kind: "error", message: "Enter a public GitHub repository, e.g. https://github.com/owner/name" });
      return;
    }
    busy.current = true;
    setState({ kind: "loading" });
    try {
      const res = await scanRepo(repo);
      if (res.ok) setState({ kind: "done", data: res.data });
      else setState({ kind: "error", message: res.data.error || `Scan failed (HTTP ${res.status})` });
    } catch (err) {
      const message = err instanceof TypeError ? UNREACHABLE : err instanceof Error && err.message ? err.message : "Scan failed";
      setState({ kind: "error", message });
    } finally {
      busy.current = false;
    }
  }, []);

  const fromQuery = useCallback(
    (repo: string) => {
      if (valueRef.current) return;
      valueRef.current = repo;
      setValue(repo);
      void run(repo);
      requestAnimationFrame(() => resultsRef.current?.scrollIntoView({ block: "start" }));
    },
    [run],
  );

  return (
    <>
      <form
        className="scan"
        id="scan-form"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          void run(value);
        }}
      >
        <div className="scan-row">
          <label htmlFor="repo-input" className="sr-only">
            GitHub repository to scan
          </label>
          <span className="prefix" aria-hidden="true">
            repo&nbsp;/
          </span>
          <input
            id="repo-input"
            name="repo"
            type="text"
            inputMode="url"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            placeholder="github.com/owner/repo"
            value={value}
            onChange={(e) => {
              valueRef.current = e.target.value;
              setValue(e.target.value);
            }}
          />
          <button type="submit" className="btn btn-primary btn-sm">
            Scan <span className="arr" aria-hidden="true">&rarr;</span>
          </button>
        </div>
        <div className="scan-meta">
          <a href={GITHUB} rel="noopener">
            View on GitHub
          </a>
          <a href="#how">How it works</a>
        </div>
      </form>
      <section id="scan-results" ref={resultsRef} aria-live="polite" aria-label="Scan results" hidden={state.kind === "idle"}>
        <ScanResults state={state} />
      </section>
      <Suspense fallback={null}>
        <RescanFromQuery onRepo={fromQuery} />
      </Suspense>
    </>
  );
}
