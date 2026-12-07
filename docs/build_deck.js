// Tailorcut submission deck. Run: NODE_PATH=<dir with pptxgenjs>/node_modules node build_deck.js out.pptx
const pptxgen = require("pptxgenjs");
const { applyTheme } = require(process.env.APPLY_THEME);

const OUT = process.argv[2] || "tailorcut.pptx";
const HEX = {
  ink: "15171A", white: "FFFFFF", fog: "F2F3F4", rule: "D5D8DC", mute: "565C64",
  cut: "D2361B",   // vermilion: the brand, the scissors
  pass: "0F7A4B",  // only ever means "passed the gate"
  addBg: "E3F2EA", delBg: "FBE4DF",
};
const THEME = {
  name: "Tailorcut", headFontFace: "Avenir Next Condensed", bodyFontFace: "Charter",
  colors: { dk1: HEX.ink, lt1: HEX.white, dk2: HEX.mute, lt2: HEX.fog, accent1: HEX.cut, accent2: HEX.pass,
    accent3: "B8862B", accent4: "3D5A80", accent5: "7A4E6E", accent6: "8A9099", hlink: "3D5A80", folHlink: "7A4E6E" },
};
const HEAD = "Avenir Next Condensed", BODY = "Charter", CODE = "Menlo";

const pres = new pptxgen();
pres.layout = "LAYOUT_16x9"; // 10 x 5.625 in
pres.theme = { headFontFace: HEAD, bodyFontFace: BODY };
pres.title = "Tailorcut";
const C = pres.SchemeColor;

pres.defineSlideMaster({ title: "CUT", background: { color: C.accent1 }, objects: [] });
pres.defineSlideMaster({
  title: "PAGE", background: { color: C.background1 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.6, y: 0.42, w: 8.8, h: 0.62, fontSize: 30, bold: true,
      color: C.text1, align: "left", valign: "top", margin: 0, fontFace: HEAD } , text: "" } },
    { text: { text: "Tailorcut", options: { x: 0.6, y: 5.18, w: 3, h: 0.22, fontSize: 9, bold: true, color: C.accent1, fontFace: HEAD, margin: 0 } } },
  ],
  slideNumber: { x: 9.0, y: 5.18, w: 0.4, h: 0.22, fontSize: 9, color: C.text2, align: "right", fontFace: HEAD },
});

let sec = null;
function slide(master, section) {
  if (section !== sec) { pres.addSection({ title: section }); sec = section; }
  return pres.addSlide({ masterName: master, sectionTitle: section });
}
const T = (s, text, o) => s.addText(text, Object.assign({ isTextBox: true, margin: 0, fontFace: BODY }, o));
const rule = (s, name, x, y, w, color) => s.addShape(pres.shapes.LINE, { objectName: name, x, y, w, h: 0, line: { color: color || HEX.rule, width: 0.75 } });

// ---------- 1. Cover ----------
{
  const s = slide("CUT", "Opening");
  T(s, "Tailorcut", { objectName: "wordmark", x: 0.6, y: 0.9, w: 8.8, h: 1.7, fontSize: 104, bold: true, fontFace: HEAD, color: C.background1, valign: "bottom" });
  T(s, "Finds the LLM calls in your code that are really classifiers, moves them to small models on SIE, and ships only the swaps it can prove.",
    { objectName: "promise", x: 0.6, y: 2.75, w: 6.6, h: 1.0, fontSize: 18, color: C.background1, valign: "top", lineSpacingMultiple: 1.15 });
  T(s, "Infer-a-thon with Superlinked  ·  Track 2: Agentic Engineering  ·  github.com/himxsh/tailorcut",
    { objectName: "event", x: 0.6, y: 4.85, w: 8.8, h: 0.3, fontSize: 11, fontFace: HEAD, color: C.text1, bold: true });
  s.addNotes("Tailorcut is a migration agent for one specific kind of waste: LLM calls that are really classification, extraction or ranking. It rewrites them to small specialist models on SIE and only opens a pull request when a shadow evaluation shows the swap is safe.");
}

