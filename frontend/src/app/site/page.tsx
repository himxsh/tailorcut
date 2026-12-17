import type { Metadata } from "next";
import { Suspense } from "react";
import Footer from "@/components/Footer";
import Header from "@/components/Header";
import { SiteLoading } from "@/components/SiteDetail";
import SiteQuery from "./SiteQuery";
import "@/styles/detail.css";

export const metadata: Metadata = {
  title: "Call site — Tailorcut",
  description: "One LLM call found by Tailorcut: what it does, where it could move, and the change the gate would test.",
  robots: { index: false },
};

// Static shell; the call is read from the query string and fetched in the browser.
export default function SitePage() {
  return (
    <div className="page-detail">
      <Header variant="detail" />
      <main id="main" className="detail wrap">
        <Suspense fallback={<SiteLoading />}>
          <SiteQuery />
        </Suspense>
      </main>
      <Footer variant="detail" />
    </div>
  );
}
