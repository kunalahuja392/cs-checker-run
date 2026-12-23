"""Per-question marking (Chartered Studies).

1. segment(): Haiku 5.5 assigns every transcript line to a question (cheap).
2. q_params(): one Claude request per question. It sees that question's page images, the exact transcript
   lines with positions, the paper's rubric (cached), and a worked example of the senior examiner's own hand
   checking for this subject (cached). Objective questions (MCQ / True-False) go to Haiku, the rest to Sonnet.
3. parse_q() checks each reply; merge() builds the same result as mark.parse(), so the checked PDF is unchanged.
"""
import base64, json, os, re, logging
from pathlib import Path
import requests
import mark

log = logging.getLogger("qmark")
HERE = Path(__file__).resolve().parent
SEG_MODEL = os.environ.get("SEG_MODEL", "claude-haiku-5-5")
OBJ_MODEL = os.environ.get("OBJ_MODEL", "claude-haiku-5-5")      # MCQ / True-False
DESC_MODEL = os.environ.get("MARK_MODEL", "claude-sonnet-5-5")   # descriptive / computational
DESC_EFFORT = os.environ.get("MARK_EFFORT", "low")
SEND_IMAGES = os.environ.get("SEND_IMAGES", "1") == "1"

Q_SCHEMA = """Mark ONLY the question named below. Reply with ONLY this compact JSON:
{"first": "P5L2", "ok": "what was right, max 12 words",
 "m": "P5:2h,3t,4x,5t;P6:1t,2x",
 "c": [["P5L4", -1, "w", "WRONG_FIGURE", "max 15 words: what is wrong + the key's correct point/figure/section"]]}
- first = line ref of the question's first line (its circled total goes there).
- m = EVERY listed line of this question, in order: <line no><t|x|h>[label]. t = right point / correct row,
  x = wrong, missing or irrelevant point / wrong row, h = only headings, dates, column titles. Every paragraph,
  bullet, journal entry, ledger / table row and MCQ answer MUST get t or x. At most about a third may be h.
  MCQ / True-False lines get a label: 2/2 or 0/2(d) (use the real marks).
- c = EVERY mark lost on this question as a cut: [line ref, minus marks in 0.5 steps, "w" wrong or "i" incomplete,
  CODE, note]. If the question was not attempted at all, give one NOT_ATTEMPTED cut of its full marks on the line
  given as "anchor". Codes: """ + ", ".join(mark.CODES) + """.
- Look at the page images to read the handwriting; the transcript gives the line references and may contain
  reading mistakes. Judge what is really written."""


def _example(title, sheet_id):
    """A worked example of the examiner's own hand checking, same subject, different paper/sheet."""
    idx = json.load(open(HERE / "examples" / "index.json"))
    t = title.upper()
    group = ("tax" if re.search(r"\bTAX|GST|SUPPLY|INCOME", t) else "audit" if "AUDIT" in t else
             "law" if re.search(r"\bLAW|COMPANY|CONTRACT|SALE OF GOODS", t) else "accounts")
    cands = [e for e in idx if e["group"] == group and e["sheet"] != str(sheet_id)]
    other = [e for e in cands if e["paper"].upper() not in t] or cands
    if not other:
        return ""
    return (HERE / "examples" / other[0]["file"]).read_text()


def _post(params):
    r = requests.post(mark.API, json=params, headers=mark._headers(), timeout=600)
    if r.status_code != 200:
        raise RuntimeError(f"Claude API {r.status_code}: {r.text[:300]}")
    j = r.json()
    return mark._text(j), mark._cost(params["model"], j["usage"])


