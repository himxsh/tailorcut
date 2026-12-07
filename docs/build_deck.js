const pptxgen = require("pptxgenjs");
const { applyTheme } = require("/Users/himeshjain/Library/Application Support/Claude/local-agent-mode-sessions/skills-plugin/acbc704c-e485-4e51-ae35-1d366ca74155/318e6fcf-ece3-4243-8a3c-90cfc1ed477b/skills/pptx/scripts/apply_theme.js");

const OUT = process.argv[2] || "tailorcut.pptx";
const HEX = { ink: "16213A", paper: "FFFFFF", mist: "EEF1F6", chalk: "E4572E", pass: "1F8A70", slate: "5B6478", gold: "F2B134" };
const THEME = {
  name: "Tailorcut", headFontFace: "Cambria", bodyFontFace: "Calibri",
  colors: { dk1: HEX.ink, lt1: HEX.paper, dk2: HEX.slate, lt2: HEX.mist, accent1: HEX.chalk, accent2: HEX.pass,
    accent3: HEX.gold, accent4: "3A6EA5", accent5: "8E5572", accent6: "9AA3B5", hlink: "3A6EA5", folHlink: "8E5572" },
};

const pres = new pptxgen();
pres.layout = "LAYOUT_16x9"; // 10 x 5.625
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.title = "Tailorcut";
pres.author = "Himesh";
const C = pres.SchemeColor;

pres.defineSlideMaster({
  title: "DARK", background: { color: C.text1 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.6, y: 1.5, w: 8.8, h: 1.2, fontSize: 44, bold: true, color: C.background1, valign: "bottom", align: "left", margin: 0 }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: 0.6, y: 2.85, w: 8.4, h: 1.2, fontSize: 18, color: C.background2, valign: "top", margin: 0 }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "CONTENT", background: { color: C.background1 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.5, y: 0.35, w: 9, h: 0.7, fontSize: 28, bold: true, color: C.text1, valign: "top", align: "left", margin: 0 }, text: "" } },
    { text: { text: "Tailorcut · Infer-a-thon Track 2: Agentic Engineering", options: { x: 0.5, y: 5.2, w: 6, h: 0.25, fontSize: 10, color: C.text2, margin: 0 } } },
  ],
  slideNumber: { x: 9.0, y: 5.2, w: 0.5, h: 0.25, fontSize: 10, color: C.text2, align: "right" },
});

const S = (n) => n; // section helper
let sec = null;
function slide(master, section) {
  if (section !== sec) { pres.addSection({ title: section }); sec = section; }
  return pres.addSlide({ masterName: master, sectionTitle: section });
}
function card(s, name, x, y, w, h, fill) {
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { objectName: name, x, y, w, h, rectRadius: 0.08, fill: { color: fill || C.background2 }, line: { type: "none" } });
}
function dot(s, name, x, y, d, fill, label) {
  s.addShape(pres.shapes.OVAL, { objectName: name, x, y, w: d, h: d, fill: { color: fill }, line: { type: "none" } });
  s.addText(label, { isTextBox: true, objectName: name + " label", x, y, w: d, h: d, fontSize: 14, bold: true, color: C.background1, align: "center", valign: "middle", margin: 0 });
}
const T = (s, text, o) => s.addText(text, Object.assign({ isTextBox: true, margin: 0 }, o));

// 1. Title
{
  const s = slide("DARK", "Opening");
  s.addText("Tailorcut", { placeholder: "title" });
  s.addText("An agent that moves your app's simple LLM calls onto small specialist models on SIE, and proves every swap before it opens a PR", { placeholder: "body" });
  T(s, "Infer-a-thon with Superlinked · Track 2: Agentic Engineering · github.com/himxsh/tailorcut", { objectName: "footer", x: 0.6, y: 4.75, w: 8.8, h: 0.3, fontSize: 12, color: C.accent3 });
  s.addNotes("Tailorcut is a migration agent. It reads a codebase, finds LLM calls that are really classification, extraction or ranking, rewrites them to small SIE models, and only ships the change if a shadow evaluation proves it is safe.");
}

