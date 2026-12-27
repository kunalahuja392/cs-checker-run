import re
"""Steps 2-3 - Claude builds a rubric once per paper, then marks each student EXTREMELY strictly.
Low-cost mode: marking goes through the Message Batches API (50% off), Claude replies in short codes,
up-front thinking is off, and all report wording is filled in here from templates + the rubric.
The checked PDF is built by the same csreport.mjs, so the format is unchanged."""
import base64, json, os, re, logging, requests

log = logging.getLogger("mark")
API = "https://api.anthropic.com/v1/messages"
RUBRIC_MODEL = os.environ.get("RUBRIC_MODEL", "claude-opus-5-5")
MARK_MODEL = os.environ.get("MARK_MODEL", "claude-sonnet-5-5")
MARK_EFFORT = os.environ.get("MARK_EFFORT", "medium")
# USD per 1M tokens: input, output, cache write (5 min), cache read  (batch = half of these)
PRICE = {"claude-opus-5-6": (4, 20, 5, 0.20), "claude-sonnet-5-6": (2, 10, 2.5, 0.10),
         "claude-opus-5-5": (4, 20, 5, 0.20), "claude-sonnet-5-5": (2, 10, 2.5, 0.10), "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01)}

RULES = """You are a senior ICAI examiner checking for the Chartered Studies test series. Marking is EXTREMELY STRICT:
no benefit of the doubt; when in doubt give the LOWER mark; marks in 0.5 steps; FINAL TOTAL MUST BE A WHOLE NUMBER
(round DOWN with a real, written half-mark cut). Every cut must be supported by the rubric.
- Mark only points that are in the rubric.
- Every provision needs its section/rule/SA number. No section at all = provision marks halved; each missing specific section = -0.5.
  Wrong Act/Rules name or year = -0.5.
- Key terms missing or vague = -0.5 each; vague/half-written points = 0.
- Case questions: Provision -> Facts -> Conclusion. No application = 0 for that part; conclusion without reason = 0;
  wrong conclusion = 0 for conclusion AND application; irrelevant provisions = cross + cut.
- Computations: wrong final figure = max 0.5 for that step; no working = 0; each missing working -0.5 in long answers;
  totals that don't add = -0.5. Items given in the question but left out = cut per item.
- Accounts: missing narration -0.5 per entry (capped); key working notes must be written.
- True/False with reason: 1 + 1; a reason that only restates the statement loses the reason mark.
- MCQ: right/wrong only; unclear letter = 0.
- Sub-parts not attempted = 0 and flagged. Extra optional answers beyond the number allowed are NOT counted.
  Pages from a different test are not evaluated.
- Full marks only if every key point, section and conclusion are present.
STRICTER STANDARD (Kunal, 15 Dec 2026 - CA exam level; 70/100 is rare in real CA exams):
- Sections: an answer that cites NO section/rule at all loses HALF of its provision/theory marks (cut that amount,
  not 0.5). Otherwise each missing specific section/rule/notification is -0.5 SEPARATELY (never one cut for many).
- Computations: if the question's final figure (total income, tax payable, net GST payable, profit, value, ratio asked)
  is not reached, that question can score at most HALF its marks. Every figure without its working = -0.5 each.
- Presentation: -0.5 per descriptive question with no proper format (numbered working notes, headings, final answer
  clearly stated). Theory points must be complete (provision + condition + effect); a half-written point = 0.
- Case answers: the conclusion must be stated with its reason; a conclusion line missing = -1, not -0.5.
- Before replying, re-check every descriptive question that would score above 75% of its marks against the key line by
  line; give above 80% only if it matches the key in substance, sections, workings and conclusion. In a real CA exam a
  descriptive section above 60-65% is uncommon - mark to that standard. Every cut must still be one the key supports.
- Full marks on a descriptive (law/audit/theory/case) part are allowed ONLY if EVERY sub-part (i), (ii), (iii)... has
  its own section cited, the facts applied and its own conclusion. Check each sub-part separately: a sub-part with no
  section is NO_SECTION -0.5 even if the conclusion is right (e.g. 16 Dec: Law Q3A (iii) had no section and got 5/5).
- The transcript can misread handwritten digits (19 Dec: "3,17,00,000" read as "71,70,000"; Δn = 9,00,00,000/680 read as
  "30,00,000/5,00,000"). Before any WRONG_FIGURE cut, look at that line in the page image; cut only if the
  image itself shows the wrong figure. If the image is not supplied or unclear, give the benefit of the doubt.
- MCQ answers: read every answer from the page IMAGE, not the transcript. Handwritten roman numerals are misread
  ((ii) vs (iii) vs (iv), "ü" = (ii)); on a page with answers in 2-3 columns the transcript mixes the columns, so match
  each answer to its own question number on the image. When the handwriting can be read as the key's option
  (e.g. "(iii" with three dots, or a numeral between ii and iii), give the student the benefit of the doubt.
- Choice papers ("solve any 3 from remaining 4"): mark every optional question the student attempted, then put in q
  only the N that score highest (their max adds to the paper total). A question only started (a few lines, abandoned)
  is never counted in place of a finished one. Say in the feedback which question was not counted (19 Dec, CS33118:
  Q5 fully answered was left out and an abandoned Q2(B) was counted as 0/10).
- One cut = one mistake. Never put a doubt ("??", "ok", "check") in a cut note: if the student is right, there is no cut.
- Struck-out (crossed-out) text is not part of the answer: never cut marks for it and never credit it.
- Broad section right but sub-clause/sub-section missing (s.17(5) for s.17(5)(a)): one -0.5 per question for that,
  not one per clause. Citation cuts in a question never exceed a quarter of its marks (enforced in code)."""

CODES = {  # code: (label, method, practice action)
    "NO_SECTION": ("Section/rule not cited", "Write the section / rule / SA number with every provision.", "Make a section list for this chapter."),
    "WRONG_SECTION": ("Wrong section / Act / year", "Quote the exact Act, section and year from the module.", "Revise the citations of this chapter."),
    "KEY_TERM": ("Key term missing", "Use the exact technical terms from the ICAI answer.", "Learn the key terms of this topic."),
    "VAGUE": ("Vague / incomplete point", "Write each point fully: provision, condition and effect.", "Rewrite this answer in full points."),
    "NO_APPLICATION": ("Facts not applied", "Apply the provision to the facts of the case before concluding.", "Practise 3 case studies in P-F-C format."),
    "WRONG_CONCLUSION": ("Wrong conclusion", "Reach the conclusion only from the provision applied to the facts.", "Redo this case with the correct conclusion."),
    "NO_CONCLUSION": ("Conclusion missing", "End every case answer with a clear conclusion.", "Add a conclusion line to every case answer."),
    "IRRELEVANT": ("Irrelevant content", "Answer only what is asked.", "Re-read the question before writing."),
    "WRONG_TREATMENT": ("Wrong treatment", "Learn the correct treatment from the ICAI answer.", "Redo this question."),
    "WRONG_FIGURE": ("Wrong figure", "Recheck each computation against the data given.", "Redo the computation with workings."),
    "NO_WORKING": ("Working not shown", "Show every working note and formula in words.", "Write working notes for every figure."),
    "TOTAL_ERROR": ("Totals do not agree", "Cast and cross-check totals before moving on.", "Practise casting accounts."),
    "ITEM_MISSED": ("Item from the question missed", "Tick off every item given in the question.", "Rework using every item given."),
    "NO_NARRATION": ("Narration missing", "Write a narration under every journal entry.", "Add narrations to all entries."),
    "REASON_RESTATES": ("Reason only restates statement", "Give the provision/logic that makes it true or false.", "Rewrite the reasons."),
    "MCQ_WRONG": ("Wrong option", "Read each option against the facts.", "Reattempt the wrong MCQs."),
    "NOT_ATTEMPTED": ("Not attempted", "Attempt every part; write at least provision and conclusion.", "Time each question in the next test."),
    "FORMAT": ("Presentation", "Use proper headings, dates and format.", "Follow the ICAI answer format."),
}

SCHEMA = """Reply with ONLY this compact JSON (no prose):
{"q": [["Q1", 5, "Pg 5-6", "P5L2", "what was right, max 12 words"]],
 "m": "P1:1h,2h,3t2/2,4x0/2,5h,6t;P2:1h,2t,3t,4x,5t",
 "c": [["P2L4", -1, "w", "WRONG_CONCLUSION", "max 15 words: what is wrong + key's correct point/figure/section", "Q1"]],
 "ne": [],
 "f": "3 short sentences for the portal: total, where marks were lost, what to write next time."}
- q = EVERY rubric question that counts (compulsory + the optional ones the student chose): [id exactly as in the rubric,
  max marks, pages, line ref of the question's first line (its circle goes there), what was right]. Do NOT give scores:
  the score of each question = max + its cuts, worked out by the script.
- c = EVERY mark lost, as a cut: [line ref, minus marks (0.5 steps), "w" wrong or "i" incomplete, CODE, note, question id].
  A question not attempted = one NOT_ATTEMPTED cut of its full marks on the nearest line (e.g. the next question's heading).
  Codes: """ + ", ".join(CODES) + """.
  The final total must be a WHOLE number: if the cuts leave a half mark, add one more real -0.5 cut the rubric supports.
- m = per page, EVERY transcript line, in order: <line no><t|x|h>[label]. t = right point / correct row, x = wrong,
  missing or irrelevant point / wrong row, h = only headings, dates, column titles, question numbers. Every paragraph,
  bullet, journal entry, ledger / table row and MCQ answer MUST get t or x - students must never feel a line was skipped.
  At most about a third of a page's lines may be h. MCQ lines get a label: 2/2 when right, 0/2 when wrong (the cut note names the key's option). Do not put question totals in m.
- ne = page numbers (integers) that belong to a different test."""


def _headers():
    return {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01", "content-type": "application/json"}


def _cost(model, u, batch=False):
    pi, po, pw, pr = PRICE.get(model, PRICE["claude-sonnet-5-5"])
    c = (u.get("input_tokens", 0) * pi + u.get("output_tokens", 0) * po +
         u.get("cache_creation_input_tokens", 0) * pw + u.get("cache_read_input_tokens", 0) * pr) / 1e6
    return c / 2 if batch else c


def _text(msg):
    txt = "".join(b.get("text", "") for b in msg["content"] if b.get("type") == "text")
    return re.sub(r"^```(?:json)?|```$", "", txt.strip()).strip()


def _pdf_block(path):
    return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                           "data": base64.b64encode(open(path, "rb").read()).decode()}}


