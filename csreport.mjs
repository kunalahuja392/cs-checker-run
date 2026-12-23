// Chartered Studies checked-sheet builder.
// Usage: node csreport.mjs spec.json
// Answer pages: original student pages + red/green marking (our style).
// Report pages: exact replica of the Chartered Studies A4 "valuation" report.
import fs from 'fs';
import { PDFDocument, StandardFonts, rgb, degrees, LineCapStyle } from 'pdf-lib';

const C = {
  teal: rgb(0.058823529411764705, 0.4627450980392157, 0.43137254901960786),
  amber: rgb(0.9607843137254902, 0.6196078431372549, 0.043137254901960784),
  lteal: rgb(0.22823529411764704, 0.5594509803921569, 0.5337254901960784),
  ink: rgb(0.11, 0.13, 0.17),
  white: rgb(1, 1, 1),
  green: rgb(0.08, 0.48, 0.22),
  red: rgb(0.68, 0.12, 0.16),
  orange: rgb(0.72, 0.45, 0.05),
  grey: rgb(0.4, 0.44, 0.5),
  fgrey: rgb(0.42, 0.45, 0.5),
  cell: rgb(0.96, 0.97, 0.98),
  border: rgb(0.8, 0.82, 0.86),
  okFill: rgb(0.95, 0.99, 0.96), okStroke: rgb(0.6, 0.82, 0.65),
  naRow: rgb(0.99, 0.96, 0.96),
  naFill: rgb(0.99, 0.95, 0.95), naStroke: rgb(0.88, 0.65, 0.65),
  protFill: rgb(0.96, 0.98, 1), protStroke: rgb(0.72, 0.8, 0.92),
  // answer-page marking
  mred: rgb(0.7411764705882353, 0.07058823529411765, 0.10196078431372549),
  mgreen: rgb(0.08235294117647059, 0.5019607843137255, 0.23921568627450981),
  hl: rgb(1, 0.8784313725490196, 0.14901960784313725),
  tagFill: rgb(0.7411764705882353, 0.07058823529411765, 0.10196078431372549),
  incFill: rgb(0.7411764705882353, 0.07058823529411765, 0.10196078431372549), incStroke: rgb(0.7411764705882353, 0.07058823529411765, 0.10196078431372549),
  wrgFill: rgb(0.7411764705882353, 0.07058823529411765, 0.10196078431372549), wrgStroke: rgb(0.7411764705882353, 0.07058823529411765, 0.10196078431372549),
};
const W = 595.28, H = 841.89, L = 32, CW = 531.28, R = 563.28;

const spec = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const out = await PDFDocument.create();
const F = await out.embedFont(StandardFonts.Helvetica);
const FB = await out.embedFont(StandardFonts.HelveticaBold);
const FO = await out.embedFont(StandardFonts.HelveticaOblique);

// pdf-lib standard fonts are WinAnsi: replace characters it cannot encode
const clean = s => String(s ?? '').replace(/[‘’]/g, "'").replace(/[“”]/g, '"').replace(/–/g, '-').replace(/₹/g, 'Rs ').replace(/…/g, '...').replace(/½/g, '.5').replace(/[^\x20-\x7E\xA0-\xFF\u2014]/g, '');
const tw = (f, s, t) => f.widthOfTextAtSize(clean(t), s);
const fmt = n => { const v = Math.round(n * 100) / 100; return Number.isInteger(v) ? String(v) : String(v); };
const fmt1 = n => (Math.round(n * 10) / 10).toFixed(1);
let seed = 7; const rnd = () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };
const jit = (a) => (rnd() * 2 - 1) * a;

