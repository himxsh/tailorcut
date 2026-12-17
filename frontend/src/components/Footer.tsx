import Link from "next/link";

export default function Footer({ variant }: { variant: "landing" | "detail" }) {
  return (
    <footer>
      <div className="wrap mono">
        <span>Built for Superlinked Infer-a-thon &middot; 2026</span>
        {variant === "landing" ? <a href="#top">tailorcut &uarr;</a> : <Link href="/">tailorcut &uarr;</Link>}
      </div>
    </footer>
  );
}