// ---------- 2. The waste ----------
{
  const s = slide("PAGE", "Problem");
  s.addText("A ranker wearing a chat model's price tag", { placeholder: "title" });
  const code = [
    "def rank_faqs(question, faqs, k=3):",
    "    listing = \"\\n\".join(f\"[{i}] {t}\" for ...)",
    "    resp = client.chat.completions.create(",
    "        model=MODEL,",
    "        messages=[{\"role\": \"user\", \"content\":",
    "          f\"Rank these FAQ entries ... return the {k}\"",
    "          f\" most relevant ids as a JSON list. ...\"}],",
    "    )",
    "    ids = json.loads(resp.choices[0].message.content)",
    "    return [i for i in ids if i in faqs][:k]",
  ];
  s.addShape(pres.shapes.RECTANGLE, { objectName: "code panel", x: 0.6, y: 1.35, w: 5.3, h: 3.0, fill: { color: C.background2 }, line: { type: "none" } });
  T(s, code.map((l, i) => ({ text: l, options: { breakLine: i < code.length - 1 } })),
    { objectName: "original code", x: 0.8, y: 1.5, w: 5.0, h: 2.75, fontSize: 10, fontFace: CODE, color: C.text1, valign: "top", lineSpacingMultiple: 1.2 });
  T(s, "helpdesk/faq.py, as written", { objectName: "code caption", x: 0.6, y: 4.45, w: 5.3, h: 0.25, fontSize: 10, color: C.text2, italic: true });
  T(s, [
    { text: "It picks three ids from a list.", options: { breakLine: true, bold: true, color: HEX.ink } },
    { text: "Each call pays a 763B-parameter chat model about 60 credits and waits 3.5 seconds for it, then parses free text.", options: { breakLine: true, paraSpaceAfter: 14 } },
    { text: "Most LLM calls in real code look like this: ", options: {} },
    { text: "pick a label, answer yes or no, pull out fields, rank a list.", options: { bold: true } },
  ], { objectName: "argument", x: 6.3, y: 1.35, w: 3.1, h: 3.4, fontSize: 15, color: C.text1, valign: "top", lineSpacingMultiple: 1.2 });
  s.addNotes("Nobody swaps these by hand because nobody can prove the small model is as good on their own traffic. Tailorcut produces that proof.");
}

// ---------- 3. The diff ----------
{
  const s = slide("PAGE", "What it does");
  s.addText("Tailorcut rewrites the call and nothing else", { placeholder: "title" });
  const lines = [
    [" ", "def rank_faqs(question, faqs, k=3):"],
    [" ", "    listing = \"\\n\".join(...)"],
    ["-", "    resp = client.chat.completions.create("],
    ["-", "        model=MODEL, messages=[{... \"Rank these FAQ entries ...\"}],"],
    ["+", "    resp = sie_client.rank("],
    ["+", "        question, faqs, k=k,"],
    ["+", "        instruction=\"An FAQ entry is relevant if it directly"],
    ["+", "            answers or addresses the user's question.\","],
    ["+", "        model=\"Qwen/Qwen3-Reranker-4B\","],
    [" ", "    )"],
    [" ", "    ids = json.loads(resp.choices[0].message.content)"],
    [" ", "    return [i for i in ids if i in faqs][:k]"],
  ];
  const x = 0.6, y0 = 1.3, lh = 0.27, w = 6.0;
  lines.forEach(([m, l], i) => {
    const y = y0 + i * lh;
    if (m !== " ") s.addShape(pres.shapes.RECTANGLE, { objectName: `diff bg ${i + 1}`, x, y, w, h: lh, fill: { color: m === "+" ? HEX.addBg : HEX.delBg }, line: { type: "none" } });
    T(s, [{ text: m === " " ? "  " : m + " ", options: { color: m === "+" ? HEX.pass : m === "-" ? HEX.cut : HEX.mute, bold: true } }, { text: l, options: {} }],
      { objectName: `diff line ${i + 1}`, x: x + 0.1, y, w: w - 0.15, h: lh, fontSize: 9.5, fontFace: CODE, color: C.text1, valign: "middle" });
  });
  T(s, "patch.diff from the PR bundle, shortened", { objectName: "diff caption", x, y: y0 + lines.length * lh + 0.12, w, h: 0.25, fontSize: 10, color: C.text2, italic: true });
  const facts = [["Model on SIE", "Qwen3-Reranker-4B"], ["Credits per call", "59.7 → 2.5"], ["Latency", "3.5 s → 0.4 s"], ["Reply shape", "unchanged for the caller"]];
  facts.forEach(([k, v], i) => {
    const fy = 1.3 + i * 0.82;
    T(s, k, { objectName: `fact ${i + 1} key`, x: 6.9, y: fy, w: 2.5, h: 0.26, fontSize: 11, color: C.text2, fontFace: HEAD, bold: true });
    T(s, v, { objectName: `fact ${i + 1} value`, x: 6.9, y: fy + 0.28, w: 2.5, h: 0.4, fontSize: 15, color: C.text1 });
    if (i < facts.length - 1) rule(s, `fact rule ${i + 1}`, 6.9, fy + 0.74, 2.5);
  });
  s.addNotes("The helper returns an object shaped like the SDK reply, so the parsing, checks and fallbacks in the original function keep working. The PR also adds _tailorcut/sie_client.py, an evidence file and a regression test.");
}