# ---------------- rubric (once per paper) ----------------
def build_rubric(qp_pdf, key_pdf, title, marks, cache_path):
    if os.path.exists(cache_path):
        return json.load(open(cache_path)), 0.0
    content = [_pdf_block(qp_pdf), _pdf_block(key_pdf), {"type": "text", "text": f"""Paper: {title} ({marks:g} marks).
Return ONLY JSON: {{"text": "...", "questions": [{{"id": "Q1", "topic": "...", "max": 5, "prescribed": "..."}}]}}
- text: compact exact rubric - instructions (compulsory / how many optional), then EVERY question and sub-part: max marks,
  each key point with marks, exact section/rule/SA number, key terms, exact final and intermediate figures, correct conclusion,
  usual wrong answers. MCQs: number, marks, correct option.
- questions: one entry per question as numbered in the paper (MCQ section as "Part I"); max must add to {marks:g}
  for the questions a student must answer; prescribed = one line with the key figures / conclusion / sections."""}]
    cost = 0.0
    for max_tokens in (24000, 48000):
        body = {"model": RUBRIC_MODEL, "max_tokens": max_tokens, "system": RULES, "output_config": {"effort": "medium"},
                "messages": [{"role": "user", "content": content}]}
        r = requests.post(API, json=body, headers=_headers(), timeout=900)
        if r.status_code != 200:
            raise RuntimeError(f"Claude API {r.status_code}: {r.text[:400]}")
        j = r.json(); cost += _cost(RUBRIC_MODEL, j["usage"])
        try:
            rub = json.loads(_text(j)); break
        except Exception:
            log.warning("rubric reply incomplete (stop: %s) - retrying with more room", j.get("stop_reason"))
    else:
        raise RuntimeError("could not build the rubric")
    json.dump(rub, open(cache_path, "w"), indent=1)
    return rub, cost