// 2. Problem
{
  const s = slide("CONTENT", "Problem");
  s.addText("Apps pay frontier prices for small-model jobs", { placeholder: "title" });
  T(s, [
    { text: "Most LLM calls in production code are not open-ended. They pick a label, answer yes or no, pull fields out of text or rank a list.", options: { breakLine: true, paraSpaceAfter: 10 } },
    { text: "Each of those runs on a large chat model, pays for reasoning tokens, and returns free text the code then has to parse.", options: { breakLine: true, paraSpaceAfter: 10 } },
    { text: "Nobody swaps them out by hand, because nobody can prove the small model is as good on their own traffic.", options: {} },
  ], { objectName: "problem text", x: 0.5, y: 1.3, w: 4.9, h: 3.4, fontSize: 16, color: C.text1, valign: "top" });
  card(s, "stat card", 5.9, 1.3, 3.6, 3.4, C.text1);
  T(s, "60 → 3", { objectName: "stat", x: 6.1, y: 1.65, w: 3.2, h: 1.1, fontSize: 54, bold: true, color: C.accent3, fontFace: "Cambria", align: "center" });
  T(s, "credits per call for the FAQ ranker after Tailorcut moved it from a chat model to Qwen3-Reranker-4B, with no loss of accuracy", { objectName: "stat label", x: 6.2, y: 2.9, w: 3.0, h: 1.5, fontSize: 14, color: C.background1, align: "center", valign: "top" });
}

// 3. Pipeline
{
  const s = slide("CONTENT", "How it works");
  s.addText("Eight steps from call site to pull request", { placeholder: "title" });
  const steps = [
    ["Scan", "ast finds OpenAI and Anthropic calls and follows the reply through the code"],
    ["Classify", "label, yes/no, extract, rank, embed or generate, from how the reply is used"],
    ["Samples", "inputs written for a known answer, or your own data; split tune / held-out"],
    ["Before", "the real function runs on every sample, credits metered"],
    ["Convert", "DeepSeek writes a spec: criteria, fields, query; Python checks it"],
    ["Gate", "the rewritten function runs in a copy of the repo on the tune half"],
    ["Escalate", "on failure, a DeepSeek agent with tools fixes the spec or the model"],
    ["Decide", "held-out half decides; pass means a PR with evidence and a test"],
  ];
  steps.forEach(([h, d], i) => {
    const col = i % 4, row = Math.floor(i / 4);
    const x = 0.5 + col * 2.3, y = 1.3 + row * 1.85;
    card(s, `step ${i + 1}`, x, y, 2.1, 1.65, i === 7 ? C.accent2 : C.background2);
    dot(s, `step ${i + 1} number`, x + 0.15, y + 0.15, 0.42, i === 7 ? C.text1 : C.accent1, String(i + 1));
    T(s, h, { objectName: `step ${i + 1} name`, x: x + 0.67, y: y + 0.15, w: 1.3, h: 0.42, fontSize: 16, bold: true, color: i === 7 ? C.background1 : C.text1, valign: "middle" });
    T(s, d, { objectName: `step ${i + 1} text`, x: x + 0.15, y: y + 0.68, w: 1.82, h: 0.9, fontSize: 11, color: i === 7 ? C.background1 : C.text1, valign: "top" });
  });
}

// 4. SIE everywhere
{
  const s = slide("CONTENT", "How it works");
  s.addText("SIE runs the agent and is the migration target", { placeholder: "title" });
  const cols = [
    ["The agent's reasoning", C.accent1, ["DeepSeek V4.1 Flash writes conversions and runs the escalation agent", "GLM-5.3-Flash writes test samples for a known answer", "The demo apps' own \"before\" model is DeepSeek on SIE too"]],
    ["Where calls move to", C.accent2, ["GLiNER2.5-Decide for labels and yes/no", "gliner2 for field extraction", "Qwen3-Reranker-4B for ranking", "DeBERTa zero-shot as a fallback"]],
  ];
  cols.forEach(([h, color, items], i) => {
    const x = 0.5 + i * 4.6;
    card(s, `${h} card`, x, 1.3, 4.3, 3.45);
    s.addShape(pres.shapes.OVAL, { objectName: `${h} icon`, x: x + 0.25, y: 1.5, w: 0.45, h: 0.45, fill: { color }, line: { type: "none" } });
    T(s, h, { objectName: `${h} heading`, x: x + 0.85, y: 1.5, w: 3.3, h: 0.45, fontSize: 18, bold: true, color: C.text1, valign: "middle" });
    T(s, items.map((t, j) => ({ text: t, options: { bullet: true, breakLine: j < items.length - 1, paraSpaceAfter: 8 } })),
      { objectName: `${h} list`, x: x + 0.25, y: 2.15, w: 3.85, h: 2.45, fontSize: 14, color: C.text1, valign: "top" });
  });
  s.addNotes("No OpenAI or Anthropic key is used anywhere. One SIE key runs everything. Credits are read from every SIE reply, so every cost number in this deck is measured, not estimated.");
}