// ---------- 4. The loop ----------
{
  const s = slide("PAGE", "What it does");
  s.addText("Read, measure, convert, then let the data decide", { placeholder: "title" });
  const steps = [
    ["Scan", "ast finds OpenAI and Anthropic calls"],
    ["Classify", "by how the reply is used, not the prompt"],
    ["Samples", "written for a known answer, or real data"],
    ["Before", "the original runs on every sample"],
    ["Convert", "DeepSeek writes criteria, fields or a query"],
    ["Gate", "rewritten code runs in a repo copy"],
    ["Decide", "held-out half; pass means a PR"],
  ];
  const x0 = 0.6, step = 8.8 / steps.length, ly = 2.55;
  rule(s, "spine", x0, ly, 8.8 - step + 0.12, HEX.ink);
  steps.forEach(([h, d], i) => {
    const x = x0 + i * step;
    const hot = h === "Convert" || h === "Gate";
    s.addShape(pres.shapes.OVAL, { objectName: `node ${h}`, x: x - 0.0, y: ly - 0.09, w: 0.18, h: 0.18, fill: { color: h === "Decide" ? HEX.pass : hot ? HEX.cut : HEX.ink }, line: { type: "none" } });
    T(s, h, { objectName: `step ${h}`, x, y: ly - 0.62, w: step - 0.1, h: 0.4, fontSize: 18, bold: true, fontFace: HEAD, color: h === "Decide" ? C.accent2 : C.text1, valign: "bottom" });
    T(s, d, { objectName: `step ${h} note`, x, y: ly + 0.25, w: step - 0.12, h: 0.9, fontSize: 10.5, color: C.text1, valign: "top" });
  });
  // the loop back from Gate to Convert
  const gx = x0 + 5 * step + 0.09, cx = x0 + 4 * step + 0.09, by = 3.55;
  s.addShape(pres.shapes.LINE, { objectName: "loop down", x: gx, y: ly + 0.95, w: 0, h: by - ly - 0.95, line: { color: HEX.cut, width: 1.25 } });
  s.addShape(pres.shapes.LINE, { objectName: "loop across", x: cx, y: by, w: gx - cx, h: 0, line: { color: HEX.cut, width: 1.25 } });
  s.addShape(pres.shapes.LINE, { objectName: "loop up", x: cx, y: ly + 0.95, w: 0, h: by - ly - 0.95, line: { color: HEX.cut, width: 1.25, endArrowType: "triangle" }, flipV: true });
  T(s, [{ text: "On failure, a DeepSeek agent gets the disagreements and tools: ", options: {} },
        { text: "run_gate, read_call_site, search_catalog, try_fallback_model.", options: { fontFace: CODE, fontSize: 10 } },
        { text: " Up to five tries, then it gives up and says why.", options: {} }],
    { objectName: "loop note", x: cx, y: by + 0.18, w: 9.4 - cx, h: 0.8, fontSize: 11.5, color: C.text1, valign: "top" });
  T(s, "Python checks every spec before it runs: names in scope, replies the code accepts, the model's 256-token limit.",
    { objectName: "check note", x: x0, y: by + 0.18, w: 3.3, h: 0.8, fontSize: 11.5, color: C.text2, valign: "top", italic: true });
}