# ---------------- 1. which lines belong to which question ----------------
def segment(rubric, pages, title, cache_path):
    if os.path.exists(cache_path):
        return json.load(open(cache_path)), 0.0
    qs = [{"id": q["id"], "max": q["max"], "topic": q.get("topic", "")} for q in rubric["questions"]]
    from transcribe import as_text
    user = f"""PAPER: {title}
QUESTIONS (from the rubric): {json.dumps(qs)}
RUBRIC INSTRUCTIONS (compulsory / optional): {rubric['text'][:1500]}
TRANSCRIPT:
{as_text(pages)}

Assign every transcript line to the question it answers. Reply ONLY JSON:
{{"lines": "P1:1-6=Part I,7-12=Q1;P2:1-20=Q1", "ne": [3], "chosen": ["Part I", "Q1", "Q2"], "anchor": {{"Q4": "P6L1"}}}}
- lines: ranges per page; every line of every page must be covered (use "-" for lines that belong to no question).
- ne: pages that belong to a DIFFERENT test (not this paper).
- chosen: the questions that count: compulsory ones + the optional ones the student attempted, up to the number allowed
  (first ones attempted). Include compulsory questions even if not attempted.
- anchor: for every chosen question with no lines (not attempted), the nearest line ref."""
    p = {"model": SEG_MODEL, "max_tokens": 3000, "messages": [{"role": "user", "content": user}],
         "output_config": {"effort": "low"}}
    if SEG_MODEL.startswith("claude-haiku"):
        p["thinking"] = {"type": "disabled"}
    txt, cost = _post(p)
    d = json.loads(txt)
    seg = {"q": {}, "ne": [int(re.sub(r"\D", "", str(x)) or 0) for x in d.get("ne") or []],
           "chosen": d.get("chosen") or [q["id"] for q in qs], "anchor": d.get("anchor") or {}}
    for part in (d.get("lines") or "").split(";"):
        if ":" not in part: continue
        pg, rngs = part.split(":", 1); pgn = int(re.sub(r"\D", "", pg) or 0)
        for r in rngs.split(","):
            if "=" not in r: continue
            span, qid = r.split("=", 1); qid = qid.strip()
            a, _, b = span.partition("-")
            try:
                a, b = int(a), int(b or a)
            except ValueError:
                continue
            if qid != "-":
                seg["q"].setdefault(qid, []).extend(f"P{pgn}L{n}" for n in range(a, b + 1))
    json.dump(seg, open(cache_path, "w"), indent=1)
    return seg, cost


# ---------------- 2. one request per question ----------------
def _img_block(path):
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.b64encode(open(path, "rb").read()).decode()}}


def q_params(rubric, title, sheet_id, qinfo, refs, pages, imgdir, anchor=None, fix_note=None):
    qid, qmax = qinfo["id"], float(qinfo["max"])
    objective = bool(re.search(r"MCQ|MULTIPLE|TRUE|FALSE|T/F|PART I\b", f"{qid} {qinfo.get('topic', '')}".upper())) \
        or qinfo.get("type") in ("mcq", "tf")
    model = OBJ_MODEL if objective else DESC_MODEL
    system = [{"type": "text", "text": mark.RULES + "\n\n" + Q_SCHEMA},
              {"type": "text", "text": f"PAPER: {title}\nRUBRIC:\n{rubric['text']}\n\n{_example(title, sheet_id)}",
               "cache_control": {"type": "ephemeral"}}]
    lines = {f"P{p['page']}L{l['n']}": (p["page"], l) for p in pages for l in p["lines"]}
    pg_used = sorted({lines[r][0] for r in refs if r in lines})
    content = []
    if SEND_IMAGES and refs:
        for pg in pg_used:
            f = Path(imgdir) / f"p-{pg:02d}.jpg"
            if f.exists():
                content += [{"type": "text", "text": f"Page {pg}:"}, _img_block(f)]
    tl = "\n".join(f"{r} [y={lines[r][1]['y']:.2f}] {lines[r][1]['text']}" for r in refs if r in lines)
    user = f"QUESTION: {qid} ({qinfo.get('topic', '')}), max {qmax:g} marks.\n"
    user += f"LINES OF THIS QUESTION:\n{tl}" if refs else f"NOT ATTEMPTED - no lines. anchor = {anchor}"
    if fix_note:
        user += "\n\nYOUR PREVIOUS ANSWER WAS REJECTED: " + fix_note + " Return the full corrected JSON."
    content.append({"type": "text", "text": user})
    p = {"model": model, "max_tokens": 8000, "system": system, "messages": [{"role": "user", "content": content}],
         "output_config": {"effort": "low" if objective else DESC_EFFORT}}
    if model.startswith("claude-haiku"):
        p["thinking"] = {"type": "disabled"}
    return p


