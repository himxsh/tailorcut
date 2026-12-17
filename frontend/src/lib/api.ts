import type { ApiError, ScanResponse, SiteResponse } from "./types";

/** Base URL of the Tailorcut API; "" means same origin (dev proxies /api/* to the Python server). */
export const API_BASE = (process.env.NEXT_PUBLIC_API_URL ?? "").replace(/\/+$/, "");

export type ApiResult<T> = { ok: true; status: number; data: T } | { ok: false; status: number; data: ApiError };

async function request<T>(path: string, init?: RequestInit): Promise<ApiResult<T>> {
  // A network failure (server down, CORS refused) rejects with TypeError; callers treat that as unreachable.
  const res = await fetch(API_BASE + path, init);
  const data: unknown = await res.json().catch(() => ({}));
  if (res.ok) return { ok: true, status: res.status, data: data as T };
  return { ok: false, status: res.status, data: (data && typeof data === "object" ? data : {}) as ApiError };
}

export function scanRepo(repo: string): Promise<ApiResult<ScanResponse>> {
  return request<ScanResponse>("/api/scan", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ repo }),
  });
}

export function getSite(repo: string, sha: string, id: string): Promise<ApiResult<SiteResponse>> {
  return request<SiteResponse>("/api/site?" + new URLSearchParams({ repo, sha, id }).toString());
}

export function shortRepo(repo: string): string {
  return String(repo || "").replace(/^https:\/\/github\.com\//, "").replace(/\/+$/, "");
}

export function siteHref(repo: string, sha: string, id: string): string {
  return "/site?" + new URLSearchParams({ repo: shortRepo(repo), sha, id }).toString();
}

/** Back from a detail page: the landing re-runs this repo's scan (served from the API's cache). */
export function backHref(repo: string): string {
  return "/?" + new URLSearchParams({ repo }).toString() + "#scan-results";
}

export function capital(t: unknown): string {
  const s = String(t ?? "");
  return s.charAt(0).toUpperCase() + s.slice(1);
}