// 5. The gate
{
  const s = slide("CONTENT", "The gate");
  s.addText("Python decides, and knows when not to act", { placeholder: "title" });
  const rules = [
    ["95%", "agreement with the original on the held-out half, which no conversion step has seen"],
    ["≤ 2 pts", "allowed drop in accuracy on samples with a known answer"],
    ["Forgiven", "a disagreement where the small model matches the known answer and the original didn't"],
    ["Tuned", "yes/no thresholds set from SIE probabilities on the tune half only"],
  ];
  rules.forEach(([big, txt], i) => {
    const y = 1.3 + i * 0.88;
    T(s, big, { objectName: `rule ${i + 1} value`, x: 0.5, y, w: 1.9, h: 0.7, fontSize: 26, bold: true, fontFace: "Cambria", color: C.accent1, valign: "middle" });
    T(s, txt, { objectName: `rule ${i + 1} text`, x: 2.5, y, w: 3.2, h: 0.7, fontSize: 13, color: C.text1, valign: "middle" });
  });
  card(s, "pr card", 6.1, 1.3, 3.4, 3.45, C.text1);
  T(s, "A passing site becomes one PR", { objectName: "pr heading", x: 6.35, y: 1.5, w: 2.9, h: 0.5, fontSize: 16, bold: true, color: C.accent3 });
  const pr = ["Only the call expression changes; the code reading resp.choices[0] keeps working", "Evidence: agreement, accuracy, credits per call, disagreements", "A regression test that re-runs the shadow check"];
  T(s, pr.map((t, j) => ({ text: t, options: { bullet: true, breakLine: j < pr.length - 1, paraSpaceAfter: 8 } })),
    { objectName: "pr list", x: 6.35, y: 2.1, w: 2.95, h: 2.5, fontSize: 13, color: C.background1, valign: "top" });
}

// 6. Results chart
{
  const s = slide("CONTENT", "Results");
  s.addText("Writing the conversion beats copying labels", { placeholder: "title" });
  s.addChart(pres.charts.BAR, [{ name: "Gate metric", labels: ["Naive copy", "GLM first", "No memory", "DeepSeek only"], values: [80.1, 90.0, 90.4, 91.3] }], {
    objectName: "gate metric chart", x: 0.5, y: 1.2, w: 5.4, h: 3.6, barDir: "col",
    chartColors: [HEX.slate, HEX.chalk, HEX.chalk, HEX.pass], showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "0.0\"%\"",
    dataLabelFontSize: 12, dataLabelColor: HEX.ink, dataLabelFontFace: "+mn-lt",
    showTitle: true, title: "Mean gate metric over 8 call sites (%)", titleFontSize: 13, titleColor: HEX.ink, titleFontFace: "+mn-lt",
    valAxisMinVal: 50, valAxisMaxVal: 100, valAxisLabelColor: HEX.slate, catAxisLabelColor: HEX.ink, catAxisLabelFontSize: 11, valAxisLabelFontSize: 10,
    catAxisLabelFontFace: "+mn-lt", valAxisLabelFontFace: "+mn-lt", valGridLine: { color: "DDE1E8", size: 0.5 }, catGridLine: { style: "none" }, showLegend: false,
  });
  const facts = [["1 → 3", "sites migrated: GLM first vs DeepSeek only"], ["37%", "fewer credits spent converting with DeepSeek only (10.1k vs 15.9k)"], ["≈ $2.70", "for the whole four-mode evaluation on SIE"]];
  facts.forEach(([big, txt], i) => {
    const y = 1.3 + i * 1.18;
    card(s, `fact ${i + 1}`, 6.2, y, 3.3, 1.02);
    T(s, big, { objectName: `fact ${i + 1} value`, x: 6.4, y: y + 0.1, w: 2.9, h: 0.45, fontSize: 22, bold: true, fontFace: "Cambria", color: C.accent2 });
    T(s, txt, { objectName: `fact ${i + 1} text`, x: 6.4, y: y + 0.55, w: 2.9, h: 0.4, fontSize: 11, color: C.text1 });
  });
  s.addNotes("Two demo apps, 11 call sites, all found and classified correctly; 8 could be gated. The naive baseline copies option names straight from the code. DeepSeek alone migrated the most sites and spent the least on conversion, so it is now the default first model.");
}

