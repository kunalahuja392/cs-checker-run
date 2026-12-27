"""Step 1 - Gemini reads each page exactly as written (no judging) and returns lines with positions.
Also fixes sideways / upside-down pages and builds an upright copy of the sheet for the checked PDF."""
import base64, io, json, os, re, time, subprocess, tempfile, glob, logging
import requests
from PIL import Image

log = logging.getLogger("transcribe")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.1-flash-lite")
# USD per 1M tokens (input, output) - update if Google changes prices
GEMINI_PRICE = {"gemini-3.1-flash-lite": (0.25, 1.50), "gemini-3.8-flash": (1.50, 7.50), "gemini-3.7-flash": (1.50, 7.50)}
URL = "https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
MAX_SIDE = int(os.environ.get("PAGE_MAX_SIDE", "1100"))

PROMPT = """You are an exact transcriber of a handwritten Indian CA exam answer-sheet page.
Do NOT evaluate, correct, summarise, complete or improve anything. Copy what is written.
Return ONLY JSON:
{"rotation": 0, "blank": false, "legibility": "good", "lines": [{"box_2d": [112, 80, 131, 710], "text": "..."}], "notes": ""}
- rotation: degrees CLOCKWISE needed to make the writing upright (0, 90, 180, 270).
- lines: one entry per written line, top to bottom. box_2d = [ymin, xmin, ymax, xmax] of that line's writing on the
  UPRIGHT page, each normalised to 0-1000 (0 = top/left edge, 1000 = bottom/right edge of the whole image).
  Measure every line's box from the image itself - lines near the bottom of the page must get values near 1000.
  Every line MUST have both "box_2d" and its "text".
  A table row (e.g. a ledger or journal line with amounts) is ONE line; include its amounts.
- Copy words, numbers, amounts, section numbers and spellings EXACTLY (keep mistakes). Unreadable -> [?]. Struck out -> ~~text~~.
- Keep question labels exactly ("Q1 (a)", "Ans 2", "MCQ 3 - (b)"). Tables: one line per row, cells separated by " | ".
- legibility: good | fair | poor. notes: e.g. "bottom cut off", "different test", "blurred"."""

PROMPT_OLD = """You are an exact transcriber of a handwritten Indian CA exam answer-sheet page.
Do NOT evaluate, correct, summarise, complete or improve anything. Copy what is written.
Return ONLY JSON:
{"rotation": 0, "blank": false, "legibility": "good", "lines": [{"y": 0.12, "x": 0.08, "x2": 0.71, "text": "..."}], "notes": ""}
- rotation: degrees CLOCKWISE needed to make the writing upright (0, 90, 180, 270).
- lines: one entry per written line, top to bottom, positions as FRACTIONS between 0 and 1 of the UPRIGHT page
  (y = vertical middle of the line, x = where the writing starts, x2 = where the writing ends). Every line needs its text.
  A table row (e.g. a ledger or journal line with amounts) is ONE line; include its amounts.
- Copy words, numbers, amounts, section numbers and spellings EXACTLY (keep mistakes). Unreadable -> [?]. Struck out -> ~~text~~.
- Keep question labels exactly ("Q1 (a)", "Ans 2", "MCQ 3 - (b)"). Tables: one line per row, cells separated by " | ".
- legibility: good | fair | poor. notes: e.g. "bottom cut off", "different test", "blurred"."""


def render(pdf, dpi=110):
    out = tempfile.mkdtemp()
    try:
        import fitz  # pymupdf
        doc = fitz.open(pdf)
        paths = []
        for i, p in enumerate(doc):
            pix = p.get_pixmap(dpi=dpi)
            fp = os.path.join(out, f"p-{i+1:02d}.png"); pix.save(fp); paths.append(fp)
        return paths
    except ImportError:
        subprocess.run(["pdftoppm", "-r", str(dpi), "-png", pdf, os.path.join(out, "p")], check=True)
        return sorted(glob.glob(os.path.join(out, "p-*.png")))


