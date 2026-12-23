"""Opus marking - one call per sheet, straight against the official answer key (no rubric step).

Cost controls: cached prefix (rules + question paper + answer key + worked example, identical for every student of
a paper), batch half price, short-code replies, scores worked out by the script, code pre-checks (MCQ key letters,
key figures found / missing), page images only for table / hard-to-read pages, decision memory per paper,
and an oddity check that re-asks when a question looks wrongly marked "not attempted".
"""
import base64, json, os, re, logging, subprocess
from pathlib import Path
import mark

log = logging.getLogger("omark")
HERE = Path(__file__).resolve().parent
MODEL = os.environ.get("MARK_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("MARK_EFFORT", "medium")

SCHEMA = """Reply with ONLY this compact JSON (no prose):
{"q": [["Q1", 5, "Pg 5-6", "P5L2", "what was right, max 12 words", "topic, max 6 words", "key's answer in one line"]],
 "m": "P1:1h,2h,3t2/2,4x0/2(d),5t;P2:1h,2t,3t,4x,5t",
 "c": [["P2L4", -1, "w", "WRONG_FIGURE", "max 15 words: what is wrong + key's correct point/figure/section", "Q1"]],
 "ne": [],
 "f": "3 short sentences for the portal: total, where marks were lost, what to write next time."}
- q = EVERY question that counts (compulsory + the optional ones the student chose, as the paper's instructions say),
  ids as numbered in the question paper (MCQ section "Part I"): [id, max marks, pages, line ref of the question's first
  line (its circled total goes there), what was right, topic, key's answer]. The max values must add up to the paper's
  total. Do NOT give scores: each score = max + its cuts, worked out by the script.
- c = EVERY mark lost, as a cut: [line ref, minus marks (0.5 steps), "w" wrong or "i" incomplete, CODE, note, question id].
  A question not attempted = one NOT_ATTEMPTED cut of its full marks on the nearest line. Codes: """ + ", ".join(mark.CODES) + """.
  The final total must be a WHOLE number: if the cuts leave a half mark, add one more real -0.5 cut the key supports.
- m = per page, EVERY transcript line, in order: <line no><t|x|h>[label]. t = right point / correct row, x = wrong, missing
  or irrelevant point / wrong row, h = only headings, dates, column titles, question numbers. Every paragraph, bullet,
  journal entry, ledger / table row and MCQ answer MUST get t or x. At most about a third of a page's lines may be h.
  MCQ / True-False lines get a label with the real marks (2/2 or 0/2(d)). Do not put question totals in m.
- ne = page numbers (integers) from a different test; give their lines no marks.
- Mark against the OFFICIAL ANSWER KEY exactly as an ICAI examiner would, at the strictness of the worked example.
- ICAI step marking: give credit for every correct step, entry, provision and figure that the key rewards. Never cut twice
  for the same mistake: figures that are wrong only because of an earlier error get credit if the method is right
  (consequential error rule). Cut only what the key supports.
- Accounts / tax computations - split each question's marks over its steps the way the key lays them out (each
  journal entry, each ledger / statement item, each working note, each adjustment, the final figure):
  * a correct item earns its share even if other items are wrong;
  * a wrong item loses only its own share (usually 0.5), never the whole question;
  * a correct method with an arithmetic slip loses 0.5 for the slip only;
  * an item correctly treated but placed on the wrong side / wrong head loses half its share;
  * a missing format element (heading, date, total) is -0.5 once per question, not per item;
  * the final answer mark is lost only if the final figure is wrong for a reason not already cut.
- Before replying, check every question: are its cuts each tied to a separate key point, with no point cut twice?
- Where page images are attached, read the handwriting from them; the transcript gives line references and may contain
  reading mistakes. The pre-check notes are computed by a script - use them, but judge yourself."""


# ---------------- answer key / question paper text (cached per paper) ----------------
def _pdf_text_pages(pdf):
    try:
        import fitz
        return [p.get_text() for p in fitz.open(pdf)]
    except ImportError:
        out = subprocess.run(["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True).stdout
        return out.split("\f")


MAX_KEY_IMAGES = 30        # image-only answer-key pages sent (costing keys can be all scans)
MAX_IMAGES = 60            # all images in one request (API request-size limits)


def _pdf_page_images(pdf, pages, side=1000):
    blocks = []
    try:
        import fitz
        doc = fitz.open(pdf)
        for i in pages[:MAX_KEY_IMAGES]:
            pix = doc[i].get_pixmap(dpi=80)                     # ~660x935 px, plenty for printed key tables
            blocks.append(base64.b64encode(pix.tobytes("jpeg", jpg_quality=70)).decode())
    except ImportError:
        pass
    return blocks


def paper_material(qp_pdf, key_pdf, cache_dir):
    """Text of the question paper and key; image-only key pages as images. Cached on disk per paper."""
    f = Path(cache_dir) / "paper_material.json"
    if f.exists():
        return json.load(open(f))
    clean = lambda t: re.sub(r"(?im)^.*(follow us on|www\.charteredstudies).*$", "", t)
    qp = "\n".join(clean(t) for t in _pdf_text_pages(qp_pdf))
    kp = _pdf_text_pages(key_pdf)
    key = "\n".join(clean(t) for t in kp)
    img_pages = [i for i, t in enumerate(kp) if len(t.strip()) < 300]
    mat = {"qp": qp, "key": key, "key_images": _pdf_page_images(key_pdf, img_pages)}
    # MCQ answers the key states plainly ("SOLUTION :- (d)" / "1. Option (b)")
    mcq = re.findall(r"SOLUTION\s*:?-?\s*\(?([a-dA-D])\)", key)
    if not mcq:
        mcq = [b for _, b in re.findall(r"(?m)^\s*(\d+)\.\s+Option\s*\(([a-dA-D])\)", key)]
    mat["mcq_key"] = [x.lower() for x in mcq]
    figs = lambda t: {n.strip(",") for n in re.findall(r"\d[\d,]{3,}", t)}
    given = figs(qp)
    mat["key_figures"] = sorted(n for n in figs(key) - given
                                if len(n.replace(",", "")) >= 4 and not re.fullmatch(r"(19|20)\d\d", n.replace(",", "")))
    json.dump(mat, open(f, "w"))
    return mat


def _example(title, sheet_id):
    idx = json.load(open(HERE / "examples" / "index.json"))
    t = title.upper()
    group = ("tax" if re.search(r"\bTAX|GST|SUPPLY|INCOME", t) else "audit" if "AUDIT" in t else
             "law" if re.search(r"\bLAW|COMPANY|CONTRACT|SALE OF GOODS", t) else "accounts")
    cands = [e for e in idx if e["group"] == group and e["sheet"] != str(sheet_id)]
    other = [e for e in cands if e["paper"].upper() not in t]   # never an example from the same paper
    txt = (HERE / "examples" / other[0]["file"]).read_text() if other else ""
    corr = HERE / "examples" / "auditor_corrections.md"
    if corr.exists():
        txt += "\n\nAUDITOR CORRECTIONS TO FOLLOW:\n" + corr.read_text()
    return txt


# ---------------- decision memory per paper ----------------
# Not shared across students: MCQ options, "not attempted", rounding and presentation are about one sheet only.
# 19 Dec: CS33080's own wrong MCQ reads were stored here, then fed back on every re-check of that sheet.
NO_MEMORY = {"MCQ_WRONG", "NOT_ATTEMPTED", "ROUNDING", "PRESENTATION"}


def memory_text(mem_path, limit=40, sheet=None):
    if not os.path.exists(mem_path):
        return ""
    mem = [m for m in json.load(open(mem_path)) if m["code"] not in NO_MEMORY and "Rounded down" not in m["note"]
           and str(sheet) not in [str(x) for x in m.get("sheets", [])]]
    if not mem:
        return ""
    lines = [f"- {m['q']}: {m['code']} {m['cut']} - {m['note']} (seen {m['n']}x)" for m in
             sorted(mem, key=lambda m: -m["n"])[:limit]]
    return "DECISIONS ALREADY TAKEN ON THIS PAPER FOR OTHER STUDENTS (apply the same way when the same mistake appears):\n" + "\n".join(lines)


def memory_add(mem_path, res, sheet=None):
    mem = json.load(open(mem_path)) if os.path.exists(mem_path) else []
    for q in res["questions"]:
        for l in q["lost"]:
            m = re.match(r"\[(-?[\d.]+)\] ([^:]+): (.*)", l)
            if not m: continue
            cut, label, note = m.groups()
            code = next((k for k, v in mark.CODES.items() if v[0] == label), label)
            if code in NO_MEMORY or "Rounded down" in note: continue
            key = (q["id"], code, note[:40].lower())
            hit = next((x for x in mem if (x["q"], x["code"], x["note"][:40].lower()) == key), None)
            if hit:
                if str(sheet) in [str(x) for x in hit.get("sheets", [])]: continue    # a re-check is not a 2nd student
                hit["n"] += 1; hit.setdefault("sheets", []).append(str(sheet))
            else: mem.append({"q": q["id"], "code": code, "cut": cut, "note": note, "n": 1, "sheets": [str(sheet)]})
    json.dump(mem[-300:], open(mem_path, "w"), indent=1)


# ---------------- pre-checks ----------------
def prechecks(mat, pages):
    notes = []
    if mat.get("mcq_key"):
        notes.append("MCQ answers in the key, in order: " + ", ".join(f"{i+1}={a}" for i, a in enumerate(mat["mcq_key"])))
    text = " ".join(l["text"] for p in pages for l in p["lines"])
    norm = lambda s: s.replace(",", "")
    sfig = {norm(n) for n in re.findall(r"\d[\d,]{3,}", text)}
    kf = mat.get("key_figures") or []
    found = [n for n in kf if norm(n) in sfig]
    missing = [n for n in kf if norm(n) not in sfig]
    if kf:
        notes.append(f"Key figures the student also wrote: {', '.join(found[:60]) or 'none'}")
        notes.append(f"Key figures NOT found anywhere in the student's answer: {', '.join(missing[:60]) or 'none'}")
    return "PRE-CHECK (script):\n" + "\n".join(notes) if notes else ""


def _img(path):
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.b64encode(open(path, "rb").read()).decode()}}


def image_pages(pages):
    """Pages that get an image: tables / lots of figures, or not clearly legible."""
    out = []
    for p in pages:
        if p.get("blank") or not p["lines"]: continue
        numeric = sum(1 for l in p["lines"] if re.search(r"\d{3}", l["text"]))
        # MCQ answer pages always go first: handwritten (ii)/(iii)/(iv) are often misread in the transcript
        # (19 Dec, CS33080: 15.5/30 given, 23/30 on the sheet; that page had no image)
        mcq = sum(1 for l in p["lines"] if re.search(r"(?i)\((i{1,3}|iv|[a-d])\)|\boption\b|\b(i{1,3}|iv)\s*$", l["text"]))
        if mcq >= 4 and mcq >= 0.3 * len(p["lines"]):
            out.append((-1, 0, p["page"]))
        elif p["legibility"] != "good" or numeric >= 0.35 * len(p["lines"]):
            out.append((int(p["legibility"] == "good"), -numeric / max(1, len(p["lines"])), p["page"]))
    return [pg for *_, pg in sorted(out)]          # hard-to-read pages first, then the most numeric


def key_fixes(title):
    """Verified errors in an official answer key (key_fixes.json: paper title -> correction). They override the key."""
    f = HERE / "key_fixes.json"
    if not f.exists(): return ""
    fixes = json.loads(f.read_text())
    t = re.sub(r"\W+", " ", title).upper().strip()
    hit = [v for k, v in fixes.items() if re.sub(r"\W+", " ", k).upper().strip() == t]
    return ("ANSWER KEY CORRECTIONS (verified; these override the key above):\n" + "\n".join(hit) + "\n\n") if hit else ""


def params(mat, title, marks, sheet_id, student, transcript_text, pages, imgdir, mem_path, fix_note=None):
    prefix = (f"PAPER: {title} ({marks:g} marks)\n\nQUESTION PAPER:\n{mat['qp']}\n\nOFFICIAL ANSWER KEY:\n{mat['key']}\n\n"
              f"{key_fixes(title)}{_example(title, sheet_id)}")
    sys_blocks = [{"type": "text", "text": mark.RULES + "\n\n" + SCHEMA},
                  {"type": "text", "text": prefix}]
    sys_blocks[-1]["cache_control"] = {"type": "ephemeral"}
    content = []
    for b in (mat.get("key_images") or [])[:MAX_KEY_IMAGES]:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b}})
    if content:
        content.append({"type": "text", "text": "(Above: answer-key pages that are images.)", "cache_control": {"type": "ephemeral"}})
    room = max(0, MAX_IMAGES - len((mat.get("key_images") or [])[:MAX_KEY_IMAGES]))
    for pg in image_pages(pages)[:room]:
        f = Path(imgdir) / f"p-{pg:02d}.jpg"
        if f.exists():
            mcqp = "mcq-hi" in (next((p.get("notes") or "" for p in pages if p["page"] == pg), ""))
            content += [{"type": "text", "text": f"Student page {pg}" + (
                " (MCQ answers: take every option from THIS image, question number by question number; the transcript "
                "misreads (ii)/(iii)/(iv) and mixes columns):" if mcqp else ":")}, _img(f)]
    user = "\n\n".join(filter(None, [memory_text(mem_path, sheet=sheet_id), prechecks(mat, pages),
                                     f"Student: {student}\nTRANSCRIPT (exact copy, line refs PnLm):\n{transcript_text}"]))
    if fix_note:
        user += "\n\nYOUR PREVIOUS ANSWER WAS REJECTED: " + fix_note + " Return the full corrected JSON."
    content.append({"type": "text", "text": user})
    p = {"model": MODEL, "max_tokens": 32000, "system": sys_blocks, "messages": [{"role": "user", "content": content}],
         "output_config": {"effort": EFFORT}}
    return p


