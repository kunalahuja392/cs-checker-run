#!/usr/bin/env python3
"""Chartered Studies auto-checker (Opus, no rubric). Run every 2 hours (GitHub Actions).

Each run:
  1. collects the Opus marking sent last run -> checks each reply (quality gate + oddity check) -> builds the
     checked PDF (same Chartered Studies format) -> uploads if AUTO_UPLOAD=1 -> logs cost -> emails a summary
  2. new "Not Checked" sheets: download -> Gemini line positions -> ONE Opus request per sheet against the
     official answer key (cached per paper) -> all sent as one half-price batch

  python run.py                     normal run
  python run.py --dry-run           never upload
  python run.py --only 32859,32849  mark these sheets now (no batch) - testing
  python run.py --now               mark new sheets now at full price (urgent)

Never rejects sheets, never answers queries, never changes a query status.
"""
import argparse, csv, datetime as dt, json, logging, os, re, subprocess, time, shutil
START = time.time()
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_env():
    f = HERE / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


load_env()
from portal import Portal                      # noqa: E402
from transcribe import transcribe, as_text, normalize, GeminiDailyLimit, ClaudeNoCredit   # noqa: E402
import mark, omark                             # noqa: E402
from notify import send_summary                # noqa: E402

USD_INR = float(os.environ.get("USD_INR", "88"))
STATE = HERE / "state.json"
TR = "transcript_v5.json"


def tr_path(row):
    """Current transcript, or the older cached one for sheets read before the box_2d change."""
    p = wdir(row) / TR
    return p if p.exists() or not (wdir(row) / "transcript_v4.json").exists() else wdir(row) / "transcript_v4.json"
MAX_TRIES = 3
WAIT_MIN = int(os.environ.get("WAIT_MIN") or 4)    # minutes a run waits for its own batch; the rest is collected by the next run
# (23 Dec: waiting up to 35 min a run used up the 2,000 free GitHub Actions minutes - ~10 min/run x 234 runs)
DONE, ISSUES = [], []
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s",
                    handlers=[logging.StreamHandler(), logging.FileHandler(HERE / "run.log", encoding="utf-8")])
log = logging.getLogger("run")


def fname(title, student):
    clean = lambda s: re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").upper()
    return f"{clean(title)}_{clean(student)}_checked_sheet.pdf"


def wdir(row): return HERE / "work" / str(row["id"])
def kdir(row): return HERE / "keys" / str(row["paper_file_id"])


def load_state():
    return json.load(open(STATE)) if STATE.exists() else {"batches": [], "done": []}


def save_state(s):
    json.dump(s, open(STATE, "w"), indent=1)


def meta_add(row, key, usd):
    f = wdir(row) / "meta.json"
    m = json.load(open(f)) if f.exists() else {"row": row}
    m[key] = m.get(key, 0) + usd
    json.dump(m, open(f, "w"))


def prepare(portal, row):
    wd, kd = wdir(row), kdir(row)
    wd.mkdir(parents=True, exist_ok=True); kd.mkdir(parents=True, exist_ok=True)
    src, qp, key = wd / "student.pdf", kd / "question_paper.pdf", kd / "answer_key.pdf"
    if not src.exists(): portal.student_sheet(row["id"], src)
    if not qp.exists(): portal.question_paper(row["paper_file_id"], qp)
    if not key.exists(): portal.answer_key(row["paper_file_id"], key)
    pages, upright, c_gem = transcribe(str(src), str(wd)); meta_add(row, "gemini_usd", c_gem)
    mat = omark.paper_material(str(qp), str(key), str(kd))
    return pages, mat


def request(row, pages, mat, note=None):
    return omark.params(mat, row["paper_title"], row["marks"], row["id"], row["student"], as_text(pages), pages,
                        str(wdir(row) / "pages"), str(kdir(row) / "decisions.json"), note)


def fix_feedback(fb, total, marks):
    """The feedback must quote the final whole-number score (retries/rounding can leave an older figure)."""
    m = f"{marks:g}"
    fb2 = re.sub(r"\b\d+(?:\.\d+)?\s*/\s*" + re.escape(m) + r"\b", f"{int(total)}/{m}", fb, count=1)
    return fb2 if fb2 != fb or f"{int(total)}/{m}" in fb else f"Total {int(total)}/{m}. " + fb