function wrap(f, s, text, maxW) {
  const words = clean(text).split(/\s+/).filter(Boolean); const lines = []; let cur = '';
  for (const w of words) {
    const t = cur ? cur + ' ' + w : w;
    if (tw(f, s, t) <= maxW || !cur) cur = t; else { lines.push(cur); cur = w; }
  }
  if (cur) lines.push(cur);
  return lines;
}
function text(p, t, x, y, f, s, color, opts = {}) { p.drawText(clean(t), { x, y, font: f, size: s, color, lineHeight: 24, ...opts }); }
function rect(p, x, y, w, h, fill, stroke, bw) {
  const o = { x, y, width: w, height: h };
  if (fill) o.color = fill; if (stroke) { o.borderColor = stroke; o.borderWidth = bw; } else o.borderWidth = 0;
  p.drawRectangle(o);
}
function watermark(p) {
  const { width: pw, height: ph } = p.getSize();
  const a = Math.atan2(ph, pw), c = Math.cos(a), s = Math.sin(a), w = FB.widthOfTextAtSize('Chartered Studies', 60);
  const x = pw / 2 - (w / 2) * c + 20.1 * s, y = ph / 2 - (w / 2) * s - 20.1 * c;
  p.drawText('Chartered Studies', { x, y, size: 60, font: FB, color: C.teal, opacity: 0.08, rotate: degrees(a * 180 / Math.PI) });
}

// ---------------- answer pages ----------------
const src = await PDFDocument.load(fs.readFileSync(spec.src), { ignoreEncryption: true });
const nSrc = src.getPageCount();
const M = await out.embedFont(StandardFonts.HelveticaBold); // marking font (our style)

