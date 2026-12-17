"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { backHref, capital, getSite, scanRepo, shortRepo } from "@/lib/api";
import type { SiteDetail as Site, SiteResponse } from "@/lib/types";
import CopyBlock, { type CopyLine } from "./CopyBlock";
import Diff, { type DiffLine } from "./Diff";
import { Arrow } from "./icons";

// One call site's detail: /site?repo=owner/name&sha=<commit>&id=<site id>, read from GET /api/site.
// Every value from the scanned repository renders as React text; nothing from it becomes HTML.

const TASKS: Record<string, [string, string]> = {
  label: ["Label", "picks one answer from a fixed set"],
  yes_no: ["Yes / no check", "answers a yes or no question about a text"],
  extract: ["Extract fields", "copies named fields out of a text"],
  rank: ["Rank", "orders candidates by relevance to a query"],
  embed: ["Embedding", "turns text into vectors"],
  generate: ["Open-ended text", "writes free text; left on the general model"],
};
const VIA: Record<string, string> = {
  sdk: "Direct SDK call",
  langchain: "LangChain chain",
  http: "Raw HTTP request",
  wrapper: "Through a wrapper function",
};

// Static text, copied from examples/workflows/tailorcut.yml.
const WORKFLOW: CopyLine[] = [
  { text: "name: Tailorcut" },
  { text: "" },
  { text: "on:" },
  { text: "  workflow_dispatch:" },
  { text: "  schedule:" },
  { text: '    - cron: "0 6 * * 1"  ', comment: "# Mondays 06:00 UTC" },
  { text: "" },
  { text: "permissions:" },
  { text: "  contents: write" },
  { text: "  pull-requests: write" },
  { text: "" },
  { text: "jobs:" },
  { text: "  tailorcut:" },
  { text: "    runs-on: ubuntu-latest" },
  { text: "    steps:" },
  { text: "      - uses: actions/checkout@v4" },
  { text: "        with:" },
  { text: "          fetch-depth: 0" },
  { text: "      - uses: himxsh/tailorcut@v1" },
  { text: "        with:" },
  { text: "          mode: pr" },
  { text: "          sie-api-key: ${{ secrets.SIE_API_KEY }}" },
  { text: "          github-token: ${{ secrets.GITHUB_TOKEN }}" },
];

interface Action {
  href: string;
  text: string;
  cls: string;
}
type View =
  | { kind: "loading"; text: string }
  | { kind: "state"; main: string; sub?: string | null; actions?: Action[] }
  | { kind: "ready"; data: SiteResponse };

const SCAN_A_REPO: Action = { href: "/#scan-form", text: "Scan a repo", cls: "btn btn-primary" };