# ---------------- parse + oddity check ----------------
def parse(txt, marks, pages, odd_ok=False):
    res, errs = mark.parse(txt, {"questions": []}, marks, pages)
    if errs:
        return None, errs
    d = json.loads(txt)
    extra = {str(x[0]): x for x in d.get("q") or []}
    for q in res["questions"]:
        x = extra.get(q["id"]) or []
        if len(x) > 5 and x[5]: q["topic"] = x[5]
        if len(x) > 6 and x[6]: q["prescribed"] = [x[6]]
    # oddity: a question marked "not attempted" although an answer for it appears in the transcript.
    # Asked once; if Opus looks again and still says not attempted (e.g. only the heading was written), accept it.
    for q in ([] if odd_ok else res["questions"]):
        if q["scored"] == 0 and any("Not attempted" in l for l in q["lost"]):
            num = re.sub(r"\D", "", q["id"])
            if not num: continue
            # sub-part (Q1b, 3(c), 6B): the heading must name that letter too - 18 Dec, 4 of 4 re-asks were a
            # neighbouring part's heading (Q1 / 3(b)) and cost a full second call each
            sub = re.search(r"\d+\s*\(?\s*([a-hA-H]|i{1,3}|iv|v)\s*\)?\s*$", q["id"])
            tail = (rf"\s*\.?\s*\(?\s*{sub.group(1)}\b" if sub else r"\b")
            pat = re.compile(rf"(?i)^\W*(q|ques|question|ans|answer)?\.?\s*[-:]?\s*{num}{tail}" if sub else
                             rf"(?i)^\W*(q|ques|question|ans|answer)\.?\s*[-:]?\s*{num}\b")
            mcq_line = re.compile(r"(?i)^\W*(q|mcq)?\.?\s*\d+\W*\(?[a-d]\)?\W*$")
            hit = []
            for p in pages:
                if p["page"] in set(res["not_evaluated_pages"]): continue
                for k, l in enumerate(p["lines"]):
                    if pat.search(l["text"]) and not mcq_line.match(l["text"]):
                        body = [x for x in p["lines"][k + 1:k + 6] if len(x["text"].split()) > 3]
                        if len(body) >= 2: hit.append(f"P{p['page']}L{l['n']}")
            if hit:
                return None, [f"{q['id']} was marked not attempted, but the transcript has a heading for it at {', '.join(hit[:3])} - "
                              f"check that answer and mark it"]
    mark._report_text(res)
    return res, []