def build_and_upload(portal, row, res, upload):
    res["feedback"] = fix_feedback(res.get("feedback", ""), res["total"], row["marks"])
    tr = json.load(open(tr_path(row))); normalize(tr["pages"])
    try:                                   # QP + key text travel with the result, for the daily random audit
        mat = json.load(open(kdir(row) / "paper_material.json"))
        res = {**res, "paper": {"title": row["paper_title"], "qp": mat.get("qp", ""), "key": mat.get("key", ""),
                                "mcq_key": mat.get("mcq_key", []), "key_image_pages": len(mat.get("key_images") or [])}}
    except Exception as e:
        log.warning("could not attach paper text: %s", e)
    json.dump(res, open(wdir(row) / "marking.json", "w"), indent=1)
    omark.memory_add(str(kdir(row) / "decisions.json"), res, row["id"])
    out = HERE / "output" / fname(row["paper_title"], row["student"]); out.parent.mkdir(exist_ok=True)
    spec = mark.to_spec(res, tr["pages"], tr["upright"], str(out), {**row, "title": row["paper_title"], "date": dt.date.today().isoformat()})
    json.dump(spec, open(wdir(row) / "spec.json", "w"))
    subprocess.run(["node", str(HERE / "csreport.mjs"), str(wdir(row) / "spec.json")], check=True, cwd=HERE)
    poor = [p["page"] for p in tr["pages"] if p["legibility"] == "poor"]
    uploaded = False
    if res["total"] == 0:      # 0 marks is almost always a wrong file (question paper, blank page): Kunal decides
        ISSUES.append(f"{row['sheet']} {row['student']}: 0/{row['marks']} - probably a wrong file (question paper or blank) - NOT uploaded, held for Kunal")
        poor = poor or ["zero"]
    if upload and not poor:
        uploaded = portal.upload(row["id"], str(out), res["total"], res["feedback"])
    meta = json.load(open(wdir(row) / "meta.json"))
    npages = len([p for p in tr["pages"] if not p.get("blank") and p["page"] not in set(res["not_evaluated_pages"])]) or 1
    g, mk = meta.get("gemini_usd", 0) * USD_INR, meta.get("mark_usd", 0) * USD_INR
    total_rs = g + mk
    cf = HERE / "costs.csv"
    if cf.exists() and "effort" not in cf.read_text().splitlines()[0]:
        cf.rename(HERE / f"costs_old_{dt.datetime.now():%Y%m%d%H%M}.csv")
    with open(cf, "a", newline="") as f:
        w = csv.writer(f)
        if f.tell() == 0:
            w.writerow(["time", "sheet", "student", "paper", "marks", "score", "pages", "gemini_rs", "marking_rs",
                        "total_rs", "rs_per_page", "model", "effort", "tries", "uploaded"])
        w.writerow([dt.datetime.now().isoformat(timespec="minutes"), row["sheet"], row["student"], row["paper_title"], row["marks"],
                    res["total"], npages, round(g, 2), round(mk, 2), round(total_rs, 2), round(total_rs / npages, 2),
                    omark.MODEL, omark.EFFORT, meta.get("tries", 1), uploaded])
    DONE.append({"sheet": row["sheet"], "student": row["student"], "paper": row["paper_title"], "score": res["total"],
                 "marks": row["marks"], "pages": npages, "total_rs": total_rs, "rs_per_page": total_rs / npages, "uploaded": uploaded,
                 "pdf": str(out)})
    if poor:
        ISSUES.append(f"{row['sheet']} {row['student']}: pages {poor} hard to read - checked PDF built but NOT uploaded")
    elif upload and not uploaded:
        ISSUES.append(f"{row['sheet']} {row['student']}: upload not confirmed on the portal - please check")
    log.info("%s %s: %s/%g  Rs %.2f (Rs %.2f/page)  uploaded=%s", row["sheet"], row["student"], res["total"], row["marks"],
             total_rs, total_rs / npages, uploaded)


def readers_html():
    """Pages read today by each reader and what they really cost (from the APIs' own token counts)."""
    try:
        day = json.load(open(HERE / "work" / "readers.json")).get(dt.date.today().isoformat(), {})
    except (OSError, ValueError):
        return ""
    names = {"google": "Google", "claude": "Claude (backup)"}
    bits = [f"{names.get(k, k)} {v['pages']} (₹{v['usd'] * USD_INR:.2f}, ₹{v['usd'] * USD_INR / v['pages']:.2f}/page)"
            for k, v in sorted(day.items(), reverse=True) if v["pages"]]
    return "<p><b>Pages read today:</b> " + "; ".join(bits) + "</p>" if bits else ""


