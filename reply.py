"""Query replies on the Chartered Studies portal. `python reply.py dump <n>` saves the query page's forms to work/query_<n>.html.
`python reply.py post replies.json` posts each {"id": n, "text": ..., "status": ...} (only replies Kunal approved)."""
import json, os, re, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
if sys.argv[1] == "export":          # export <name part>: copy matching checked PDFs from the run cache to the artifact
    import shutil
    (HERE / "work" / "export").mkdir(parents=True, exist_ok=True)
    for f in (HERE / "output").glob("*.pdf"):
        if sys.argv[2].upper() in f.name.upper():
            shutil.copy(f, HERE / "work" / "export" / f.name); print("EXPORT", f.name)
    sys.exit(0)
if sys.argv[1] == "show":            # show <sheet ids>: marking summary of checked sheets, read from the run cache
    for sid in sys.argv[2].split(","):
        f = HERE / "work" / sid / "marking.json"
        if not f.exists(): print("SHOW", sid, "no marking"); continue
        d = json.loads(f.read_text()); print("SHOW", sid, "TOTAL", d["total"])
        for q in d["questions"]:
            print("SHOW", sid, q["id"], q["scored"], "/", q["max"], q.get("pages"), "|", " ; ".join(q["lost"])[:400])
        print("SHOW", sid, "FEEDBACK", d.get("feedback", "")[:500])
    print("PDFS", sorted(x.name for x in (HERE / "output").glob("*.pdf"))[-0:] if (HERE / "output").exists() else None)
    sys.exit(0)
import portal
p = portal.Portal(os.environ["PORTAL_EMAIL"], os.environ["PORTAL_PASSWORD"]); p.login()
(HERE / "work").mkdir(exist_ok=True)
if sys.argv[1] == "list":           # every query list page (all / open / in progress / closed), as text rows
    menu = p._get("/admin/queries/open").text
    for href in sorted(set(re.findall(r'href="(https?://[^"]*/admin/queries/[a-z_/-]+)"', menu))):
        path = re.sub(r"^https?://[^/]+", "", href)
        if "/view/" in path: continue
        for page in range(1, 6):
            h = p._get(path + (f"?page={page}" if page > 1 else "")).text
            body = h.split("<tbody", 1)[-1] if "<tbody" in h else ""
            rows = [" ".join(re.sub(r"<[^>]+>", " ", tr).split()) for tr in re.findall(r"(?s)<tr.*?</tr>", body)]
            if not rows:
                if page == 1:
                    try:
                        j = p.s.get(portal.BASE + path, params={"draw": 1, "start": 0, "length": 500},
                                    headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}, timeout=60).json()
                        rows = [" | ".join(str(v)[:60] for v in (r.values() if isinstance(r, dict) else r)) for r in j.get("data", [])]
                    except Exception as e:
                        rows = [f"(no rows: {e})"]
                for r in rows: print("LIST", path, r[:220])
                break
            for r in rows: print("LIST", path, r[:220])
            if "page=" + str(page + 1) not in h: break
    sys.exit(0)
if sys.argv[1] == "dump":
    for n in sys.argv[2].split(","):
        html = p._get(f"/admin/queries/view/{n}").text
        forms = re.findall(r"(?s)<form.*?</form>", html)
        (HERE / "work" / f"query_{n}.html").write_text(" ".join(re.sub(r"<[^>]+>", " ", html.split("Back", 1)[-1]).split())[:6000] + "\n\n" + "\n\n".join(forms))
        print(n, len(forms), "forms")
        print("TEXT", n, " ".join(re.sub(r"<[^>]+>", " ", html.split("Back", 1)[-1]).split())[:2500])   # readable in the log too
        i = html.find("View Paper Details")
        m = re.search(r'(?s)<a[^>]*href="([^"]+)"[^>]*>(?:\s*<[^>]+>)*\s*View Paper Details', html)
        print("PAPER", n, m.group(1) if m else None)
        if m:
            ph = p._get(re.sub(r"^https?://[^/]+", "", m.group(1))).text
            print("PAPERTEXT", n, " ".join(re.sub(r"<[^>]+>", " ", ph.split("Back", 1)[-1]).split())[:1500])
            print("PAPERLINKS", n, re.findall(r'href="([^"]*download[^"]*)"', ph)[:6])
            if len(sys.argv) > 3 and sys.argv[3]:                  # dump <n> key "<search words>": print matching key text
                import fitz
                for link in re.findall(r'href="([^"]*solutionsheet/download[^"]*)"', ph)[:1]:
                    pdf = fitz.open(stream=p._get(re.sub(r"^https?://[^/]+", "", link)).content, filetype="pdf")
                    txt = " ".join(pg.get_text() for pg in pdf)
                    for w in sys.argv[3].split("|"):
                        for mm in list(re.finditer(re.escape(w), txt, re.I))[:3]:
                            print("KEY", n, w, "::", " ".join(txt[max(0, mm.start() - 1200):mm.start() + 1200].split()))