// ---------- 5. The gate ----------
{
  const s = slide("PAGE", "The gate");
  s.addText("A swap ships only if it survives data it never saw", { placeholder: "title" });
  const rules = [
    ["95%", "agreement with the original call on the held-out half (90% for extraction fields, 80% top-5 overlap for ranking)"],
    ["2 points", "the most accuracy on known answers the swap may lose"],
    ["Forgiven", "disagreements where the small model gives the known right answer and the original did not"],
    ["Tune half", "the only data used to write the conversion or set a yes/no threshold"],
  ];
  rules.forEach(([k, v], i) => {
    const y = 1.3 + i * 0.8;
    rule(s, `gate rule line ${i + 1}`, 0.6, y, 8.8);
    T(s, k, { objectName: `gate rule ${i + 1} key`, x: 0.6, y: y + 0.12, w: 2.3, h: 0.6, fontSize: 26, bold: true, fontFace: HEAD, color: C.accent1, valign: "top" });
    T(s, v, { objectName: `gate rule ${i + 1} text`, x: 3.0, y: y + 0.16, w: 6.4, h: 0.6, fontSize: 15, color: C.text1, valign: "top" });
  });
  rule(s, "gate rule line end", 0.6, 1.3 + 4 * 0.8, 8.8);
  T(s, "No model judges the result. The numbers are computed in Python from real outputs, and every cost is read from SIE's own replies.",
    { objectName: "gate footnote", x: 0.6, y: 4.62, w: 8.8, h: 0.4, fontSize: 11, color: C.text2, italic: true });
}

// ---------- 6. Dot plot ----------
{
  const s = slide("PAGE", "Results");
  s.addText("Three of eight passed. The gate left five alone", { placeholder: "title" });
  const sites = [ // held-out gate metric, threshold, passed, note  (DeepSeek-first run)
    ["Invoice parsing", 0.977, 0.90, true, "90% fewer credits"],
    ["Spam check", 0.959, 0.95, true, "48% fewer credits"],
    ["FAQ ranking", 0.863, 0.80, true, "96% fewer credits"],
    ["Overdue reminder", 0.953, 0.95, false, "lost 4.7 accuracy points"],
    ["Order extraction", 0.932, 0.90, false, "lost 5.1 accuracy points"],
    ["Ticket triage", 0.933, 0.95, false, "under the gate"],
    ["Expense category", 0.919, 0.95, false, "under the gate"],
    ["Fraud risk", 0.768, 0.95, false, "built to be too hard"],
  ];
  const lx = 0.6, px = 2.6, pw = 4.6, top = 1.45, rh = 0.42, lo = 0.70, hi = 1.0;
  const X = (v) => px + ((v - lo) / (hi - lo)) * pw;
  [0.7, 0.8, 0.9, 1.0].forEach((v) => {
    s.addShape(pres.shapes.LINE, { objectName: `grid ${v}`, x: X(v), y: top - 0.1, w: 0, h: rh * sites.length, line: { color: HEX.rule, width: 0.5 } });
    T(s, `${Math.round(v * 100)}%`, { objectName: `axis ${v}`, x: X(v) - 0.3, y: top - 0.36, w: 0.6, h: 0.22, fontSize: 9, align: "center", color: C.text2, fontFace: HEAD });
  });
  sites.forEach(([name, v, thr, ok, note], i) => {
    const y = top + i * rh, cy = y + rh / 2 - 0.1;
    T(s, name, { objectName: `site ${i + 1}`, x: lx, y, w: 1.9, h: rh - 0.05, fontSize: 12, color: C.text1, valign: "middle", bold: ok });
    s.addShape(pres.shapes.LINE, { objectName: `threshold ${i + 1}`, x: X(thr), y: y + 0.06, w: 0, h: rh - 0.16, line: { color: HEX.ink, width: 1.5 } });
    s.addShape(pres.shapes.OVAL, { objectName: `score ${i + 1}`, x: X(v) - 0.1, y: cy, w: 0.2, h: 0.2, fill: { color: ok ? HEX.pass : HEX.cut }, line: { type: "none" } });
    T(s, `${(v * 100).toFixed(1)}%  ${note}`, { objectName: `result ${i + 1}`, x: 7.4, y, w: 2.1, h: rh - 0.05, fontSize: 10.5, color: ok ? C.accent2 : C.text1, valign: "middle", bold: ok });
  });
  T(s, [{ text: "Dot: ", options: { bold: true } }, { text: "held-out agreement, correct answers forgiven.  " },
        { text: "Bar: ", options: { bold: true } }, { text: "the site's gate. First run, DeepSeek first. Sites near the line can flip between runs." }],
    { objectName: "plot key", x: 0.6, y: 4.82, w: 8.8, h: 0.25, fontSize: 9.5, color: C.text2 });
  s.addNotes("Two sites cleared the agreement bar but were still refused because accuracy on known answers fell by more than two points. Nothing that missed the gate was changed. Embedding calls are reported but not rewritten, because switching embedders means re-indexing stored vectors.");
}