# ---------------- marking request ----------------
def mark_params(rubric, transcript_text, title, marks, student, fix_note=None):
    system = [{"type": "text", "text": RULES + "\n\n" + SCHEMA},
              {"type": "text", "text": f"PAPER: {title} ({marks:g} marks)\nRUBRIC:\n{rubric['text']}", "cache_control": {"type": "ephemeral"}}]
    user = f"Student: {student}\nTRANSCRIPT (exact copy, line refs PnLm):\n{transcript_text}"
    if fix_note:
        user += "\n\nYOUR PREVIOUS ANSWER WAS REJECTED: " + fix_note + " Return the full corrected JSON."
    p = {"model": MARK_MODEL, "max_tokens": 16000, "system": system, "messages": [{"role": "user", "content": user}],
         "output_config": {"effort": MARK_EFFORT}}
    if MARK_MODEL.startswith("claude-haiku"):
        p["thinking"] = {"type": "disabled"}
    return p


def mark_now(params):
    r = requests.post(API, json=params, headers=_headers(), timeout=600)
    if r.status_code != 200:
        raise RuntimeError(f"Claude API {r.status_code}: {r.text[:400]}")
    j = r.json()
    return _text(j), _cost(params["model"], j["usage"])


def batch_submit(reqs):
    """reqs = [(custom_id, params)] -> batch id"""
    r = requests.post(API + "/batches", headers=_headers(), timeout=300,
                      json={"requests": [{"custom_id": cid, "params": p} for cid, p in reqs]})
    if r.status_code != 200:
        raise RuntimeError(f"batch submit {r.status_code}: {r.text[:400]}")
    return r.json()["id"]


