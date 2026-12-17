import type { CSSProperties, ReactNode } from "react";

export interface DiffLine {
  /** Gutter: a line number, "+", "−", or blank. */
  g?: string | number;
  /** Spoken name for the gutter mark ("added", "removed"). */
  gLabel?: string;
  text: ReactNode;
  /** ctx | add | del | hit | gap */
  cls?: string;
}

/** A captioned code block (the landing diff, a call's source, a proposed rewrite). All text renders as text. */
export default function Diff({
  caption,
  right,
  lines,
  label,
  change,
  className,
  style,
}: {
  caption: ReactNode;
  right?: ReactNode;
  lines: DiffLine[];
  label: string;
  change?: boolean;
  className?: string;
  style?: CSSProperties;
}) {
  const cls = ["diff", change ? "change" : null, className].filter(Boolean).join(" ");
  return (
    <figure className={cls} style={{ margin: 0, ...style }}>
      <figcaption className="diff-head mono">
        <span>{caption}</span>
        {right}
      </figcaption>
      <div className="diff-body" role="region" aria-label={label} tabIndex={0}>
        <code>
          {lines.map((ln, i) => (
            <span key={i} className={"ln" + (ln.cls ? " " + ln.cls : "")}>
              <span className="g" aria-label={ln.gLabel}>
                {ln.g == null || ln.g === "" ? " " : ln.g}
              </span>
              {ln.text === "" ? " " : ln.text}
            </span>
          ))}
        </code>
      </div>
    </figure>
  );
}
