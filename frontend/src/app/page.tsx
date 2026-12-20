import type { CSSProperties } from "react";
import Diff, { type DiffLine } from "@/components/Diff";
import Footer from "@/components/Footer";
import Header from "@/components/Header";
import Reveal from "@/components/Reveal";
import ScanForm from "@/components/ScanForm";
import ScanLink from "@/components/ScanLink";
import "@/styles/landing.css";

const GITHUB = "https://github.com/himxsh/tailorcut";

/** Reveal-on-scroll stagger. */
const d = (s: number) => ({ "--d": `${s}s` }) as CSSProperties;

const STEPS: [string, string][] = [
  ["Scan", "Walk the Python code and find every LLM call."],
  ["Classify", "Spot the calls that only label, check yes/no, extract fields or rank."],
  ["Shadow test", "Run a specialist model on SIE beside the original, on held-out inputs."],
  ["Gate", "Swap only when the answers match. Otherwise, keep the LLM as fallback."],
  ["Pull request", "Open a PR with the diff and the evidence behind it."],
];

const LLM_CALL = 'client.chat.completions.create(model="gpt-4o", messages=[...]).choices[0].message.content';
const DIFF: DiffLine[] = [
  { g: " ", cls: "ctx", text: "# Label a support ticket as billing, bug or other" },
  { g: "−", cls: "del", text: `reply = ${LLM_CALL}` },
  { g: "+", cls: "add", text: 'reply = sie_client.label(text, ["billing", "bug", "other"],' },
  { g: "+", cls: "add", text: "                         min_confidence=0.82," },
  { g: "+", cls: "add", text: `                         fallback=lambda: ${LLM_CALL})` },
  { g: " ", cls: "ctx", text: "route(ticket, reply)" },
];

export default function Home() {
  return (
    <div className="page-landing">
      <Header variant="landing" />

      <main id="main">
        <div className="hero wrap" id="top">
          <p className="label">LLM call right-sizing for Python</p>
          <h1>
            <span className="line">Your LLM is doing small jobs.</span>{" "}
            <span className="line dim">Give them to small models.</span>
          </h1>
          <div className="hero-foot">
            <p className="lede">
              Tailorcut finds the LLM calls that only label, check, extract or rank, tests a specialist model against
              them, and opens a pull request only when the answers match.
            </p>
            <ScanForm />
          </div>
        </div>

        <section id="how" aria-labelledby="how-h">
          <div className="wrap">
            <div className="sec-head">
              <p className="label r">how it works</p>
              <h2 id="how-h" className="r" style={d(0.08)}>
                Five steps. Nothing ships on a guess.
              </h2>
            </div>
            <ol className="pipeline">
              {STEPS.map(([name, desc], i) => (
                <li key={name} className="r" style={i ? d(i * 0.05) : undefined}>
                  <span className="n" aria-hidden="true">
                    {String(i + 1).padStart(2, "0")}
                  </span>
                  <span className="name-wrap">
                    <span className="name">{name}</span>
                    <span className="desc">{desc}</span>
                  </span>
                </li>
              ))}
            </ol>
          </div>
        </section>

        <section id="proof" aria-labelledby="proof-h">
          <div className="wrap">
            <div className="sec-head">
              <p className="label r">proof</p>
              <h2 id="proof-h" className="r" style={d(0.08)}>
                Measured, not promised.
              </h2>
            </div>
            <dl className="stats">
              <div className="stat r">
                <dt className="num">24%</dt>
                <dd className="cap">
                  of calls on 11 live tasks <b>moved to a small specialist</b>, with the original call kept as fallback.
                </dd>
              </div>
              <div className="stat r" style={d(0.08)}>
                <dt className="num">76%</dt>
                <dd className="cap">
                  of LLM calls <b>found</b> across 68 real open-source repos.
                </dd>
              </div>
              <div className="stat r" style={d(0.16)}>
                <dt className="num">0</dt>
                <dd className="cap">
                  <b>false flags</b> in the labelled set.
                </dd>
              </div>
              <div className="stat r" style={d(0.24)}>
                <dt className="num">10/11</dt>
                <dd className="cap">
                  gate decisions <b>confirmed on 800 fresh inputs</b> each, at 1,000 samples a task.
                </dd>
              </div>
            </dl>
          </div>
        </section>

        <section id="change" aria-labelledby="diff-h">
          <div className="wrap">
            <div className="sec-head">
              <p className="label r">the change</p>
              <h2 id="diff-h" className="r" style={d(0.08)}>
                One line in. The big model stays one line away.
              </h2>
            </div>
            <Diff
              className="r"
              caption="support/triage.py"
              right={
                <span className="stat-ln" aria-label="1 line added, 1 removed">
                  +1 &minus;1
                </span>
              }
              lines={DIFF}
              label="Code diff, scrollable"
            />
            <div className="diff-notes">
              <p className="r">
                <span className="k">Specialist first</span>A small model on Superlinked SIE answers the label.
              </p>
              <p className="r" style={d(0.08)}>
                <span className="k">Confidence cascade</span>Below 0.82, the original call runs, as before.
              </p>
              <p className="r" style={d(0.16)}>
                <span className="k">Evidence attached</span>The PR carries the held-out test that justified the swap.
              </p>
            </div>
          </div>
        </section>

        <section className="closing" aria-labelledby="close-h">
          <div className="wrap">
            <h2 id="close-h" className="r">
              Ship the cheap path. <span className="dim">Keep the safe one.</span>
            </h2>
            <div className="cta-row r" style={d(0.12)}>
              <ScanLink className="btn btn-primary">
                Scan a repo <span className="arr" aria-hidden="true">&rarr;</span>
              </ScanLink>
              <a href={GITHUB} className="btn btn-ghost" rel="noopener">
                View on GitHub
              </a>
            </div>
          </div>
        </section>
      </main>

      <Footer variant="landing" />
      <Reveal scope=".page-landing" />
    </div>
  );
}