def _ink(img):
    """fraction of pixels clearly darker than the paper - near 0 means a blank page. Relative to the page's own
    paper tone, so faint pencil counts (20 Dec, CS33139: 5 pencil pages with the GST MCQs, ITC and a house
    property answer were taken as blank because pencil never got below the old fixed 110 grey level)."""
    g = img.convert("L"); g.thumbnail((600, 600))
    px = sorted(g.getdata())
    paper = px[len(px) // 2]
    return sum(1 for v in px if v < paper - 45) / max(1, len(px))


def _pos(l):
    """Line position from Gemini's native box_2d (0-1000, far more accurate) or the older y/x/x2 fields."""
    b = l.get("box_2d") or l.get("box") or l.get("bbox") or l.get("bounding_box")
    if isinstance(b, list) and len(b) == 4:
        try:
            y0, x0, y1, x1 = (float(v) for v in b)
            return {"y": round((y0 + y1) / 2000, 3), "x": round(x0 / 1000, 3), "x2": round(x1 / 1000, 3)}
        except (TypeError, ValueError):
            pass
    return {"y": round(float(l.get("y", 0) or 0), 3), "x": round(float(l.get("x", 0) or 0), 3),
            "x2": round(float(l.get("x2") or 0.85), 3)}


def _txt(l):
    return str(l.get("text") or l.get("label") or l.get("line") or "")


def _bad(res):
    """True when Gemini returned lines without text or position (seen once in six pages with box_2d)."""
    ls = res.get("lines") or []
    if not ls: return False
    poor = sum(1 for l in ls if not _txt(l).strip() or _pos(l)["y"] <= 0)
    return poor / len(ls) > 0.3


_LINES = lambda pos: {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {**pos, "text": {"type": "STRING"}},
                                                  "required": [*pos.keys(), "text"]}}
SCHEMA = {"type": "OBJECT", "properties": {
    "rotation": {"type": "INTEGER"}, "blank": {"type": "BOOLEAN"}, "legibility": {"type": "STRING"}, "notes": {"type": "STRING"},
    "lines": _LINES({"box_2d": {"type": "ARRAY", "items": {"type": "INTEGER"}}})}, "required": ["rotation", "lines"]}
SCHEMA_OLD = {"type": "OBJECT", "properties": {
    "rotation": {"type": "INTEGER"}, "blank": {"type": "BOOLEAN"}, "legibility": {"type": "STRING"}, "notes": {"type": "STRING"},
    "lines": _LINES({"y": {"type": "NUMBER"}, "x": {"type": "NUMBER"}, "x2": {"type": "NUMBER"}})}, "required": ["rotation", "lines"]}


def _failed(res, im):
    """A read to redo: lines without text/position, a broken reply, or no lines on a page that has writing."""
    return (_bad(res) or "transcription failed" in str(res.get("notes") or "")
            or (not res.get("lines") and _ink(im) > 0.002))


def _read_halves(im, key, pin, pout):
    """Read a page that fails as a whole (output cut off / broken JSON) as two overlapping halves and join them,
    mapping each half's 0-1 positions back onto the full page. Returns (result or None, cost)."""
    w, h = im.size; cost = 0.0; lines = []; leg = "good"
    for top, bot in ((0.0, 0.56), (0.44, 1.0)):
        part = im.crop((0, int(top * h), w, int(bot * h)))
        r, ti, to = _gemini(part, key)
        cost += ti * pin / 1e6 + to * pout / 1e6
        if _failed(r, part) or not r.get("lines"):
            return None, cost
        if r.get("legibility") and r["legibility"] != "good": leg = r["legibility"]
        for l in r["lines"]:
            p = _pos(l); y = top + p["y"] * (bot - top)
            if (top == 0.0 and y > 0.5) or (top > 0 and y <= 0.5): continue      # overlap: each line kept once
            lines.append({"box_2d": [int(1000 * (y - 0.005)), int(1000 * p["x"]), int(1000 * (y + 0.005)), int(1000 * p["x2"])],
                          "text": _txt(l)})
    log.info("page read in two halves: %d lines", len(lines))
    return {"rotation": 0, "blank": False, "legibility": leg, "notes": "read in two halves", "lines": lines}, cost


