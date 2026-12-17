"use client";

import { useSearchParams } from "next/navigation";
import SiteDetail from "@/components/SiteDetail";

/** Reads repo, sha and id from the URL; a new query string remounts the detail view. */
export default function SiteQuery() {
  const q = useSearchParams();
  const repo = q.get("repo") || "";
  const sha = q.get("sha") || "";
  const id = q.get("id") || "";
  return <SiteDetail key={`${repo}\n${sha}\n${id}`} repo={repo} sha={sha} id={id} />;
}