def batch_results(batch_id):
    """None while running; else {custom_id: (text or None, cost_usd, error)}"""
    r = requests.get(f"{API}/batches/{batch_id}", headers=_headers(), timeout=120); r.raise_for_status()
    b = r.json()
    if b["processing_status"] != "ended":
        return None
    out = {}
    rr = requests.get(b["results_url"], headers=_headers(), timeout=300); rr.raise_for_status()
    for line in rr.text.splitlines():
        if not line.strip(): continue
        d = json.loads(line); res = d["result"]
        if res["type"] == "succeeded":
            m = res["message"]
            out[d["custom_id"]] = (_text(m), _cost(m["model"], m["usage"], batch=True), None)
        else:
            out[d["custom_id"]] = (None, 0.0, f'{res.get("type")}: {json.dumps(res.get("error") or {})[:300]}')
    return out


# ---------------- parse + check ----------------
def _n_sections(note):
    """How many sections / rules a 'not cited' note lists ("Sections 7, 13, 16, 17(5), 49 not cited" -> 5)."""
    body = re.sub(r"(?i)\b(not cited|not quoted|missing|not stated|omitted)\b.*$", "", str(note))
    body = body.split(":", 1)[1] if ":" in body[:25] else body
    parts = [x for x in re.split(r",|;|\band\b|\s/\s", body)
             if re.search(r"\d|(?i:rule|section|notification|\bAS\b|\bSA\b|\bInd AS\b)", x)]
    return max(1, len(parts))


MIN_CUT = {"ITEM_MISSED": -1.0, "NO_CONCLUSION": -1.0}   # Kunal 15 Dec: stricter, CA-exam level


def _enforce_sections(q, cuts):
    """Kunal 15 Dec: each missing section / rule is -0.5 on its own - the model tends to lump several into one cut.
    Enforced here so it does not depend on the model; never takes a question below zero."""
    mx = {str(x[0]): float(x[1]) for x in q}
    for qid in mx:
        mine = [c for c in cuts if len(c) > 5 and str(c[5]) == qid]
        room = mx[qid] + sum(float(c[1]) for c in mine)          # marks still left in this question
        for c in mine:
            if c[3] in MIN_CUT:                                   # a whole point / conclusion missing costs at least 1
                want = MIN_CUT[c[3]]
            elif c[3] == "NO_SECTION":
                want = -0.5 * _n_sections(c[4])
            else:
                continue
            extra = max(0.0, float(c[1]) - want)                 # how much more to cut
            extra = min(extra, room)
            extra = int(extra * 2) / 2
            if extra > 0:
                c[1] = float(c[1]) - extra; room -= extra
                if c[3] == "NO_SECTION": c[4] = str(c[4]).rstrip(".") + " (-0.5 each)"