def parse_q(txt, qinfo, refs, anchor=None):
    try:
        d = json.loads(txt)
    except Exception as e:
        return None, [f"invalid JSON ({e})"]
    errs, qmax = [], float(qinfo["max"])
    allowed = set(refs) | ({anchor} if anchor else set())
    marks_ = []
    for part in (d.get("m") or "").split(";"):
        if ":" not in part: continue
        pg, items = part.split(":", 1); pgn = re.sub(r"\D", "", pg)
        for it in items.split(","):
            mm = re.match(r"\s*(\d+)([txh])(.*)", it)
            if mm:
                marks_.append({"ref": f"P{pgn}L{mm.group(1)}", "type": {"t": "tick", "x": "cross", "h": "none"}[mm.group(2)],
                               "label": mm.group(3).strip() or None})
    seen = {m["ref"]: m["type"] for m in marks_}
    missing = [r for r in refs if r not in seen]
    if missing: errs.append("lines not marked: " + ",".join(missing[:25]))
    if len(refs) >= 6 and sum(1 for r in refs if seen.get(r) == "none") > 0.4 * len(refs):
        errs.append("too many h - give rows and paragraphs t or x")
    cuts = d.get("c") or []
    for c in cuts:
        if c[0] not in allowed: errs.append(f"cut on {c[0]} is not a line of this question")
        if float(c[1]) >= 0 or float(c[1]) * 2 != int(float(c[1]) * 2): errs.append(f"cut {c[0]} must be negative, 0.5 steps")
    lost = -sum(float(c[1]) for c in cuts)
    if lost > qmax + 1e-6: errs.append(f"cuts {lost:g} exceed max {qmax:g}")
    if not refs and abs(lost - qmax) > 1e-6: errs.append("not attempted: one NOT_ATTEMPTED cut of the full marks")
    first = d.get("first") or (refs[0] if refs else anchor)
    if errs:
        return None, errs
    return {"id": qinfo["id"], "max": qmax, "scored": max(0.0, qmax - lost), "first": first, "ok": d.get("ok", ""),
            "marks": [m for m in marks_ if m["ref"] in allowed], "cuts": cuts}, []


# ---------------- 3. put the questions together ----------------
def merge(qres, rubric, marks_total, ne):
    """qres = list of parse_q results (in rubric order). Returns (res, errors)."""
    t = sum(q["scored"] for q in qres)
    errs = []
    if abs(sum(q["max"] for q in qres) - marks_total) > 1e-6:
        errs.append(f"chosen questions add to {sum(q['max'] for q in qres):g}, paper is {marks_total:g}")
    if t != int(t):
        errs.append(f"total {t:g} is not whole")
    if errs:
        return None, errs
    rq = {x["id"]: x for x in rubric.get("questions", [])}
    questions, marks_, cuts = [], [], []
    for q in qres:
        info = rq.get(q["id"], {})
        questions.append({"id": q["id"], "topic": info.get("topic", q["id"]), "max": q["max"], "scored": q["scored"],
                          "pages": "Pg " + "-".join(sorted({c["ref"].split("L")[0][1:] for c in q["marks"]}, key=int)[:1] +
                                                    sorted({c["ref"].split("L")[0][1:] for c in q["marks"]}, key=int)[-1:]) if q["marks"] else "-",
                          "correct": [f"[{q['scored']:g}/{q['max']:g}] {q['ok']}"] if q["scored"] > 0 else [],
                          "lost": [f"[{float(c[1]):g}] {mark.CODES.get(c[3], (c[3],))[0]}: {c[4]}" for c in q["cuts"]],
                          "prescribed": [info.get("prescribed", "")]})
        marks_ += q["marks"]
        cuts += [{"ref": c[0], "cut": f"{float(c[1]):g}", "sev": "wrong" if c[2] == "w" else "inc",
                  "comment": c[4], "code": c[3]} for c in q["cuts"]]
    res = {"total": int(t), "questions": questions, "marks": marks_,
           "circles": [{"ref": q["first"], "t": f"{q['scored']:g}"} for q in qres if q["first"]],
           "cuts": cuts, "not_evaluated_pages": sorted(set(ne) - {0})}
    mark._report_text(res)
    worst = sorted(questions, key=lambda q: q["scored"] - q["max"])[:2]
    res["feedback"] = (f"{int(t)}/{marks_total:g}. Most marks were lost in " +
                       " and ".join(f"{q['id']} ({q['scored']:g}/{q['max']:g})" for q in worst) + ". " +
                       (f"Main issue: {res['roadmap'][0]['deficiency'].split(':')[0].lower()}. Next time: {res['roadmap'][0]['action']}"
                        if res["roadmap"] else "Keep the same standard in every answer."))
    return res, []