OMR_PROMPT = """This page is an OMR (bubble) answer sheet. Look only at the ANSWERS grid.
For EVERY question number printed in the grid, report which option bubble (A, B, C or D) the candidate has darkened /
filled in (a filled or shaded circle, not an empty one with a printed letter). If none is filled write "-". If more than
one is filled write them joined by commas, e.g. "A,C". Also give box_2d [ymin, xmin, ymax, xmax] (0-1000 of the page)
of that question's row of bubbles. Report every question in the grid, in order."""
OMR_SCHEMA = {"type": "OBJECT", "properties": {"answers": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
    "q": {"type": "INTEGER"}, "opt": {"type": "STRING"}, "box_2d": {"type": "ARRAY", "items": {"type": "INTEGER"}}},
    "required": ["q", "opt", "box_2d"]}}}, "required": ["answers"]}


def _is_omr(res):
    t = " ".join(_txt(l) for l in res.get("lines") or []).upper()
    return "OMR" in t and "ANSWER" in t


def _read_omr(im, key=None, pin=0, pout=0):
    """Darkened bubbles of an OMR page, read in code (omr.py). None if the grid is not found -> sheet held."""
    import omr
    res = omr.read(im)
    if not res:
        log.warning("OMR grid not found - page held for a hand check")
        return None, 0.0
    lines = [{"box_2d": [int(1000 * a["y"]) - 6, int(1000 * a["x"]), int(1000 * a["y"]) + 6, int(1000 * a["x2"])],
              "text": f"Q{a['q']}: " + ("not marked" if a["opt"] == "-" else "(" + a["opt"].lower() + ")")
                      + (" [faint mark]" if a["unclear"] else "")} for a in res]
    log.info("OMR page: %d answers read from the bubbles", len(lines))
    return lines, 0.0


class GeminiDailyLimit(RuntimeError):
    """Google's per-day request limit for this key is used up (resets at midnight Pacific = 13:30 IST in winter)."""


def _why(r):
    """(reason in words, True if a per-day limit, seconds Google asks to wait) from an error reply."""
    try:
        e = r.json().get("error", {})
    except ValueError:
        return f"error {r.status_code}", False, 0
    quotas, delay = [], 0
    for d in e.get("details") or []:
        for v in d.get("violations") or []:
            quotas.append(f"{v.get('quotaId') or v.get('quotaMetric') or 'quota'} limit {v.get('quotaValue', '?')}")
        m = re.match(r"(\d+(?:\.\d+)?)s$", str(d.get("retryDelay") or ""))
        if m: delay = float(m.group(1))
    msg = f"error {r.status_code} {e.get('status', '')}: " + ("; ".join(quotas) or str(e.get("message", ""))[:200])
    return msg, any("PerDay" in q for q in quotas), delay


def _gemini(img, key, prompt=None, schema=None, color=False, side=None):
    im = img.convert("RGB" if color else "L")
    im.thumbnail((side or MAX_SIDE,) * 2)
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=80)
    body = {"contents": [{"parts": [{"text": prompt or PROMPT},
                                    {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode()}}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "maxOutputTokens": 32768,
                                 "responseSchema": schema or (SCHEMA_OLD if prompt is PROMPT_OLD else SCHEMA)}}
    wait = 10; bad_json = 0; net = 0; last = ""
    for _ in range(8):
        try:        # key in a header, not the address: network errors print the address into the log and the email
            r = requests.post(URL.format(m=GEMINI_MODEL), headers={"x-goog-api-key": key}, json=body, timeout=180)
        except (requests.Timeout, requests.ConnectionError) as e:   # one slow page must not lose the whole sheet
            net += 1; last = f"no answer from Google ({type(e).__name__})"
            log.warning("Gemini: %s - try %d", last, net)
            if net >= 3: break
            time.sleep(wait); continue
        if r.status_code == 200:
            j = r.json()
            txt = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"])
            txt = re.sub(r"^```(?:json)?|```$", "", txt.strip()).strip()
            u = j.get("usageMetadata", {})
            try:
                return json.loads(txt), u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0)
            except json.JSONDecodeError as e:          # broken JSON: ask again (counts tokens as zero for the failed try)
                bad_json += 1
                log.warning("Gemini returned broken JSON (%s) - try %d", e, bad_json)
                if bad_json >= 3:
                    return {"lines": [], "legibility": "poor", "notes": "transcription failed (broken JSON)"}, 0, 0
                continue
        if r.status_code in (429, 500, 502, 503, 504):
            last, daily, delay = _why(r)
            log.warning("Gemini: %s", last)
            if daily:                                  # waiting minutes cannot help - only the daily reset or a higher limit
                raise GeminiDailyLimit(last)
            time.sleep(min(max(wait, delay), 120)); wait = min(wait * 2, 120); continue
        raise RuntimeError(f"Gemini error {r.status_code}: {r.text[:300]}")
    raise RuntimeError(f"Gemini kept failing: {last}")