def _cap_sections(q, cuts):
    """Kunal/student query 18 Dec (TCS2847): 3 of 5 marks lost only for sub-clauses (s.17(5)(a) vs s.17(5)) is too much.
    Section/clause citation cuts in one question are capped at a quarter of its marks (min 0.5, 0.5 steps);
    cuts beyond the cap are dropped, the last first."""
    mx = {str(x[0]): float(x[1]) for x in q}
    for qid in mx:
        cap = max(0.5, int(mx[qid] * 0.25 * 2) / 2)
        # "no section at all" (half the provision marks, RULES) is not a clause-precision cut - left alone
        sec = [c for c in cuts if len(c) > 5 and str(c[5]) == qid and c[3] == "NO_SECTION"
               and not re.search(r"(?i)no section|blank|at all|none cited|without any section", str(c[4]))]
        tot = -sum(float(c[1]) for c in sec)
        for c in reversed(sec):
            if tot <= cap + 1e-9: break
            over = tot - cap
            if -float(c[1]) <= over + 1e-9:
                cuts.remove(c); tot += float(c[1])
            else:
                c[1] = float(c[1]) + over; tot = cap
                c[4] = re.sub(r"\s*\(-0\.5 each\)", "", str(c[4])) + " (citation cuts capped)"


ROUND_DOWN = False   # set by run.py on the last try: a .5 total is rounded down with a visible note


