"""One-off test: read pages Google has already read with Claude models and compare (28 Dec 2026).
Uploads nothing and marks nothing. The log shows numbers only; the pages and readings go to the usual mailbox."""
import concurrent.futures as cf, difflib, io, json, os, re, smtplib, sys, time, zipfile
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from PIL import Image
import transcribe as T

HERE = Path(__file__).resolve().parent
MODELS = sys.argv[1].split(","); N = int(sys.argv[2])
words = lambda t: re.findall(r"[a-z0-9]+", t.lower())
figs = lambda t: {n.replace(",", "") for n in re.findall(r"\d[\d,]{2,}", t)}

picks = []                                        # one page per sheet, newest sheets first, different positions
dirs = sorted((d for d in (HERE / "work").iterdir() if d.name.isdigit() and (d / "transcript_v5.json").exists()
               and (d / "student.pdf").exists()), key=lambda d: -int(d.name))
for i, d in enumerate(dirs):
    pages = [p for p in json.load(open(d / "transcript_v5.json"))["pages"] if len(p["lines"]) >= 10 and p.get("reader", "google") == "google"]
    if pages and len(picks) < N:
        picks.append((d, pages[(i * 5) % len(pages)]))

def one(d, p, model):
    im = Image.open(T.render(str(d / "student.pdf"))[p["page"] - 1])
    if p["rotation"]: im = im.rotate(-p["rotation"], expand=True)
    t = time.time(); model, _, eff = model.partition(":")
    res, usd = T._ask_claude(im, model=model, effort=eff or "low")
    return im, res, usd, time.time() - t

z = io.BytesIO(); rows = {m: [] for m in MODELS}
with cf.ThreadPoolExecutor(6) as ex, zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
    jobs = {(k, m): ex.submit(one, d, p, m) for k, (d, p) in enumerate(picks) for m in MODELS}
    for (k, m), j in jobs.items():
        d, p = picks[k]; g = p["lines"]; gt = " ".join(l["text"] for l in g)
        try:
            im, res, usd, sec = j.result()
        except Exception as e:
            print(f"page {k} {m}: {type(e).__name__} {str(e)[:160]}"); continue
        c = [{**T._pos(l), "text": T._txt(l)} for l in res["lines"]]; ct = " ".join(l["text"] for l in c)
        sim = difflib.SequenceMatcher(None, words(gt), words(ct), autojunk=False).ratio()
        dy = []
        for l in g:
            b = max(c, key=lambda x: difflib.SequenceMatcher(None, l["text"], x["text"]).ratio(), default=None)
            if b and difflib.SequenceMatcher(None, l["text"], b["text"]).ratio() > 0.8: dy.append(abs(l["y"] - b["y"]))
        dy.sort(); fg, fc = figs(gt), figs(ct)
        rows[m].append((sim, usd, sec, len(fg & fc), len(fg | fc), dy[len(dy) // 2] if dy else 1))
        print(f"page {k} {m}: words {sim:.2f} figures {len(fg & fc)}/{len(fg | fc)} lines {len(g)}/{len(c)} "
              f"dy {rows[m][-1][5]:.3f} rot {res.get('rotation')} {res.get('legibility')} ${usd:.4f} {sec:.0f}s")
        if m == MODELS[0]:
            b = io.BytesIO(); im.convert("L").save(b, "JPEG", quality=80); zf.writestr(f"{k:02d}.jpg", b.getvalue())
            zf.writestr(f"{k:02d}_google.txt", "\n".join(f"{l['y']:.3f} {l['text']}" for l in g))
        zf.writestr(f"{k:02d}_{m.replace(':', '_')}.txt", "\n".join(f"{l['y']:.3f} {l['text']}" for l in c))
for m, r in rows.items():
    if r: print(f"ALL {m}: words {sum(x[0] for x in r)/len(r):.3f} figures {sum(x[3] for x in r)}/{sum(x[4] for x in r)} "
                f"dy {sum(x[5] for x in r)/len(r):.3f} ${sum(x[1] for x in r)/len(r):.4f}/page {sum(x[2] for x in r)/len(r):.0f}s pages {len(r)}")
msg = MIMEMultipart(); user = "kunalahuja392@gmail.com"
msg["Subject"], msg["From"], msg["To"] = "Chartered Studies checker: reader comparison (test, nothing uploaded)", user, user
msg.attach(MIMEText("Pages Google already read, read again by Claude, to compare the two. Nothing was marked or uploaded.", "plain"))
a = MIMEApplication(z.getvalue(), _subtype="zip"); a.add_header("Content-Disposition", "attachment", filename="reader-comparison.zip"); msg.attach(a)
with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=120) as s:
    s.login(user, os.environ["SMTP_PASS"]); s.sendmail(user, [user], msg.as_string())