function hand(p, pts, color, lw) { // jittered hand stroke through points
  for (let i = 0; i < pts.length - 1; i++) p.drawLine({ start: { x: pts[i][0], y: pts[i][1] }, end: { x: pts[i + 1][0], y: pts[i + 1][1] }, thickness: lw * (1 + jit(0.04)), color, opacity: 0.9 + jit(0.04), lineCap: LineCapStyle.Round });
}
function markPage(p, anns, pw, ph, Mw, pageNo, pageNote) {
  const s = Math.sqrt(pw * ph) / 1247.07;
  // every page gets a "checked" header in the side margin so no area looks unchecked
  const nums = anns.filter(a => (a.k === 'tick' || a.k === 'cross') && a.t && /\//.test(a.t)).map(a => parseFloat(String(a.t).split('/')[0]) || 0)
    .concat(anns.filter(a => a.k === 'circle' && (a.sz ?? 1) < 1).map(a => parseFloat(a.t) || 0));
  const pageMarks = Math.round(nums.reduce((x, y) => x + y, 0) * 100) / 100;
  let marginBottom = ph - 14 * s; // next free y in the side margin
  anns = [...anns].sort((a, b) => (a.k === 'comment') - (b.k === 'comment') || (a.y ?? 0) - (b.y ?? 0));
  const X = f => f * pw, Y = f => ph - f * ph; // fractions from top-left
  for (const a of anns) {
    const x = X(a.x ?? 0), y = Y(a.y ?? 0);
    if (a.k === 'total') {
      const t = `Total ${a.t}`; const sz = 44 * s, w = M.widthOfTextAtSize(t, sz) + 58 * s, h = 90 * s;
      const x1 = a.x ? X(a.x) + w / 2 : pw - 53 * s, x0 = x1 - w, y1 = ph - (a.y ? a.y * ph : 54 * s), y0 = y1 - h;
      hand(p, [[x0, y1 + jit(1)], [x1, y1 + jit(1)], [x1 + jit(1), y0], [x0, y0 + jit(1)], [x0 + jit(1), y1 + 1]], C.mred, 5.2 * s);
      text(p, t, x0 + 29 * s, y0 + 28 * s, M, sz, C.mred, { rotate: degrees(jit(1.2)) });
    } else if (a.k === 'circle') { // circled question marks, e.g. "2.5"
      const z = a.sz ?? 1, t = String(a.t), sz = 36 * s * z, tw0 = M.widthOfTextAtSize(t, sz);
      const rx = Math.max(26 * s * z, tw0 / 2 + 13 * s * z), ry = 31 * s * z, n = 30, st = rnd() * 6.28, pts = [];
      for (let i = 0; i <= n; i++) { const th = st + (i / n) * 6.1; pts.push([x + rx * Math.cos(th) + jit(0.8 * s), y + ry * Math.sin(th) + jit(0.8 * s)]); }
      hand(p, pts, C.mred, 4.6 * s * Math.max(0.45, z));
      text(p, t, x - tw0 / 2, y - sz * 0.33, M, sz, C.mred);
    } else if (a.k === 'tick') { // tick + optional "1/1" label; big:true for MCQ ticks
      const k = (a.big ? 1.45 : 1) * (a.sz ?? 1), lw = (a.big ? 7.2 : 4.6) * s * Math.max(0.55, a.sz ?? 1);
      hand(p, [[x, y], [x + 13 * k * s, y - 12.4 * k * s], [x + 47 * k * s, y + 27.8 * k * s]], C.mgreen, lw);
      if (a.t) text(p, a.t, x + (47 * k + 5) * s, y - 5 * s, M, 21 * s, C.mred, { rotate: degrees(jit(1.5)) });
    } else if (a.k === 'cross') {
      const z = a.sz ?? 1, d = 19 * s * z, lw = 4.5 * s * Math.max(0.6, z); hand(p, [[x - d, y + d], [x, y], [x + d, y - d]], C.mred, lw); hand(p, [[x + d, y + d], [x, y], [x - d, y - d]], C.mred, lw);
      if (a.t) text(p, a.t, x + d + 8 * s, y - 7 * s, M, 21 * s, C.mred);
    } else if (a.k === 'hl') { // highlight from x to x2 on line y
      p.drawLine({ start: { x, y }, end: { x: X(a.x2), y }, thickness: (a.h ?? 40) * s, color: C.hl, opacity: 0.45 });
    } else if (a.k === 'tag') { // dark "-0.5" deduction tag
      const sz = 15 * s, w = M.widthOfTextAtSize(String(a.t), sz) + 10.7 * s;
      rect(p, x, y, w, 21.5 * s, C.tagFill, C.white, 1.25 * s); text(p, a.t, x + 5.35 * s, y + 5.6 * s, M, sz, C.white);
    } else if (a.k === 'marker') { // numbered square pointing to a comment
      const b = 25 * s, wr = a.sev === 'wrong';
      rect(p, x, y, b, b, wr ? C.wrgFill : C.incFill, C.white, 1.97 * s);
      const sz = 12.5 * s, t = String(a.n); text(p, t, x + (b - M.widthOfTextAtSize(t, sz)) / 2, y + 8 * s, M, sz, C.white);
    } else if (a.k === 'comment') { // numbered comment box in the side margin, level with y
      const sz = 16.5 * s, lh = 20.5 * s, x0 = pw + 10.8 * s, w = Mw - 21.6 * s, wr = a.sev === 'wrong';
      const lines = wrap(M, sz, a.t, w - 37.85 * s - 6 * s);
      const h = 18.7 * s + lh * lines.length; let top = Math.min(y + 14 * s, marginBottom - 6 * s); if (top - h < 4) top = h + 4; marginBottom = top - h;
      const x = x0, y0 = top - h; const sc = wr ? C.wrgStroke : C.incStroke;
      p.drawLine({ start: { x: pw + 2.7 * s, y: top - 27.3 * s }, end: { x: x0, y: top - 27.3 * s }, thickness: 1.26 * s, color: sc, opacity: 0.8 });
      rect(p, x, y0, w, h, C.white, wr ? C.wrgStroke : C.incStroke, 1 * s);
      const b = 23.4 * s; rect(p, x + 7.2 * s, top - 7.2 * s - b, b, b, wr ? C.wrgFill : C.incFill, C.white, 1.07 * s);
      const t = String(a.n); text(p, t, x + 7.2 * s + (b - M.widthOfTextAtSize(t, 12 * s)) / 2, top - 7.2 * s - b + 7.5 * s, M, 12 * s, C.white);
      lines.forEach((l, i) => text(p, l, x + 37.85 * s, top - 22.7 * s - i * lh, M, sz, C.mred, { opacity: 0.96 }));
    } else if (a.k === 'blank') { // auditor (12 Dec 18:08): no blank-space strikes - ignored
    } else if (a.k === 'blank_old') {
      const x2 = X(a.x2 ?? 0.95), y2 = Y(a.y2);
      hand(p, [[x, y], [x2, y], [x, y2], [x2, y2]], C.mred, 3.2 * s);
      const t = a.t ?? 'Blank space - nothing written'; const bsz = 18 * s, bw = M.widthOfTextAtSize(t, bsz);
      const cx = (x + x2) / 2, cy = (y + y2) / 2; rect(p, cx - bw / 2 - 6 * s, cy - 8 * s, bw + 12 * s, bsz + 10 * s, C.white, C.mred, 1 * s);
      text(p, t, cx - bw / 2, cy - 2 * s, M, bsz, C.mred);
    } else if (a.k === 'note') { // free red note
      const sz = (a.sz ?? 20) * s; wrap(M, sz, a.t, (a.w ?? 0.5) * pw).forEach((l, i) => text(p, l, x, y - i * sz * 1.2, M, sz, C.mred));
    } else throw new Error('unknown annotation ' + a.k);
  }
}
const emb = await out.embedPages(src.getPages());
for (let i = 0; i < nSrc; i++) {
  const sp = src.getPage(i); if (sp.getRotation().angle % 360) throw new Error('rotated source page – rasterise it first');
  const { width: pw, height: ph } = sp.getSize(); const Mw = Math.round(0.3 * pw);
  const p = out.addPage([pw + Mw, ph]);
  p.drawPage(emb[i], { x: 0, y: 0, width: pw, height: ph });
  rect(p, pw, 0, Mw, ph, C.white);
  p.drawLine({ start: { x: pw, y: ph }, end: { x: pw, y: 0 }, thickness: 0.9 * Math.sqrt(pw * ph) / 1247.07, color: rgb(0.8, 0.8, 0.8) });
  markPage(p, (spec.pages && spec.pages[i]) || [], pw, ph, Mw, i + 1, spec.pageNotes && spec.pageNotes[i]);
  watermark(p);
}

// ---------------- report pages ----------------
const SUBJ = clean(spec.subject).toUpperCase();
const Q = spec.questions;
const maxT = Q.reduce((a, q) => a + q.max, 0), got = Q.reduce((a, q) => a + (q.attempted === false ? 0 : q.scored), 0);
if (Math.abs(got - spec.total) > 1e-6) throw new Error(`question marks ${got} != total ${spec.total}`);
if (Math.abs(maxT - spec.max) > 1e-6) throw new Error(`question max ${maxT} != max ${spec.max}`);
const pct = Math.round(got / maxT * 100), pass = Math.ceil(maxT * 0.4 * 2) / 2;
const grade = spec.grade ?? (pct >= 70 ? 'A - DISTINCTION' : pct >= 50 ? 'B - PASS' : pct >= 40 ? 'C - PASS' : 'D - FAIL');
const gradeCol = /FAIL/.test(grade) ? C.red : C.green;
const bench = spec.benchmark ?? Math.min(maxT, Math.ceil(got) + 3);
const attempted = Q.filter(q => q.attempted !== false).length;
const reportPages = [];
function newReportPage(subtitle) {
  const p = out.addPage([W, H]); reportPages.push(p);
  rect(p, 0, 793.89, W, 48, C.teal); rect(p, 0, 791.89, W, 2, C.amber);
  text(p, 'CHARTERED STUDIES', 32, 820.89, FB, 11, C.white);
  text(p, `${SUBJ} — ${subtitle}`, 32, 806.89, FB, 7.5, C.amber);
  const pg = `Page ${reportPages.length}`; text(p, pg, R - tw(FB, 7, pg), 807.89, FB, 7, C.white);
  return p;
}
function sectionBar(p, y, title, sub) {
  rect(p, L, y, CW, 16, C.teal);
  text(p, title, 40, y + 4.5, FB, 7.5, C.white);
  text(p, sub, 40 + tw(FB, 7.5, title) + 8, y + 4.5, FO, 6.5, C.amber);
}
// page 1
let p = newReportPage('EXECUTIVE VALUATION SUMMARY & SCORE LEDGER');
const info = [['Candidate Name: ', spec.student], ['Roll / Reg No.: ', spec.roll ?? '-'], ['Batch: ', spec.batch ?? '-'], ['Valuation Date: ', spec.date],
  ['Exam / Test: ', spec.exam], ['Answer Sheet ID: ', spec.sheetId ?? '-'], ['Subject Domain: ', spec.subject], ['Valuation Panel: ', 'Chartered Studies']];
info.forEach(([k, v], i) => {
  const x = L + (i % 4) * 132.82, y = i < 4 ? 763.89 : 747.89;
  rect(p, x, y, 132.82, 16, C.cell, C.border, 0.5);
  text(p, k, x + 4, y + 5, FB, 6, C.lteal); text(p, v, x + 4 + tw(FB, 6, k), y + 5, F, 6, C.ink);
});
const kpi = [[`${fmt(got)} / ${fmt(maxT)}`, 'MARKS AWARDED', C.teal], [`${pct}%`, 'PERCENTAGE', C.lteal], [grade, 'RESULT CLASSIFICATION', gradeCol],
  [`${attempted} of ${Q.length}`, 'ATTEMPTED QUESTIONS', C.teal], [`${fmt(bench)} / ${fmt(maxT)}`, 'BENCHMARK TARGET', C.amber]];
kpi.forEach(([v, l, col], i) => {
  const x = L + i * 106.256, w = 106.256;
  rect(p, x, 705.89, w, 32, C.white, C.border, 0.5); rect(p, x, 735.39, w, 2.5, col);
  text(p, v, x + (w - tw(FB, 11, v)) / 2, 720.89, FB, 11, col);
  text(p, l, x + (w - tw(F, 5.2, l)) / 2, 710.89, F, 5.2, C.grey);
});
sectionBar(p, 679.89, '1. QUESTION-WISE SCORE LEDGER', 'Official ICAI Step-Marking Accounting');
rect(p, L, 663.89, CW, 14, C.lteal);
[['Question', 36], ['Syllabus Topic / Concept Tested', 80], ['Max', 290], ['Scored', 332], ['Deducted', 376], ['Valuation Status', 428], ['Answer Pg', 513]].forEach(([t, x]) => text(p, t, x, 667.89, FB, 6, C.white));
let y = 663.89;
for (const q of Q) {
  y -= 14; const na = q.attempted === false, full = !na && q.scored >= q.max;
  rect(p, L, y, CW, 14, na ? C.naRow : C.white, C.border, 0.35);
  text(p, q.id, 36, y + 4, FB, 6, C.teal);
  let topic = clean(q.topic); while (tw(F, 5.5, topic) > 205) topic = topic.slice(0, -1);
  text(p, topic, 80, y + 4, F, 5.5, C.ink);
  text(p, fmt(q.max), 298, y + 4, F, 6, C.ink);
  const sc = na ? 0 : q.scored; text(p, fmt(sc), 340, y + 4, FB, 6, sc > 0 ? C.green : C.red);
  text(p, full ? '0.0 (Full)' : '-' + fmt1(q.max - sc), 380, y + 4, FB, 5.5, full ? C.green : C.red);
  text(p, na ? 'Not Attempted' : full ? 'Full Marks Awarded' : 'Partial Step Credit', 428, y + 4, F, 5.5, na ? C.red : full ? C.green : C.orange);
  text(p, na ? '--' : (q.pages ?? '--'), 515, y + 4, F, 5.5, C.grey);
}
y -= 15; rect(p, L, y, CW, 15, C.teal);
text(p, 'TOTAL', 38, y + 4.5, FB, 6.5, C.white); text(p, fmt(maxT), 298, y + 4.5, FB, 6.5, C.white); text(p, fmt(got), 340, y + 4.5, FB, 6.5, C.amber);
const diff = Math.round((got - pass) * 10) / 10;
text(p, diff >= 0 ? `Pass mark ${fmt(pass)} achieved, ${fmt(diff)} marks above it.` : `Pass mark ${fmt(pass)} not achieved, ${fmt(-diff)} marks short.`, 380, y + 8, F, 5.2, C.white);
y -= 14 + 58; rect(p, L, y, CW, 58, C.protFill, C.protStroke, 0.6);
let ty = y + 46; text(p, 'ICAI STEP-MARKING & VALUATION PROTOCOL:', 40, ty, FB, 6.5, C.lteal);
['1. Independent Step Marks: Marks are awarded independently for bare act citations, statutory provisions, factual application, and specific conclusions.',
 '2. Consequential Error Rule: An error penalised once in a legal premise is NOT penalised again in subsequent logical steps or dependent conclusions.',
 '3. Detailed Diagnostic Review: Starting on Page 2, each attempted and unattempted question contains a comprehensive step-wise breakdown showing exactly why marks were deducted, what was correct, what was wrong, and the prescribed ICAI model answer.'
].forEach(t => { wrap(F, 5.4, t, 512).forEach((l, i) => { ty -= i ? 8 : 10; text(p, l, 40, ty, F, 5.4, C.ink); }); });

// pages 2+: question-wise evaluation
const EVAL = 'QUESTION-WISE STEP EVALUATION & DIAGNOSIS', BOTTOM = 40;
p = newReportPage(EVAL);
sectionBar(p, 763.89, '2. DETAILED STEP-WISE QUESTION EVALUATION', 'Deductions, Strengths, Deficiencies & Prescribed ICAI Standards');
let cur = 763.89 - 2; // top of next question header
for (const q of Q) {
  const na = q.attempted === false, full = !na && q.scored >= q.max;
  let blocks = [], boxH;
  if (na) {
    let model = wrap(F, 5.4, '- ' + (q.model ?? ''), 512.6);
    if (model.length > 3) { model = model.slice(0, 3); let l = model[2]; while (tw(F, 5.4, l + ' ...') > 512.6) l = l.slice(0, -1); model[2] = l.replace(/\s+\S*$/, '') + ' ...'; }
    boxH = 45.5 + 6.5 * model.length; blocks = model;
  } else {
    const secs = [];
    const items = (arr, f) => arr.flatMap(t => wrap(f, 5.2, '- ' + t, 512.6).map((l, i) => ({ l, i })));
    secs.push(['[+] What Was Correct In Student\'s Answer (Points Credited):', C.green, items(q.correct?.length ? q.correct : ['None: Submitted response did not satisfy the statutory rubric points for this question.'], F), F, C.ink]);
    if (!full) {
      secs.push(['[-] What Was Incomplete / Where Marks Were Lost:', C.red, items(q.lost ?? [], F), F, C.ink]);
      secs.push(['[->] Prescribed ICAI Standard Requirement:', C.lteal, items(q.prescribed ?? [], FO), FO, C.teal]);
    }
    const nl = secs.reduce((a, s) => a + s[2].length, 0);
    boxH = 16 + 12 * secs.length + 6.8 * nl + (full ? 18 : 0); blocks = secs;
  }
  if (cur - 18 - boxH < BOTTOM) { p = newReportPage(EVAL); cur = 761.89 + 18; cur = 779.89; }
  const hy = cur - 18; const hcol = na ? C.red : full ? C.green : C.teal;
  rect(p, L, hy, CW, 18, hcol);
  text(p, `Question ${q.id}: ${q.topic}`, 40, hy + 5.5, FB, 7.2, C.white);
  const rt = na ? 'UNATTEMPTED (0.0 MARKS)' : `SCORED: ${fmt(q.scored)} / ${fmt(q.max)}  (Lost: -${fmt1(q.max - q.scored)})`;
  text(p, rt, R - 8 - tw(FB, 6.8, rt), hy + 5.5, FB, 6.8, C.amber);
  const top = hy; rect(p, L, top - boxH, CW, boxH, C.white, C.border, 0.5);
  if (na) {
    const bh = 19.5 + 6.5 * blocks.length, bt = top - 8; rect(p, 38, bt - bh, 519.28, bh, C.naFill, C.naStroke, 0.5);
    let yy = bt - 9; text(p, '[!] QUESTION NOT ATTEMPTED (0 MARKS AWARDED)', 44, yy, FB, 6.2, C.red);
    yy -= 7; text(p, 'Prescribed ICAI Standard / Model Content Expected:', 44, yy, FB, 5.4, C.ink);
    blocks.forEach((l, i) => { yy -= i ? 6.5 : 7; text(p, l, 44, yy, F, 5.4, C.ink); });
  } else {
    let yy = top - 8;
    if (full) { rect(p, 38, yy - 13, 519.28, 13, C.okFill, C.okStroke, 0.5); text(p, '[+] FULL STEP MARKS AWARDED: All statutory points, citations, and required analysis completely satisfied.', 44, yy - 9, FB, 5.6, C.green); yy -= 18; }
    blocks.forEach(([h, hc, lines, f, ic], si) => {
      if (si) yy -= 8.6; text(p, h, 46, yy, FB, 5.8, hc);
      lines.forEach((ln, i) => { yy -= i ? 6.6 : 7.5; text(p, ln.l, 50, yy, f, 5.2, ic); });
    });
  }
  cur = top - boxH - 8;
}
// closing section: roadmap, strengths, directive
const rm = spec.roadmap ?? [], str = spec.strengths ?? [];
const sorted = Q.filter(q => q.attempted !== false).map(q => ({ q, r: q.scored / q.max })).sort((a, b) => b.r - a.r);
const best = sorted[0]?.q, worst = [...Q].map(q => ({ q, lost: q.max - (q.attempted === false ? 0 : q.scored) })).sort((a, b) => b.lost - a.lost).slice(0, 2);
const fname = clean(spec.student).split(/\s+/)[0].toUpperCase();
const lostTwo = worst.reduce((a, w) => a + w.lost, 0);
const noteSecs = spec.note ? [['WHERE YOU STAND', spec.note.stand], ['WHAT IS WORKING', spec.note.working], ['WHAT TO DO NEXT', spec.note.next]] : [
  ['WHERE YOU STAND', `${fname}, you scored ${fmt(got)} out of ${fmt(maxT)} (${pct}%). ` + (pct < 40 ? `You are ${fmt(Math.round((pass - got) * 10) / 10)} marks short of the 40% line. The gap is in reach: the points below will close it.` : pct < 50 ? 'You are past the 40% line, but only just, and a slightly harder paper could push you back under it. Your aim now is a safe margin.' : pct < 70 ? 'You are clearly past the 40% line. The next step is to turn partial answers into full ones.' : 'This is a strong paper. Keep the same depth in every answer.')],
  ['WHAT IS WORKING', best ? `Your best answer was ${best.id} (${best.topic}), where you got ${fmt(best.scored)} of ${fmt(best.max)}. Write the rest of the paper the way you wrote this one.` + (attempted === Q.length ? ` You attempted all ${Q.length} questions, which protects your score.` : '') : 'Attempt every question: an attempted answer always has a chance of step marks.'],
  ['WHAT TO DO NEXT', `Most marks were lost in ${worst.map(w => `${w.q.id} (${w.q.topic}) (${fmt(w.lost)})`).join(' and ')}, ${fmt(lostTwo)} marks together. Redo these questions before your next test. Aim for ${fmt(bench)} in your next test.`]];
const noteH = 16 + 12 + 8 * 3 + 7.4 * 3 + 14.4 * 2 + 12.4 + 12;
const need = 16 + 2 + 13 + 22 * rm.length + 20 + 10 + 7 * str.length + 19 + 44 + 12 + noteH + 12 + 16;
let sy = cur - 16;
if (sy - (need - 16) < BOTTOM) { p = newReportPage(EVAL); sy = 763.89; }
sectionBar(p, sy, '3. STRATEGIC RECOVERY ROADMAP & BENCHMARKS', 'Priority Remedial Actions for Upcoming Examination');
let ry = sy - 2 - 13; rect(p, L, ry, CW, 13, C.red);
[['Identified Step Deficiency', 36], ['Severity', 206], ['Correct ICAI Methodology', 256], ['Immediate Practice Action', 436]].forEach(([t, x]) => text(p, t, x, ry + 3.5, FB, 5.8, C.white));
const two = (f, t, w) => wrap(f, 5.2, t, w).slice(0, 2);
for (const r of rm) {
  const top = ry; ry -= 22; rect(p, L, ry, CW, 22, C.white, C.border, 0.4);
  two(F, r.deficiency, 165).forEach((l, i) => text(p, l, 36, top - 8 - 7 * i, F, 5.2, C.ink));
  const sev = (r.severity ?? 'MAJOR').toUpperCase(); text(p, sev, 212, top - 12, FB, 5.8, sev === 'CRITICAL' ? C.red : C.orange);
  two(F, r.method, 174).forEach((l, i) => text(p, l, 256, top - 8 - 7 * i, F, 5.2, C.ink));
  two(FB, r.action, 124).forEach((l, i) => text(p, l, 436, top - 8 - 7 * i, FB, 5.2, C.green));
}
let yy = ry - 20; text(p, 'DEMONSTRATED TECHNICAL STRENGTHS & COMPETENCIES:', 32, yy, FB, 6.8, C.green);
str.forEach((t, i) => { yy -= i ? 7 : 10; let l = '* ' + clean(t); while (tw(F, 5.5, l) > 520) l = l.slice(0, -1); text(p, l, 40, yy, F, 5.5, C.ink); });
const bt = yy - 19; rect(p, L, bt - 44, 411.28, 44, C.teal);
text(p, 'SENIOR EXAMINER\'S DIRECTIVE & FOCUS ADVICE:', 40, bt - 12, FB, 6.5, C.amber);
wrap(F, 5.5, spec.directive ?? '', 395).slice(0, 3).forEach((l, i) => text(p, l, 40, bt - 22 - 7.5 * i, F, 5.5, C.white));
rect(p, 453.28, bt - 44, 110, 44, C.amber);
text(p, 'BENCHMARK TARGET', 453.28 + (110 - tw(FB, 6.5, 'BENCHMARK TARGET')) / 2, bt - 13, FB, 6.5, C.white);
const bv = `${fmt(bench)} / ${fmt(maxT)}`; text(p, bv, 453.28 + (110 - tw(FB, 13, bv)) / 2, bt - 32, FB, 13, C.white);
// A NOTE FOR <NAME>
const first = clean(spec.student).split(/\s+/)[0].toUpperCase();
const band = pct < 40 ? 'Below 40%: not yet past the line' : pct < 50 ? '40-49%: just past the line' : pct < 60 ? '50-59%: a clear pass' : pct < 70 ? '60-69%: a strong paper' : '70% and above: distinction level';
const nt = noteSecs.map(([h, t]) => [h, wrap(F, 5.6, t, 512)]);
const nlines = nt.reduce((a, [, l]) => a + l.length, 0);
const nTop = bt - 44 - 12, nH = 16 + 12 + 8 * nt.length + 7.4 * (nlines - nt.length) + 14.4 * (nt.length - 1) + 12.4;
rect(p, L, nTop - nH, CW, nH, C.protFill, C.protStroke, 0.6); rect(p, L, nTop - 16, CW, 16, C.teal);
text(p, `A NOTE FOR ${first}`, 40, nTop - 11.5, FB, 7.5, C.white);
text(p, band, R - 8 - tw(FB, 6.5, band), nTop - 11, FB, 6.5, C.amber);
let ny = nTop - 16 - 12;
nt.forEach(([h, lines], i) => { if (i) ny -= 14.4; text(p, h, 42, ny, FB, 5.8, C.lteal); lines.forEach((l, j) => { ny -= j ? 7.4 : 8; text(p, l, 42, ny, F, 5.6, C.ink); }); });
const ay = nTop - nH - 12 - 16; rect(p, L, ay, CW, 16, C.white, C.border, 0.5);
text(p, 'Valuation Authority: Chartered Studies', 38, ay + 5, FB, 6, C.teal);
text(p, `Official Signature: ____________________________   Date: ${spec.date}`, 333.28, ay + 5, F, 5.6, C.grey);
// footers + watermark on report pages
reportPages.forEach((rp, i) => {
  rp.drawLine({ start: { x: L, y: 26 }, end: { x: R, y: 26 }, thickness: 0.5, color: C.teal });
  text(rp, 'Chartered Studies', L, 15, FB, 6.5, C.fgrey);
  const t = `Page ${i + 1} of ${reportPages.length}`; text(rp, t, R - tw(FB, 6.5, t), 15, FB, 6.5, C.fgrey);
  watermark(rp);
});
fs.writeFileSync(spec.out, await out.save());
console.log('wrote', spec.out, 'answer pages', nSrc, 'report pages', reportPages.length, 'total', got, '/', maxT);