def parse(txt, rubric, marks, pages):
    """Short-code reply -> full result dict. Scores are computed here from the cuts. Returns (res, errors)."""
    try:
        d = json.loads(txt)
    except Exception as e:
        return None, [f"invalid JSON ({e})"]
    refs = {f"P{p['page']}L{l['n']}" for p in pages for l in p["lines"]}
    errs = []
    q = d.get("q") or []
    cuts = d.get("c") or []
    qids = [str(x[0]) for x in q]
    if abs(sum(float(x[1]) for x in q) - marks) > 1e-6:
        errs.append(f"q max values add to {sum(float(x[1]) for x in q):g}, must add to {marks:g}")
    for c in cuts:
        if float(c[1]) >= 0 or float(c[1]) * 2 != int(float(c[1]) * 2): errs.append(f"cut {c[0]} must be negative, 0.5 steps")
        if len(c) < 6 or str(c[5]) not in qids: errs.append(f"cut {c[0]} has no valid question id")
    # a cut whose own note says the student is right is dropped (19 Dec, CS33083: "-1 Wrong option ... key 3=(a),
    # student A correct" stayed in and cost the student a mark)
    def _same(t):     # "key (a) ...; student wrote (a)" - the note itself shows the student matched the key
        k = re.search(r"(?i)\bkey\s*[:=]?\s*\(?([a-d]|i{1,3}|iv)\)", t)
        st = re.search(r"(?i)\b(?:student\s+(?:wrote|chose|answered|marked)|chose|answered|image shows)\s*\(?([a-d]|i{1,3}|iv)\)", t)
        return bool(k and st and k.group(1).lower() == st.group(1).lower())
    cuts[:] = [c for c in cuts if not (len(c) > 3 and c[3] == "MCQ_WRONG" and _same(str(c[4])))]
    _doubt = re.compile(r"(?i)\bstudent('s)?\s+(answer\s+)?(\(?[a-d]\)?\s+)?(is\s+)?correct|\brecheck\b|actually correct"
                        r"|matches the key|= ?key\b|no cut|correct per key|\?\?|-\s*ok\b|\bok\s*$|\s-\s*check\b")
    # dropped only when every part of the note doubts it ("Q7 correct per key - check; Q11 D wrong" keeps Q11's cut)
    cuts[:] = [c for c in cuts if not (len(c) > 4 and all(_doubt.search(part) for part in re.split(r";\s*(?=(?:GST\s*|IT\s*|MCQ\s*)?Q?\s*\d)", str(c[4])) if part.strip()))]
    if not errs:
        _enforce_sections(q, cuts)
        _cap_sections(q, cuts)
    scored = {}
    for x in q:
        lost = -sum(float(c[1]) for c in cuts if len(c) > 5 and str(c[5]) == str(x[0]))
        if lost > float(x[1]) + 1e-6: errs.append(f"{x[0]}: cuts {lost:g} exceed max {float(x[1]):g}")
        scored[str(x[0])] = max(0.0, float(x[1]) - lost)
    t = sum(scored.values())
    rounded = None
    if t != int(t) and ROUND_DOWN:
        # take the half from a question that has a half mark itself, not from an MCQ part (19 Dec: MCQs 23/30
        # showed as 22.5 while the student's claim of 23 was right)
        half = [k for k in scored if scored[k] != int(scored[k])] or list(scored)
        rounded = max(half, key=lambda k: (not re.search(r"(?i)part\s*-?\s*i\b|mcq", k), scored[k]))
        scored[rounded] -= t - int(t); t = sum(scored.values())
    if t != int(t): errs.append(f"total comes to {t:g} - add one real -0.5 cut so it is a whole number")
    marks_list = []
    for part in (d.get("m") or "").split(";"):
        if ":" not in part: continue
        pg, items = part.split(":", 1)
        pgn = re.sub(r"\D", "", pg)
        for it in items.split(","):
            mm = re.match(r"\s*(\d+)([txh])(.*)", it)
            if mm:
                marks_list.append({"ref": f"P{pgn}L{mm.group(1)}", "type": {"t": "tick", "x": "cross", "h": "none"}[mm.group(2)],
                                   "label": mm.group(3).strip() or None})
    bad = [m_["ref"] for m_ in marks_list if m_["ref"] not in refs] + [c[0] for c in cuts if c[0] not in refs] + \
          [x[3] for x in q if len(x) > 3 and x[3] not in refs]
    if bad: errs.append("unknown line refs " + ", ".join(map(str, bad[:5])))
    ne = {int(re.sub(r"\D", "", str(x)) or 0) for x in d.get("ne") or []}
    seen = {x["ref"]: x["type"] for x in marks_list}
    for p in pages:
        if p["page"] in ne or p.get("blank") or not p["lines"]:
            continue
        refs_p = [f"P{p['page']}L{l['n']}" for l in p["lines"]]
        missing = [r for r in refs_p if r not in seen]
        # a missed short line with no figures is only a heading - accept it as h
        text = {f"P{p['page']}L{l['n']}": l["text"] for l in p["lines"]}
        real = [r for r in missing if re.search(r"\d", text[r]) or len(text[r].split()) > 4]
        if real:
            errs.append(f"page {p['page']}: lines not marked t/x/h: " + ",".join(r.split("L")[1] for r in real[:25]))
        h = sum(1 for r in refs_p if seen.get(r, "none") == "none")
        if len(refs_p) >= 6 and h > 0.4 * len(refs_p):
            # Fix in code instead of a paid re-ask (6 of 7 re-asks on 16 Dec were only this): a written line left
            # as h gets a tick (a cross only beside a crossed line); short headings stay h.
            marked = [(i, seen[r]) for i, r in enumerate(refs_p) if seen.get(r, "none") != "none"]
            if marked:
                by_ref = {x["ref"]: x for x in marks_list}
                for i, r in enumerate(refs_p):
                    if seen.get(r, "none") != "none" or not (re.search(r"\d", text[r]) or len(text[r].split()) > 4):
                        continue
                    # tick by default (marks come from cuts, not from symbols); cross only right next to a cross
                    near = [t for j, t in marked if abs(j - i) == 1]
                    typ = "cross" if "cross" in near else "tick"
                    if r in by_ref: by_ref[r]["type"] = typ
                    else: marks_list.append({"ref": r, "type": typ}); by_ref[r] = marks_list[-1]
                    seen[r] = typ
                h = sum(1 for r in refs_p if seen.get(r, "none") == "none")
            if h > 0.4 * len(refs_p):
                errs.append(f"page {p['page']}: too many h ({h}/{len(refs_p)}) - give rows and paragraphs t or x")
    if errs:
        return None, errs
    rq = {x["id"]: x for x in rubric.get("questions", [])}
    questions = []
    for x in q:
        qid, mx, pgs = str(x[0]), float(x[1]), x[2]
        ok = x[4] if len(x) > 4 else ""
        info = rq.get(qid, {})
        sc = scored[qid]
        questions.append({"id": qid, "topic": info.get("topic", qid), "max": mx, "scored": sc, "pages": pgs,
                          "correct": [f"[{sc:g}/{mx:g}] {ok}"] if sc > 0 else [],
                          "lost": [f"[{float(c[1]):g}] {CODES.get(c[3], (c[3],))[0]}: {c[4]}" for c in cuts if str(c[5]) == qid]
                                  + (["[-0.5] Rounded down to whole marks (portal accepts whole numbers only)"] if qid == rounded else []),
                          "prescribed": [info.get("prescribed", "")]})
    res = {"total": int(t), "questions": questions, "marks": marks_list,
           "circles": [{"ref": x[3], "t": f"{scored[str(x[0])]:g}"} for x in q if len(x) > 3],
           "cuts": [{"ref": c[0], "cut": f"{float(c[1]):g}", "sev": "wrong" if c[2] == "w" else "inc",
                     "comment": c[4], "code": c[3]} for c in cuts],
           "not_evaluated_pages": sorted(ne - {0}), "feedback": d.get("f", "")}
    _report_text(res)
    return res, []


