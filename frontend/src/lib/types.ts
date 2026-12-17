// JSON shapes returned by src/tailorcut/web.py (POST /api/scan, GET /api/site).

export type SiteStatus = "convertible" | "held" | "skipped";
/** Classifier kinds from rules.yaml; kept open so a new kind still renders. */
export type TaskKind = "label" | "yes_no" | "extract" | "rank" | "embed" | "generate" | (string & {});
export type Via = "sdk" | "langchain" | "http" | "wrapper" | (string & {});

/** One row of a scan (web.scan_dir `out`). */
export interface ScanSite {
  id: string;
  path: string;
  line: number;
  function: string | null;
  task: TaskKind;
  via: Via;
  status: SiteStatus;
  reason: string;
  confidence: number;
  target_model: string | null;
}

export interface ScanSummary {
  sites: number;
  convertible: number;
  held: number;
  skipped: number;
  parse_errors: number;
}

/** POST /api/scan 200 (web.build_response + cached). */
export interface ScanResponse {
  repo: string; // https://github.com/owner/name
  commit: string; // 40-char sha
  files_scanned: number;
  sites: ScanSite[];
  summary: ScanSummary;
  cached: boolean;
}

/** Source around the call (web.snippet). `call` is [first, last] line of the call. */
export interface Snippet {
  start: number;
  lines: string[];
  call: [number, number];
  truncated: boolean;
}

/** Before/after of the rewrite (web.rewrite_preview). */
export interface RewritePreview {
  start: number;
  before: string[];
  after: string[];
  truncated: boolean;
  import: string;
  cascade: boolean;
}

/** One call site's detail (web.scan_dir `details[sid]`). */
export interface SiteDetail extends ScanSite {
  end_line: number;
  api: string;
  sdk_call: string | null;
  model: string | null;
  needs_check: boolean;
  reasons: string[];
  labels: string[];
  fields: string[];
  prompt: string | null;
  system: string | null;
  response_format: string | null;
  snippet: Snippet | null;
  rewrite: RewritePreview | null;
  movable_if: string | null;
}

/** GET /api/site 200 (Scanner.site). */
export interface SiteResponse {
  repo: string;
  commit: string;
  min_confidence: number;
  site: SiteDetail;
}

/** Any non-2xx body. `not_cached` is set by GET /api/site when the scan left memory. */
export interface ApiError {
  error?: string;
  not_cached?: boolean;
}