def transcribe(pdf, workdir):
    """Returns (pages, upright_pdf_path, cost_usd). pages = [{page, rotation, legibility, notes, lines:[{n,y,x,text}]}]"""
    key = os.environ["GEMINI_API_KEY"]
    cache = os.path.join(workdir, "transcript_v5.json")
    if os.path.exists(cache):
        d = json.load(open(cache))
        stale_omr = any(("OMR" in " ".join(l["text"] for l in p["lines"]).upper() or " omr" in (p.get("notes") or ""))
                        and "omr-cv" not in (p.get("notes") or "") for p in d["pages"])
        if any(p.get("blank") and not p["lines"] for p in d["pages"]):
            ims = render(pdf)
            if any(p.get("blank") and not p["lines"] and k < len(ims) and _ink(Image.open(ims[k])) >= 0.0015
                   for k, p in enumerate(d["pages"])):
                stale_omr = True              # a page cached as blank has writing by the new measure: re-read all
        _mcq = lambda L: sum(1 for l in L if re.search(r"(?i)\((i{1,3}|iv|[a-d])\)|\boption\b", l["text"])) >= max(4, 0.3 * len(L))
        stale_omr = stale_omr or any(_mcq(p["lines"]) and "mcq-hi" not in (p.get("notes") or "") for p in d["pages"])
        if not stale_omr and not any(_bad({"lines": p["lines"]}) or "transcription failed" in (p.get("notes") or "") for p in d["pages"]):
            return normalize(d["pages"]), d["upright"], 0.0
        log.warning("cached transcript has an unreadable page - reading the sheet again")
    pin, pout = GEMINI_PRICE.get(GEMINI_MODEL, (0.25, 1.5))
    pages, images, cost = [], [], 0.0
    # pages already read are kept, so a sheet that stops half way continues there instead of paying for every page again
    part = os.path.join(workdir, "pages_done.json")
    try:
        saved = json.load(open(part))
        kept, cost = {p["page"]: p for p in saved["pages"]}, saved["cost"]
    except (OSError, ValueError, KeyError):
        kept = {}
    for i, fp in enumerate(render(pdf)):
        im = Image.open(fp)
        if i + 1 in kept:
            pg = kept[i + 1]
            images.append((im.rotate(-pg["rotation"], expand=True) if pg["rotation"] else im).convert("RGB")); pages.append(pg)
            continue
        if _ink(im) < 0.0015:  # only a truly empty page is skipped (ruled lines and page numbers stay under this)
            images.append(im.convert("RGB"))
            pages.append({"page": i + 1, "rotation": 0, "legibility": "good", "blank": True, "notes": "blank", "lines": []})
            continue
        res, ti, to = _gemini(im, key)
        cost += ti * pin / 1e6 + to * pout / 1e6
        rot = int(res.get("rotation") or 0) % 360
        if rot:  # make it upright and read again so positions match the upright page
            im = im.rotate(-rot, expand=True)
            res, ti, to = _gemini(im, key)
            cost += ti * pin / 1e6 + to * pout / 1e6
        images.append(im.convert("RGB"))
        if _failed(res, im):   # empty / broken page: ask again, then the older format, then two halves
            for prompt in (PROMPT, PROMPT_OLD):
                log.warning("page %d came back with empty lines - reading again", i + 1)
                res2, ti, to = _gemini(im, key, prompt)
                cost += ti * pin / 1e6 + to * pout / 1e6
                if not _failed(res2, im):
                    res = res2; break
            else:
                res2, c2 = _read_halves(im, key, pin, pout)     # very dense page: read top and bottom halves separately
                cost += c2
                if res2 is not None:
                    res = res2
                else:
                    res = {**res, "legibility": "poor", "notes": (res.get("notes") or "") + " transcription failed"}
        if _is_omr(res):
            omr, c3 = _read_omr(im, key, pin, pout)
            cost += c3
            if omr:
                res = {**res, "lines": omr, "notes": (res.get("notes") or "") + " omr-cv"}
            else:
                res = {**res, "legibility": "poor", "notes": (res.get("notes") or "") + " omr transcription failed"}
        lines = [{"n": k + 1, **_pos(l), "text": _txt(l)} for k, l in enumerate(res.get("lines") or [])]
        pages.append({"page": i + 1, "rotation": rot, "legibility": res.get("legibility", ""), "blank": res.get("blank", False),
                      "notes": res.get("notes", ""), "lines": lines})
        log.info("page %d read: %d lines, %s", i + 1, len(lines), res.get("legibility"))
        good = [p for p in pages if "transcription failed" not in (p.get("notes") or "")]
        with open(part + ".tmp", "w") as f:
            json.dump({"pages": good, "cost": cost}, f)
        os.replace(part + ".tmp", part)
    imgdir = os.path.join(workdir, "pages"); os.makedirs(imgdir, exist_ok=True)
    for k, im in enumerate(images):
        side = int(os.environ.get("CLAUDE_IMG_SIDE", "1000"))
        L = pages[k]["lines"] if k < len(pages) else []
        if sum(1 for l in L if re.search(r"(?i)\((i{1,3}|iv|[a-d])\)|\boption\b", l["text"])) >= max(4, 0.3 * len(L)):
            side = 1800                      # MCQ answer page: roman numerals must be legible to the marker
            pages[k]["notes"] = (pages[k].get("notes") or "") + " mcq-hi"
        g = im.convert("L"); g.thumbnail((side, side))
        g.save(os.path.join(imgdir, f"p-{k+1:02d}.jpg"), "JPEG", quality=70)
    upright = os.path.join(workdir, "src_upright.pdf")
    small = [im.copy() for im in images]
    for im in small:
        im.thumbnail((1250, 1250))
    small[0].save(upright, save_all=True, append_images=small[1:], resolution=100, quality=60)
    normalize(pages)
    json.dump({"pages": pages, "upright": upright}, open(cache, "w"), indent=1)
    if os.path.exists(part): os.remove(part)
    return pages, upright, cost


def normalize(pages):
    """Gemini sometimes gives positions on a 0-1000 scale (or pixels) instead of 0-1, even for just one field
    on one page - bring every field of every page to 0-1 separately."""
    for p in pages:
        for k in ("y", "x", "x2"):
            vals = [float(l[k]) for l in p["lines"] if k in l]
            top = max(vals) if vals else 0
            if top > 1.5:
                scale = 1000.0 if top <= 1000 else top * 1.02
                for l in p["lines"]:
                    if k in l: l[k] = round(min(float(l[k]) / scale, 1.0), 3)
    return pages


def as_text(pages):
    out = []
    for p in pages:
        out.append(f"=== PAGE {p['page']} (legibility {p['legibility']}{', ' + p['notes'] if p['notes'] else ''}) ===")
        for l in p["lines"]:
            out.append(f"P{p['page']}L{l['n']} [y={l['y']:.2f}] {l['text']}")
    return "\n".join(out)