def _ref_order(pages):
    o, k = {}, 0
    for p in pages:
        for l in p["lines"]:
            o[f"P{p['page']}L{l['n']}"] = k; k += 1
    return o


def _report_text(res):
    """Roadmap, strengths and directive from the codes - same report sections as hand checking."""
    by_code = {}
    for c in res["cuts"]:
        by_code.setdefault(c["code"], []).append(c)
    rm = []
    for code, cs in sorted(by_code.items(), key=lambda kv: sum(float(c["cut"]) for c in kv[1])):
        lost = -sum(float(c["cut"]) for c in cs)
        label, method, action = CODES.get(code, (code, "Follow the ICAI answer.", "Redo this question."))
        rm.append({"deficiency": f"{label}: {lost:g} marks lost ({cs[0]['comment'][:60]})",
                   "severity": "CRITICAL" if lost >= 3 else "MAJOR", "method": method, "action": action})
    res["roadmap"] = rm[:4]
    good = sorted(res["questions"], key=lambda q: -(q["scored"] / q["max"] if q["max"] else 0))
    res["strengths"] = [f"{q['id']} ({q['topic']}): {q['scored']:g}/{q['max']:g}" + (f" - {q['correct'][0].split('] ', 1)[-1]}" if q["correct"] else "")
                        for q in good[:3] if q["scored"] > 0] or ["Attempted the paper - keep writing every question."]
    worst = rm[0]["deficiency"].split(":")[0] if rm else "none"
    res["directive"] = (f"Strongest point: {res['strengths'][0].split(':')[0]}. Main recurring error: {worst.lower()}. "
                        f"Most important next step: {rm[0]['action'] if rm else 'keep the same standard in every answer.'}")


MARK_X = 0.93   # right-hand tick column (page width = 1)