// ---------- 7. Modes ----------
{
  const s = slide("PAGE", "Results");
  s.addText("Writing the conversion is the work", { placeholder: "title" });
  s.addChart(pres.charts.BAR, [{ name: "Gate metric", labels: ["Labels copied from the code", "GLM-5.3 first, DeepSeek on failure", "Same, without memory", "DeepSeek V4.1 Flash throughout"], values: [80.1, 90.0, 90.4, 91.3] }], {
    objectName: "modes chart", x: 0.5, y: 1.3, w: 5.6, h: 3.4, barDir: "bar", barGapWidthPct: 70,
    chartColors: [HEX.rule, HEX.mute, HEX.mute, HEX.cut], showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "0.0\"%\"",
    dataLabelFontSize: 12, dataLabelColor: HEX.ink, dataLabelFontFace: "+mn-lt", dataLabelFontBold: true,
    valAxisHidden: true, valAxisMinVal: 60, valAxisMaxVal: 100, catAxisLabelColor: HEX.ink, catAxisLabelFontSize: 11, catAxisLabelFontFace: "+mn-lt",
    catAxisLineShow: false, valGridLine: { style: "none" }, catGridLine: { style: "none" }, showLegend: false, catAxisOrientation: "maxMin",
  });
  T(s, [
    { text: "Mean gate metric over the 8 gated sites, first run.", options: { breakLine: true, color: HEX.mute, italic: true, paraSpaceAfter: 12 } },
    { text: "Copying option names from the code falls 11 points short. Extraction suffers most: 64% on order fields.", options: { breakLine: true, paraSpaceAfter: 12 } },
    { text: "DeepSeek first scored highest and spent least converting in both runs (10.1k and 9.7k credits, against 15.9k and 13.8k). It is now the default.", options: { bold: true } },
  ], { objectName: "modes argument", x: 6.5, y: 1.4, w: 2.9, h: 3.3, fontSize: 13.5, color: C.text1, valign: "top", lineSpacingMultiple: 1.15 });
  s.addNotes("GLM-5.3-Flash was meant to be the cheap first try, but its reasoning tokens cost more than DeepSeek's. Memory of past conversions made no measurable difference over 8 sites. The whole four-mode evaluation cost about $2.70 in SIE credits.");
}

// ---------- 8. Real data ----------
{
  const s = slide("PAGE", "Results");
  s.addText("Real data is harder, and the gate caught it", { placeholder: "title" });
  T(s, "94.5%", { objectName: "synthetic value", x: 0.6, y: 1.45, w: 3.6, h: 1.2, fontSize: 72, bold: true, fontFace: HEAD, color: C.text2 });
  T(s, "spam check on synthetic samples, same settings as the real-data run", { objectName: "synthetic label", x: 0.6, y: 2.7, w: 3.4, h: 0.6, fontSize: 13, color: C.text1 });
  T(s, "87.4%", { objectName: "real value", x: 4.6, y: 1.45, w: 3.6, h: 1.2, fontSize: 72, bold: true, fontFace: HEAD, color: C.accent1 });
  T(s, "the same swap on 160 real texts from the SMS Spam Collection", { objectName: "real label", x: 4.6, y: 2.7, w: 3.4, h: 0.6, fontSize: 13, color: C.text1 });
  rule(s, "divider", 0.6, 3.6, 8.8);
  T(s, [
    { text: "The original call was right 95.8% of the time on the real labels; GLiNER2.5-Decide 86.3%. It tripped on premium-rate and prize-quiz texts. The gate refused the swap, so nothing shipped. ", options: {} },
    { text: "Synthetic data alone would have made it look nearly safe.", options: { bold: true } },
  ], { objectName: "real data note", x: 0.6, y: 3.8, w: 8.6, h: 0.9, fontSize: 14, color: C.text1, valign: "top", lineSpacingMultiple: 1.15 });
}