elif sys.argv[1] == "fetch":          # fetch q9847,k9847,s33245: question paper / answer key / student sheet PDFs into work/export
    (HERE / "work" / "export").mkdir(parents=True, exist_ok=True)
    kinds = {"q": "questionpaper", "k": "solutionsheet", "s": "studentsheet"}
    for item in sys.argv[2].split(","):
        item = item.strip(); kind, num = kinds[item[0]], item[1:]
        r = p._get(f"/admin/helper/{kind}/download/{num}")
        (HERE / "work" / "export" / f"{item}.pdf").write_bytes(r.content); print("FETCH", item, len(r.content))
elif sys.argv[1] == "post":
    for r in json.loads((HERE / sys.argv[2]).read_text()):
        n = str(r["id"]); page = p._get(f"/admin/queries/view/{n}").text
        if 'name="status"' not in page:
            print(n, "no reply form (query already closed) - skipped"); continue
        def cur_status(html):
            if 'name="status"' not in html: return "Close"        # a closed query has no reply form
            m = re.search(r'(?s)<select[^>]*name="status".*?</select>', html)
            m = m and re.search(r'value="(\w+)"\s+selected', m.group(0))
            return m.group(1) if m else "?"
        if r["text"][:60] in " ".join(re.sub(r"<[^>]+>", " ", page).replace("&#039;", "'").replace("&amp;", "&").split()):
            if not r.get("status") or cur_status(page) == r["status"]:
                print(n, "already replied - skipped", cur_status(page)); continue
            tok = re.search(r'name="_token"[^>]*value="([^"]+)"', page).group(1)
            for conv in ("", "Closing this query. Thank you."):          # status-only change
                p.s.post(portal.BASE + "/admin/queries/reaply", timeout=120,
                         data={"_token": tok, "conversation": conv, "ticket_id": n, "status": r["status"]},
                         files={"file": ("", b"", "application/octet-stream")})
                page = p._get(f"/admin/queries/view/{n}").text
                if cur_status(page) == r["status"]: break
                tok = re.search(r'name="_token"[^>]*value="([^"]+)"', page).group(1)
            print(n, "already replied; status now", cur_status(page)); continue
        tok = re.search(r'name="_token"[^>]*value="([^"]+)"', page).group(1)
        st = re.search(r'(?s)<select[^>]*name="status".*?selected="selected"', page)
        status = r.get("status") or (re.findall(r'value="(\w+)"', st.group(0))[-1] if st else "Open")
        fpath = HERE / r["file"] if r.get("file") else None      # e.g. the corrected checked sheet
        files = {"file": (fpath.name, fpath.read_bytes(), "application/pdf")} if fpath else \
                {"file": ("", b"", "application/octet-stream")}
        res = p.s.post(portal.BASE + "/admin/queries/reaply", timeout=180,
                       data={"_token": tok, "conversation": r["text"], "ticket_id": n, "status": status}, files=files)
        after = p._get(f"/admin/queries/view/{n}").text
        ok = r["text"][:60] in " ".join(re.sub(r"<[^>]+>", " ", after).replace("&#039;", "'").replace("&amp;", "&").split())
        (HERE / "work" / f"reply_{n}.html").write_text(res.text[-5000:])
        print(n, "HTTP", res.status_code, "status", cur_status(after), "POSTED" if ok else "NOT FOUND ON PAGE AFTER POST")
elif sys.argv[1] == "reupload":       # reupload <json in private bundle>: [{"id": sheet id, "file": pdf, "score": n, "feedback": text}] - corrected sheets Kunal approved
    for r in json.loads((HERE / sys.argv[2]).read_text()):
        sid = int(r["id"])
        row = next((x for x in p.my_checkings() if int(x["id"]) == sid), None)
        print("BEFORE", sid, row and row.get("status"))
        page = p._get(f"/admin/checker/upload/solutions/{sid}").text
        if 'paper_transaction_id' not in page:
            (HERE / "work" / f"upload_{sid}.html").write_text(page[-8000:])
            print(sid, "NO UPLOAD FORM - portal does not allow re-upload of this sheet; page saved"); continue
        ok = p.upload(sid, str(HERE / r["file"]), r["score"], r["feedback"])
        row = next((x for x in p.my_checkings() if int(x["id"]) == sid), None)
        print(sid, "UPLOADED" if ok else "UPLOAD NOT CONFIRMED", "status", row and row.get("status"), "score", row and row.get("score"))