def short_label(lab):
    """A line holding several MCQ answers gets one combined score ("2/3") so the label stays in the margin."""
    lab = str(lab or "").strip()
    fr = re.findall(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", lab)
    if len(fr) > 1:
        a = sum(float(x) for x, _ in fr); b = sum(float(y) for _, y in fr)
        return f"{a:g}/{b:g}"
    return lab


def to_spec(res, pages, upright_pdf, out_pdf, meta):
    """Line references -> csreport.mjs annotations (same look as hand-checked sheets)."""
    ys = {f"P{p['page']}L{l['n']}": (p["page"] - 1, l["y"]) for p in pages for l in p["lines"]}
    ann = [[] for _ in pages]
    ann[0].append({"k": "total", "x": 1.14, "y": 0.0, "t": f"{int(res['total'])} / {meta['marks']:g}"})
    xend = {f"P{p['page']}L{l['n']}": l.get("x2", 0.85) for p in pages for l in p["lines"]}
    skip = {int(x) for x in res.get("not_evaluated_pages") or []}
    # One mark per line, placed in a fixed right-hand column like the hand-checked sheets,
    # so ticks never sit on the student's writing; a cross wins over a tick on the same line.
    best = {}
    for m in res.get("marks") or []:
        if m["ref"] not in ys or m["type"] == "none" or ys[m["ref"]][0] + 1 in skip: continue
        old = best.get(m["ref"])
        if old is None or (m["type"] != "tick" and old["type"] == "tick"):
            if old is not None and old.get("label") and not m.get("label"): m = {**m, "label": old["label"]}
            best[m["ref"]] = m
        elif m.get("label") and not old.get("label"):
            old["label"] = m["label"]
    # pages with answers in columns (MCQ lists): a mark goes right after its own line, not in the one margin column,
    # or marks of different columns collide (19 Dec, CS33080)
    xs = {f"P{p['page']}L{l['n']}": (l.get("x", 0.1), l.get("x2", 0.85)) for p in pages for l in p["lines"]}
    multi = set()
    for p in pages:
        L = [l for l in p["lines"] if l.get("x") is not None]
        if len(L) >= 8 and sum(l["x"] >= 0.33 for l in L) >= 0.25 * len(L) and sum(l["x"] < 0.25 for l in L) >= 0.25 * len(L) \
                and sum(l.get("x2", 1) < 0.6 for l in L) >= 0.25 * len(L):
            multi.add(p["page"] - 1)
    def col(ref):
        return round(xs[ref][1] * 4) if ys[ref][0] in multi else 0
    placed = []                                        # drop a mark that would overlap the one above it
    for ref, m in sorted(best.items(), key=lambda kv: (ys[kv[0]][0], col(kv[0]), ys[kv[0]][1])):
        i, y = ys[ref]; y = min(max(float(y), 0.02), 0.98)
        m = {**m, "_col": col(ref), "_x": min(MARK_X, xs[ref][1] + 0.03) if i in multi else None}
        if placed and placed[-1][0] == i and placed[-1][2].get("_col") == m["_col"] and \
                y - placed[-1][1] < (0.012 if m["type"] != placed[-1][2]["type"] else 0.027):
            pm = placed[-1][2]
            if m["type"] != "tick" and pm["type"] == "tick": placed[-1] = (i, placed[-1][1], {**m, "label": m.get("label") or pm.get("label")})
            continue
        placed.append((i, y, m))
    for i, y, m in placed:
        lab = short_label(m.get("label"))
        fr = re.fullmatch(r"(\d+(?:\.\d+)?)/(\d+(?:\.\d+)?)", lab or "")
        if fr and m["type"] == "tick" and float(fr.group(1)) < float(fr.group(2)):
            lab = f"{fr.group(2)}/{fr.group(2)}"   # a ticked MCQ earns its full marks (19 Dec: "1/2" on a right 2-mark MCQ)
        if m["type"] != "tick":   # the model keeps writing a stray "(d)" after a wrong MCQ; the cut note names the key
            lab = re.sub(r"\s*\((?:Key\s*)?[a-dA-D]\)$|\s*\((?:Key\s*)?(?:i{1,3}|iv)\)$", "", lab)
        if lab: m = {**m, "label": lab}
        bx = m.get("_x") or MARK_X
        a = {"k": "tick" if m["type"] == "tick" else "cross", "x": bx if len(lab) <= 7 or m.get("_x") else MARK_X - 0.012 * (len(lab) - 7), "y": y}
        if a["k"] == "cross": a["sz"] = 0.7
        if m.get("label"): a["t"] = m["label"]
        ann[i].append(a)
    for c in res.get("circles") or []:
        if c["ref"] not in ys: continue
        i, y = ys[c["ref"]]
        ann[i].append({"k": "circle", "x": 0.8, "y": max(0.04, y), "t": str(c["t"])})
    n = 0
    for c in res.get("cuts") or []:
        if c["ref"] not in ys: continue
        i, y = ys[c["ref"]]; n += 1
        ann[i] += [{"k": "tag", "x": 0.03, "y": y, "t": str(c["cut"])},
                   {"k": "marker", "x": 0.12, "y": y, "n": n, "sev": c["sev"]},
                   {"k": "comment", "y": y, "n": n, "sev": c["sev"], "t": c["comment"]}]
    for pg in res.get("not_evaluated_pages") or []:
        i = int(pg) - 1
        if 0 <= i < len(ann):
            n += 1
            ann[i] += [{"k": "cross", "x": 0.5, "y": 0.45, "sz": 2.2, "t": "Not evaluated"},
                       {"k": "comment", "y": 0.45, "n": n, "sev": "wrong", "t": "This page does not belong to this test and is not evaluated."}]
    return {"src": upright_pdf, "out": out_pdf, "student": meta["student"], "exam": f"{meta['batch']} - {meta['title']}",
            "subject": meta["title"], "date": meta["date"], "sheetId": meta["sheet"],
            "total": int(res["total"]), "max": meta["marks"], "pages": ann,
            "questions": [{k: q[k] for k in ("id", "topic", "max", "scored", "pages", "correct", "lost", "prescribed")} for q in res["questions"]],
            "roadmap": res["roadmap"], "strengths": res["strengths"], "directive": res["directive"]}