function unquote(t: unknown): string {
  return String(t).replace(/^(['"])(.*)\1$/, "$2");
}

/** A text with {placeholders} dimmed. */
function PromptBlock({ text }: { text: string }) {
  return (
    <pre className="prompt">
      {String(text)
        .split(/(\{[^{}\n]*\})/)
        .map((part, i) => (!part ? null : i % 2 ? <span key={i} className="ph">{part}</span> : part))}
    </pre>
  );
}

function Part({ id, title, intro, children }: { id: string; title: string; intro?: string; children?: ReactNode }) {
  return (
    <section className="part" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {intro ? <p className="intro">{intro}</p> : null}
      {children}
    </section>
  );
}

function StateView({ main, sub, actions }: { main: string; sub?: string | null; actions?: Action[] }) {
  return (
    <div className="state">
      <p>{main}</p>
      {sub ? <p className="sub">{sub}</p> : null}
      {actions?.length ? (
        <div className="cta-row">
          {actions.map((a) => (
            <Link key={a.href + a.text} href={a.href} className={a.cls}>
              {a.text}
            </Link>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function Fact({ term, value, sub, code, num, children }: {
  term: string;
  value: string;
  sub?: string | null;
  code?: boolean;
  num?: boolean;
  children?: ReactNode;
}) {
  const cls = [code ? "code" : null, num ? "num" : null].filter(Boolean).join(" ") || undefined;
  return (
    <div className="fact">
      <dt>{term}</dt>
      <dd className={cls}>
        {value}
        {sub ? <span className="sub">{sub}</span> : null}
        {children}
      </dd>
    </div>
  );
}

function Detail({ data }: { data: SiteResponse }) {
  const s: Site = data.site;
  const repo = shortRepo(data.repo);
  const fn = s.function || "<module>";
  const task = TASKS[s.task] ?? [s.task, ""];
  const range = s.end_line > s.line;
  const blob =
    `https://github.com/${repo}/blob/${data.commit}/` +
    s.path.split("/").map(encodeURIComponent).join("/") +
    `#L${s.line}${range ? `-L${s.end_line}` : ""}`;

  const conf = Number(s.confidence) || 0;
  const bar = Number(data.min_confidence) || 0.6;
  const showMark = !(s.task === "generate" && !s.needs_check);
  const confSub = showMark ? `${conf >= bar ? "above" : "under"} the ${bar.toFixed(2)} needed to move` : "that it writes open-ended text";

  // Why: the classifier's evidence, in order; the last line is the decision.
  const reasons = (s.reasons || []).slice();
  if (s.status !== "convertible" && s.reason && !reasons.includes(s.reason)) reasons.push(s.reason);

  const hasAsk = s.prompt || s.system || s.labels?.length || s.fields?.length;
  const chips: [string, string[] | undefined][] = [
    ["answers the code accepts", s.labels],
    ["fields the code reads", s.fields],
  ];

  let codeLines: DiffLine[] | null = null;
  const sn = s.snippet;
  if (sn?.lines) {
    const [lo, hi] = sn.call;
    codeLines = sn.lines.map((t, i) => {
      const n = sn.start + i;
      return { g: n, text: t, cls: n >= lo && n <= hi ? "hit" : "ctx" };
    });
    if (sn.truncated) codeLines.push({ g: "", text: "… (call continues)", cls: "gap" });
  }

  const rw = s.rewrite;
  let changeLines: DiffLine[] | null = null;
  if (s.status === "convertible" && rw) {
    changeLines = [
      { g: "+", gLabel: "added", text: rw.import, cls: "add" },
      { g: "", text: "…", cls: "gap" },
      ...rw.before.map((t) => ({ g: "−", gLabel: "removed", text: t, cls: "del" })),
      ...rw.after.map((t) => ({ g: "+", gLabel: "added", text: t, cls: "add" })),
    ];
    if (rw.truncated) changeLines.push({ g: "", text: "… (shortened)", cls: "gap" });
  }

  return (
    <>
      <nav className="crumbs" aria-label="Scan">
        <Link href={backHref(repo)} className="back">
          <Arrow dir="back" />
          {"All calls in " + repo}
        </Link>
        <span className="sep">/</span>
        <span>{"commit " + String(data.commit).slice(0, 7)}</span>
      </nav>

      <h1>
        {fn}
        {s.function ? <span className="paren">()</span> : null}
      </h1>

      <p className="where">
        <span className="file">{`${s.path}:${s.line}${range ? "–" + s.end_line : ""}`}</span>
        <a href={blob} rel="noopener">
          View on GitHub
        </a>
      </p>

      <p className="verdict">
        <span className="lead">
          <span className="scan-status verdict-pill" data-status={s.status}>
            {s.status}
          </span>
          {s.status === "convertible"
            ? `This call can move to ${s.target_model}.`
            : s.status === "skipped"
              ? "This call is in a test file, so it is skipped."
              : "This call stays on the LLM."}
        </span>
        {s.status === "held" ? <span className="why">{" " + capital(s.reason) + "."}</span> : null}
      </p>

      <dl className="facts">
        <Fact term="task" value={task[0]} sub={task[1] || null} />
        <Fact term="confidence" value={conf.toFixed(2)} sub={confSub} num>
          <span className="meter" aria-hidden="true">
            <i style={{ width: `${Math.round(conf * 100)}%` }} />
            {showMark ? <b style={{ left: `${Math.round(bar * 100)}%` }} /> : null}
          </span>
        </Fact>
        <Fact
          term="specialist model"
          value={s.target_model || "none"}
          sub={s.target_model ? "on Superlinked SIE" : "stays on the general model"}
          code={!!s.target_model}
        />
        <Fact term="called through" value={VIA[s.via] || s.via} sub={s.model ? "model " + unquote(s.model) : s.sdk_call || ""} />
      </dl>

      {reasons.length > 0 && (
        <Part
          id="why-h"
          title={"Why the classifier says " + task[0].toLowerCase()}
          intro="Tailorcut decides from what the code does with the reply, not from the prompt alone. This is what it found."
        >
          <ul className="reasons">
            {reasons.map((r, i) => (
              <li key={i} className={s.status !== "convertible" && i === reasons.length - 1 ? "last" : undefined}>
                {capital(r)}
              </li>
            ))}
          </ul>
          {s.needs_check ? (
            <p className="note">
              Only prompt wording points to a task here, so it is left alone until a GLiNER2.5-Decide pass on SIE
              confirms it.
            </p>
          ) : null}
        </Part>
      )}

      {hasAsk ? (
        <Part id="ask-h" title="What it asks" intro="Read from the source. Parts in braces are filled in at run time.">
          <div className="asks">
            {s.system ? (
              <div>
                <p className="block-h">system</p>
                <PromptBlock text={s.system} />
              </div>
            ) : null}
            {s.prompt ? (
              <div>
                <p className="block-h">prompt</p>
                <PromptBlock text={s.prompt} />
              </div>
            ) : null}
            {chips.map(([label, values]) =>
              values?.length ? (
                <div key={label}>
                  <p className="block-h">{label}</p>
                  <ul className="chips" aria-label={label}>
                    {values.map((v, i) => (
                      <li key={i}>{v}</li>
                    ))}
                  </ul>
                </div>
              ) : null,
            )}
          </div>
        </Part>
      ) : null}

      {codeLines && sn ? (
        <Part id="code-h" title="The code">
          <Diff
            caption={s.path}
            lines={codeLines}
            label="Source around the call, scrollable"
            right={<span className="stat-ln">{`lines ${sn.start}–${sn.start + sn.lines.length - 1}`}</span>}
          />
        </Part>
      ) : null}

      {changeLines && rw ? (
        <Part
          id="change-h"
          title="The change the gate would test"
          intro="Produced by Tailorcut’s own rewrite code. Only the call expression changes; the code around it keeps reading the reply as before."
        >
          <Diff
            change
            caption={`${s.path}:${rw.start}`}
            lines={changeLines}
            label="Proposed change, scrollable"
            right={
              <span className="stat-ln" aria-label={`${rw.after.length + 1} lines added, ${rw.before.length} removed`}>
                {`+${rw.after.length + 1} −${rw.before.length}`}
              </span>
            }
          />
          <div className="notes">
            {rw.cascade ? (
              <p className="note">
                <span className="k">CUTOFF is picked by the gate</span>The specialist answers when it is at least this
                sure; below it, the original call runs as the fallback. The gate picks the number on your own inputs.
              </p>
            ) : (
              <p className="note">
                <span className="k">Same reply shape</span>The helper returns an object shaped like the SDK reply, so
                parsing and checks after the call stay as they are.
              </p>
            )}
            <p className="note">
              <span className="k">Preview, not the final spec</span>Options and text are copied from the code here. In
              CI a model writes clearer option names and descriptions first, then the gate tests them.
            </p>
            <p className="note">
              <span className="k">Nothing ships on a guess</span>The pull request opens only if the specialist matches
              the original on held-out inputs.
            </p>
          </div>
        </Part>
      ) : s.status === "convertible" ? (
        <Part
          id="change-h"
          title="The change"
          intro="A preview could not be built from the source alone. The CI run writes the rewrite from a full spec and checks that it parses."
        />
      ) : s.movable_if ? (
        <Part id="move-h" title="What would make it movable">
          <p className="movable">{s.movable_if}</p>
        </Part>
      ) : null}
    </>
  );
}

/** Shown under every call: the same gate, in the user's own CI. */
function CiSection() {
  return (
    <section className="part ci col" aria-labelledby="ci-h" id="ci">
      <h2 id="ci-h">Run the gate in your CI</h2>
      <p className="intro">
        This page only reads code. The gate runs in your own GitHub Actions: it shadow-tests each convertible call on
        held-out inputs and opens a pull request only for the ones whose answers match. Add a repository secret{" "}
        <code>SIE_API_KEY</code>, then commit this file as <code>.github/workflows/tailorcut.yml</code>.
      </p>
      <CopyBlock caption=".github/workflows/tailorcut.yml" lines={WORKFLOW} label="Workflow file, scrollable" />
      <div className="ci-foot">
        <a
          className="btn btn-ghost btn-sm"
          href="https://github.com/himxsh/tailorcut/blob/main/examples/workflows/tailorcut.yml"
          rel="noopener"
        >
          Full example with every option
        </a>
      </div>
    </section>
  );
}

export function SiteLoading({ text = "Loading call site" }: { text?: string }) {
  return (
    <div className="col" id="view" aria-live="polite" aria-busy="true">
      <p className="loading">{text}</p>
    </div>
  );
}

interface Params {
  repo: string;
  sha: string;
  id: string;
}

function valid(p: Params) {
  return /^[\w.-]+\/[\w.-]+$/.test(p.repo) && /^[0-9a-f]{40}$/.test(p.sha) && !!p.id;
}

/** Loads one call (re-scanning once if the API's in-memory scan expired) and renders it. Remount per query. */
export default function SiteDetail({ repo, sha, id }: Params) {
  const p: Params = { repo: shortRepo(repo), sha, id };
  const ok = valid(p);
  const [view, setView] = useState<View>({ kind: "loading", text: "Loading call site" });

  useEffect(() => {
    if (!ok) return;
    let live = true;
    const set = (v: View) => {
      if (live) setView(v);
    };
    const back = (text: string, cls = "btn btn-primary"): Action => ({ href: backHref(p.repo), text, cls });

    const load = async (rescanned: boolean): Promise<void> => {
      const r = await getSite(p.repo, p.sha, p.id);
      if (r.ok) return set({ kind: "ready", data: r.data });
      if (r.data.not_cached && !rescanned) return rescan();
      set({
        kind: "state",
        main: r.data.error ? capital(r.data.error) + "." : `Could not load this call (HTTP ${r.status}).`,
        sub: r.status === 404 ? "The link may point to a call that no longer exists at this commit." : null,
        actions: [back("See all calls in " + p.repo)],
      });
    };

    // The API keeps scans in memory only. An old link re-scans the repo, and works if it is still at that commit.
    const rescan = async (): Promise<void> => {
      set({ kind: "loading", text: `This scan is no longer in memory. Scanning ${p.repo} again` });
      const r = await scanRepo("https://github.com/" + p.repo);
      if (!r.ok) {
        return set({ kind: "state", main: capital(r.data.error || "The scan failed") + ".", actions: [SCAN_A_REPO] });
      }
      if (r.data.commit !== p.sha) {
        return set({
          kind: "state",
          main: "The repository has moved on since this link was made.",
          sub: `This link points to commit ${p.sha.slice(0, 7)}; the default branch is now at ${String(r.data.commit).slice(0, 7)}.`,
          actions: [back("See calls at the new commit")],
        });
      }
      return load(true);
    };

    load(false).catch(() =>
      set({
        kind: "state",
        main: "Could not reach the Tailorcut server.",
        sub: "The scan server may be waking up. Please try again in a moment.",
        actions: [back("Back to the scan", "btn btn-ghost")],
      }),
    );
    return () => {
      live = false;
    };
    // Params are fixed for this instance (the page remounts it per query string).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const ready = view.kind === "ready" ? view.data : null;
  useEffect(() => {
    if (!ready) return;
    const s = ready.site;
    document.title = `${s.function || "<module>"}${s.function ? "()" : ""} · ${shortRepo(ready.repo)} — Tailorcut`;
  }, [ready]);

  if (!ok) {
    return (
      <div className="col" id="view" aria-live="polite" aria-busy="false">
        <StateView
          main="This link is missing which call to show."
          sub="Open a call from a scan to see its details."
          actions={[SCAN_A_REPO]}
        />
      </div>
    );
  }
  if (view.kind === "loading") return <SiteLoading text={view.text} />;
  return (
    <>
      <div className="col" id="view" aria-live="polite" aria-busy="false">
        {view.kind === "ready" ? <Detail data={view.data} /> : <StateView {...view} />}
      </div>
      {view.kind === "ready" ? <CiSection /> : null}
    </>
  );
}