// ---------- 9. SIE ----------
{
  const s = slide("PAGE", "Built on SIE");
  s.addText("One SIE key runs all of it", { placeholder: "title" });
  const left = [["DeepSeek V4.1 Flash", "writes conversions, runs the agent"], ["GLM-5.3-Flash", "writes samples for a known answer"], ["DeepSeek V4.1 Flash", "the demo apps' original model"]];
  const right = [["GLiNER2.5-Decide", "labels and yes/no"], ["gliner2-large", "field extraction"], ["Qwen3-Reranker-4B", "ranking"], ["DeBERTa-v3 zero-shot", "fallback for labels"]];
  const col = (items, x, head, color) => {
    T(s, head, { objectName: `${head} heading`, x, y: 1.35, w: 4.2, h: 0.35, fontSize: 14, bold: true, fontFace: HEAD, color });
    items.forEach(([m, r], i) => {
      const y = 1.8 + i * 0.62;
      rule(s, `${head} line ${i + 1}`, x, y, 4.1);
      T(s, m, { objectName: `${head} model ${i + 1}`, x, y: y + 0.1, w: 4.1, h: 0.25, fontSize: 13.5, bold: true, color: C.text1 });
      T(s, r, { objectName: `${head} role ${i + 1}`, x, y: y + 0.34, w: 4.1, h: 0.24, fontSize: 11.5, color: C.text2 });
    });
  };
  col(left, 0.6, "The agent thinks with", C.text1);
  col(right, 5.3, "Calls move to", C.accent1);
  T(s, "No other provider and no other key. Credits come from each SIE reply, so every cost here is measured. The full evaluation cost about $2.70.",
    { objectName: "sie note", x: 0.6, y: 4.45, w: 8.8, h: 0.45, fontSize: 11.5, color: C.text1, italic: true });
}

// ---------- 10. Close ----------
{
  const s = slide("CUT", "Close");
  T(s, "Point it at your code", { objectName: "close title", x: 0.6, y: 0.8, w: 8.8, h: 0.9, fontSize: 48, bold: true, fontFace: HEAD, color: C.background1, valign: "bottom" });
  s.addShape(pres.shapes.RECTANGLE, { objectName: "command panel", x: 0.6, y: 1.95, w: 6.2, h: 0.95, fill: { color: C.text1 }, line: { type: "none" } });
  T(s, [{ text: "tailorcut scan ./your_app", options: { breakLine: true } }, { text: "tailorcut run ./your_app --samples 160" }],
    { objectName: "commands", x: 0.8, y: 2.05, w: 5.9, h: 0.75, fontSize: 14, fontFace: CODE, color: C.background1, valign: "middle", lineSpacingMultiple: 1.3 });
  T(s, "Next: calls made through raw HTTP and in-house wrappers, gating on logged production traffic, embedding swaps with re-indexing.",
    { objectName: "next", x: 0.6, y: 3.25, w: 7.0, h: 0.7, fontSize: 15, color: C.background1, valign: "top" });
  T(s, "github.com/himxsh/tailorcut", { objectName: "repo", x: 0.6, y: 4.75, w: 8.8, h: 0.4, fontSize: 20, bold: true, fontFace: HEAD, color: C.text1 });
}

(async () => {
  await pres.writeFile({ fileName: OUT });
  await applyTheme(OUT, THEME);
  console.log("wrote", OUT);
})();