def handle_reply(portal, row, txt, cost, upload, odd_ok=False):
    """Returns True when done, else the fix note."""
    meta_add(row, "mark_usd", cost); meta_add(row, "tries", 1)
    meta = json.load(open(wdir(row) / "meta.json"))
    odd_ok = odd_ok or bool(meta.get("odd_asked"))          # the "not attempted?" re-ask is made only once per sheet
    mark.ROUND_DOWN = True    # always round a .5 total down with a visible note: a re-ask costs a full extra call
    tr = json.load(open(tr_path(row))); normalize(tr["pages"])
    res, errs = omark.parse(txt, row["marks"], tr["pages"], odd_ok=odd_ok) if txt else (None, ["no reply"])
    mark.ROUND_DOWN = False
    if errs:
        note = "; ".join(errs)
        if "check that answer" in note: meta_add(row, "odd_asked", 1)
        return note
    build_and_upload(portal, row, res, upload)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", type=str); ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--now", action="store_true")
    a = ap.parse_args()
    upload = os.environ.get("AUTO_UPLOAD", "0") == "1" and not a.dry_run
    # --only on a sheet already uploaded (Under Audit / Checked) = test re-mark: build + email, never re-upload
    st = load_state()
    p = Portal()
    try:
        p.login()
    except Exception as e:
        send_summary([], [f"Could not sign in to the portal: {e}"], 0, HERE / "costs.csv"); raise

    def collect():
        """Process every finished batch; returns sheets to ask again."""
        resubmit = []
        try:    # sheets already uploaded (e.g. by a run that was cut off before saving) must not be uploaded again
            status = {r["id"]: r["status"] for r in p.my_checkings()}
        except Exception:
            status = {}
        for b in list(st["batches"]):
            results = mark.batch_results(b["id"])
            if results is None:
                log.info("batch %s still running", b["id"]); continue
            for cid, item in b["items"].items():
                row = item["row"]
                if row["id"] in st["done"] or status.get(row["id"], "Not Checked") != "Not Checked":
                    if row["id"] not in st["done"]: st["done"].append(row["id"])
                    log.info("%s already checked on the portal - skipped", row["sheet"]); continue
                try:
                    txt, cost, err = results.get(cid, (None, 0.0, "missing"))
                    r = handle_reply(p, row, txt, cost, upload, odd_ok=item.get("odd", False)) if txt else f"batch error {err}"
                    if r is True:
                        st["done"].append(row["id"]); save_state(st)
                    elif item.get("tries", 0) + 1 < MAX_TRIES:
                        log.warning("%s: reply rejected (%s) - asking again", row["sheet"], r[:300])
                        resubmit.append((row, r, item.get("tries", 0) + 1))
                    else:
                        ISSUES.append(f"{row['sheet']} {row['student']}: failed the quality check {MAX_TRIES} times ({r[:150]}) - held for hand check")
                except Exception as e:
                    log.exception("%s failed: %s", row["sheet"], e); ISSUES.append(f"{row['sheet']} {row['student']}: error - {e}")
            st["batches"].remove(b); save_state(st)
        return resubmit

    def submit(resubmit, extra=(), extra_items=None):
        reqs, items = list(extra), dict(extra_items or {})
        for row, note, tries in resubmit:
            tr = json.load(open(tr_path(row)))
            mat = omark.paper_material(str(kdir(row) / "question_paper.pdf"), str(kdir(row) / "answer_key.pdf"), str(kdir(row)))
            cid = f"s{row['id']}t{tries}"; reqs.append((cid, request(row, normalize(tr["pages"]), mat, note)))
            items[cid] = {"row": row, "tries": tries, "odd": "check that answer" in note or bool(json.load(open(wdir(row) / "meta.json")).get("odd_asked"))}
        if reqs:
            bid = mark.batch_submit(reqs)
            st["batches"].append({"id": bid, "items": items, "sent": dt.datetime.now().isoformat(timespec="minutes")})
            save_state(st)
            log.info("sent %d sheet(s) to Opus as batch %s", len(reqs), bid)
        return len(reqs)

    # ---- 1. collect last run's batches ----
    resubmit = collect()

    # ---- 2. new sheets ----
    pending = {i["row"]["id"] for b in st["batches"] for i in b["items"].values()} | {r[0]["id"] for r in resubmit}
    rows = p.my_checkings()
    only = {int(x) for x in a.only.split(",") if x.strip()} if a.only else set()
    todo = [r for r in rows if r["id"] in only] if only else \
        [r for r in rows if r["status"] == "Not Checked" and r["id"] not in pending and r["id"] not in st["done"]]
    todo.sort(key=lambda r: r["deadline"] or "")
    for r in todo:      # a sheet Kunal had sent back, now uploaded again: forget the first file and what was read from it
        if r["id"] in st.get("sent_back", []) and r["status"] == "Not Checked":
            shutil.rmtree(wdir(r), ignore_errors=True); st["sent_back"].remove(r["id"]); save_state(st)
    reqs, items = [], {}
    held, limit = [], ""
    for row in todo:
        if time.time() - START > 40 * 60:      # leave the rest for the next run (job stops at 62 min)
            log.info("time budget used - %d sheet(s) left for the next run", len(todo) - todo.index(row)); break
        try:
            if only:
                (wdir(row) / "meta.json").unlink(missing_ok=True)
            pages, mat = prepare(p, row)
            if only or a.now:
                note = None
                for attempt in range(MAX_TRIES):
                    txt, cost = mark.mark_now(request(row, pages, mat, note))
                    up = upload and row["status"] == "Not Checked"     # re-marking an uploaded sheet = test only
                    r = handle_reply(p, row, txt, cost, up, odd_ok=bool(note and "check that answer" in note))
                    if r is True:
                        st["done"].append(row["id"]); save_state(st); break
                    note = r; log.warning("%s: reply rejected (%s) - asking again", row["sheet"], r)
                else:
                    ISSUES.append(f"{row['sheet']} {row['student']}: failed the quality check {MAX_TRIES} times ({note[:150]}) - held for hand check")
                continue
            cid = f"s{row['id']}t0"; reqs.append((cid, request(row, pages, mat))); items[cid] = {"row": row, "tries": 0}
        except GeminiDailyLimit as e:          # later sheets still get a turn: they may already be fully read
            log.warning("%s waits: %s", row["sheet"], e); held.append(row["sheet"]); limit = str(e)
        except ClaudeNoCredit as e:
            ISSUES.append(f"The Claude API account is out of credit - top it up to go on; {row['sheet']} and later sheets wait [{e}]"); break
        except Exception as e:
            log.exception("%s failed: %s", row["sheet"], e); ISSUES.append(f"{row['sheet']} {row['student']}: error - {e}")
    if held:
        ISSUES.append(f"Google's daily limit for reading pages is used up - {len(held)} sheet(s) wait and are read "
                      f"automatically after the reset (about 1:30 PM IST): {', '.join(held)} [{limit}]")
    sent = submit(resubmit, reqs, items)
    # ---- 3. wait for this run's batches (GitHub's timer skips slots, so finish the work in the same run) ----
    until = min(time.time() + WAIT_MIN * 60, START + 50 * 60)   # leave time to save, email and commit before the 62-min stop
    try:
        while st["batches"] and time.time() < until:
            time.sleep(60)
            again = collect()
            if again: sent += submit(again)
    except KeyboardInterrupt:
        log.warning("time limit reached while waiting for batches - the next run collects them")
    save_state(st)
    try:
        for label, items in p.attention().items():
            ISSUES.append(f"{label} on the portal ({len(items)}): " + "; ".join(items[:6]) + " - Claude drafts replies in the daily review")
        if getattr(p, "query_details", None):
            (HERE / "work").mkdir(exist_ok=True)
            (HERE / "work" / "queries.txt").write_text("\n\n".join(p.query_details))
    except Exception as e:
        log.warning("portal attention check failed: %s", e)
    for i in ISSUES: log.warning("ISSUE: %s", i)
    send_summary(DONE, ISSUES, len([i for b in st["batches"] for i in b["items"]]), HERE / "costs.csv",
                 extra_html=readers_html())
    log.info("run finished (auto upload %s)", "ON" if upload else "OFF")


if __name__ == "__main__":
    main()
