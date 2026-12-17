import Link from "next/link";
import { shortRepo, siteHref } from "@/lib/api";
import type { ScanResponse } from "@/lib/types";
import { Arrow } from "./icons";

export type ScanState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "done"; data: ScanResponse };

function plural(n: number, one: string, many: string) {
  return `${n} ${n === 1 ? one : many}`;
}

function Summary({ data }: { data: ScanResponse }) {
  const sites = Array.isArray(data.sites) ? data.sites : [];
  const s = data.summary ?? { convertible: 0, skipped: 0 };
  let text = `${plural(sites.length, "LLM call", "LLM calls")} in ${plural(data.files_scanned || 0, "file", "files")} · ${s.convertible || 0} convertible`;
  if (s.skipped) text += ` · ${s.skipped} in tests`;
  return <p className="scan-summary">{text}</p>;
}

/** The scan's call sites; each row opens that call's detail page. Every repo value renders as text. */
export default function ScanResults({ state }: { state: ScanState }) {
  if (state.kind === "idle") return null;
  if (state.kind === "loading") return <div className="scan-loading">Cloning and scanning…</div>;
  if (state.kind === "error") return <p className="scan-error">{state.message}</p>;

  const { data } = state;
  const sites = Array.isArray(data.sites) ? data.sites : [];
  const repo = shortRepo(data.repo);
  return (
    <>
      <Summary data={data} />
      {sites.length > 0 && (
        <ul className="scan-list">
          {sites.map((site) => {
            const where = `${site.path}:${site.line}${site.function ? ` · ${site.function}()` : ""}`;
            return (
              <li key={site.id} className="scan-item" data-status={site.status}>
                <Link
                  className="scan-link"
                  href={siteHref(repo, data.commit || "", site.id || "")}
                  aria-label={`${where}, ${site.task}, ${site.status}. Open details`}
                >
                  <span className="scan-path">{`${site.path}:${site.line}`}</span>
                  <span className="scan-task">{site.task}</span>
                  <span className="scan-status" data-status={site.status}>
                    {site.status}
                  </span>
                  <Arrow dir="forward" className="scan-go" />
                  <span className="scan-reason">{site.reason}</span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </>
  );
}