// 7. Per-site outcomes
{
  const s = slide("CONTENT", "Results");
  s.addText("What moved, and what the gate turned down", { placeholder: "title" });
  const rows = [
    ["FAQ ranking", "rank", "Qwen3-Reranker-4B", "Migrated in every mode, 95% fewer credits", C.accent2],
    ["Invoice parsing", "extract", "gliner2-large", "Migrated once at 97%, 90% fewer credits", C.accent2],
    ["Spam check", "yes/no", "GLiNER2.5-Decide", "On the line: 91–95% across modes", C.accent3],
    ["Ticket triage, expenses", "label", "GLiNER2.5-Decide", "90–95%, just under the gate, left alone", C.accent3],
    ["Overdue reminder", "yes/no", "GLiNER2.5-Decide", "Within 1–5 points of the gate, left alone", C.accent3],
    ["Fraud risk", "label", "GLiNER2.5-Decide", "57–77%: built to be too hard, rejected", C.accent1],
  ];
  const hdr = ["Call site", "Kind", "Target model", "Outcome"].map((t) => ({ text: t, options: { bold: true, color: C.background1, fill: { color: C.text1 } } }));
  const body = rows.map(([a, b, c, d, col]) => [
    { text: a, options: { bold: true } }, { text: b }, { text: c }, { text: d, options: { color: col, bold: true } }]);
  s.addTable([hdr, ...body], { objectName: "site table", x: 0.5, y: 1.25, w: 9, colW: [2.2, 0.9, 2.0, 3.9], fontSize: 12, color: C.text1, fontFace: "Calibri",
    border: { type: "solid", pt: 0.5, color: "DDE1E8" }, fill: { color: C.background1 }, rowH: 0.42, valign: "middle", margin: 0.06 });
  T(s, "Nothing that missed the gate was changed. Embeddings are reported, not rewritten: switching embedders means re-indexing stored vectors.", { objectName: "table note", x: 0.5, y: 4.45, w: 9, h: 0.5, fontSize: 12, italic: true, color: C.text2 });
}

// 8. Honest findings
{
  const s = slide("CONTENT", "Results");
  s.addText("Real data is harder, and the gate caught it", { placeholder: "title" });
  const items = [
    ["Real SMS spam", "On 160 real messages from the SMS Spam Collection, the spam swap scored 87.4% against 94.5% on synthetic samples. The gate rejected it.", C.accent1],
    ["Cheap first model", "GLM-5.3-Flash first cost more than DeepSeek alone, because its reasoning tokens are pricier. DeepSeek is now the default.", C.accent3],
    ["Memory", "Reusing past conversions made no measurable difference over 8 sites. More sites are needed to tell.", C.text2],
    ["Real repos", "The author's own repos had one free-text call and calls through raw HTTP and wrappers that the scanner can't see yet.", C.accent2],
  ];
  items.forEach(([h, t, col], i) => {
    const col2 = i % 2, row = Math.floor(i / 2);
    const x = 0.5 + col2 * 4.6, y = 1.3 + row * 1.75;
    card(s, `${h} card`, x, y, 4.4, 1.55);
    s.addShape(pres.shapes.OVAL, { objectName: `${h} icon`, x: x + 0.2, y: y + 0.2, w: 0.32, h: 0.32, fill: { color: col }, line: { type: "none" } });
    T(s, h, { objectName: `${h} heading`, x: x + 0.65, y: y + 0.18, w: 3.6, h: 0.36, fontSize: 16, bold: true, color: C.text1, valign: "middle" });
    T(s, t, { objectName: `${h} text`, x: x + 0.2, y: y + 0.65, w: 4.0, h: 0.85, fontSize: 12, color: C.text1, valign: "top" });
  });
}

// 9. Close
{
  const s = slide("DARK", "Close");
  s.addText("Try it on your own code", { placeholder: "title" });
  s.addText([
    { text: "tailorcut scan ./your_app", options: { fontFace: "Courier New", breakLine: true } },
    { text: "tailorcut run ./your_app --samples 160", options: { fontFace: "Courier New", breakLine: true } },
    { text: "One SIE key, no other provider. PR bundles are dry-run by default.", options: {} },
  ], { placeholder: "body" });
  T(s, "Next: catch raw-HTTP and wrapper calls, gate on real logged traffic, migrate embeddings with re-indexing", { objectName: "next", x: 0.6, y: 4.35, w: 8.8, h: 0.35, fontSize: 13, color: C.accent3 });
  T(s, "github.com/himxsh/tailorcut", { objectName: "repo", x: 0.6, y: 4.8, w: 8.8, h: 0.3, fontSize: 13, bold: true, color: C.background1 });
}

(async () => {
  await pres.writeFile({ fileName: OUT });
  await applyTheme(OUT, THEME);
  console.log("wrote", OUT);
})();
