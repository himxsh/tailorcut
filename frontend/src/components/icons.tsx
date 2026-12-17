// Authored 20x20 stroke icons shared by the scan list and the detail page.
const PATHS = {
  forward: "M4 10h11M11 5.5 15.5 10 11 14.5",
  back: "M16 10H5M9 5.5 4.5 10 9 14.5",
} as const;

export function Arrow({ dir, className }: { dir: keyof typeof PATHS; className?: string }) {
  return (
    <svg className={className} viewBox="0 0 20 20" aria-hidden="true" focusable="false">
      <path d={PATHS[dir]} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
