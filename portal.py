"""Chartered Studies checker portal client - plain HTTP, no browser.

Endpoints were mapped from the live portal on 14 Dec 2026:
  login        GET/POST /admin/login            fields: _token, email, password
  my checkings GET /admin/checkings/mychekings  (X-Requested-With: XMLHttpRequest -> DataTables JSON)
  student pdf  GET /admin/helper/studentsheet/download/<id>
  QP / key     GET /admin/helper/questionpaper/download/<paper_file_id>
               GET /admin/helper/solutionsheet/download/<paper_file_id>
  upload       GET  /admin/checker/upload/solutions/<id>   (form with _token + paper_transaction_id)
               POST /admin/checker/upload/solutions        multipart: _token, paper_transaction_id,
                    paper_title, score, solutions[] (pdf), checker_feedback
The password is read from the environment only (PORTAL_EMAIL / PORTAL_PASSWORD).
This client never rejects sheets, never answers queries and never changes a query status.
"""
import os, re, time, logging
import requests

BASE = "https://testseries.charteredstudies.in"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
log = logging.getLogger("portal")


class LoginError(RuntimeError):
    pass


def _token(html):
    m = re.search(r'name="_token"\s+value="([^"]+)"', html) or re.search(r'<meta name="csrf-token" content="([^"]+)"', html)
    return m.group(1) if m else None


class Portal:
    def __init__(self, email=None, password=None):
        self.email = email or os.environ.get("PORTAL_EMAIL", "")
        self.password = password or os.environ.get("PORTAL_PASSWORD", "")
        if not self.email or not self.password:
            raise LoginError("Set PORTAL_EMAIL and PORTAL_PASSWORD in the environment (.env).")
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA

    # ---------- session ----------
    def login(self):
        r = self.s.get(f"{BASE}/admin/login", timeout=60)
        tok = _token(r.text)
        if not tok:
            raise LoginError("login page has no _token - the site may have changed")
        r = self.s.post(f"{BASE}/admin/login", data={"_token": tok, "email": self.email, "password": self.password},
                        timeout=60, allow_redirects=True)
        if "/admin/login" in r.url:
            raise LoginError("login failed (wrong password, or the portal blocked the sign-in)")
        log.info("signed in")

    def _get(self, path, **kw):
        for attempt in (1, 2):
            r = self.s.get(BASE + path, timeout=120, allow_redirects=True, **kw)
            if "/admin/login" in r.url or r.status_code in (401, 419):
                log.info("session expired - signing in again")
                self.login()
                continue
            r.raise_for_status()
            return r
        raise LoginError("could not keep a session")

    # ---------- lists ----------
    def my_checkings(self):
        """All rows of My Checkings as dicts (paper_transaction_id 'CS32844', checked_status, paper_file_id, ...)."""
        rows, start = [], 0
        while True:
            r = self._get(f"/admin/checkings/mychekings?draw=1&start={start}&length=100",
                          headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"})
            j = r.json()
            rows += j["data"]
            start += 100
            if start >= int(j.get("recordsFiltered") or j.get("recordsTotal") or 0):
                break
        out = []
        for d in rows:
            pf = d.get("tran_paper_files") or {}
            stu = d.get("tran_student") or {}
            name = (d.get("first_name") or "").strip()
            name = re.sub(r"<[^>]+>", "", name) or " ".join(filter(None, [stu.get("first_name"), stu.get("last_name")]))
            out.append({
                "id": int(re.sub(r"\D", "", d["paper_transaction_id"])),
                "sheet": d["paper_transaction_id"],
                "status": re.sub(r"<[^>]+>", "", str(d.get("checked_status") or "")).strip(),
                "paper_file_id": d.get("paper_file_id"),
                "paper_title": pf.get("paper_title") or re.sub(r"<[^>]+>", "", str(d.get("paper_title") or "")),
                "marks": float(pf.get("marks") or 0),
                "student": name,
                "batch": re.sub(r"<[^>]+>", "", str(d.get("paper_name") or "")),
                "deadline": d.get("deadline_date"),
                "earned": d.get("amount_earned"),
            })
        return out

    # ---------- files ----------
    def attention(self):
        """Rejected sheets (1x, 2x) and open queries: {label: [short row texts]}. Best effort - never raises."""
        out = {}
        for label, path in (("Rejected sheets", "/admin/checkings/rejected"), ("2x rejected sheets", "/admin/checkings/rejected/2x"),
                            ("Open queries", "/admin/queries/open")):
            try:
                r = self._get(path + "?draw=1&start=0&length=100",
                              headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"})
                try:
                    rows = [" ".join(re.sub(r"<[^>]+>", " ", str(v)).split())[:40] for d in r.json().get("data", [])
                            for v in [d.get("paper_transaction_id") or d.get("query_no") or d.get("id") or d]]
                except ValueError:                       # HTML page
                    body = r.text.split("<tbody", 1)[-1].split("</tbody>", 1)[0]
                    rows = [] if "No data available" in body else \
                        [" ".join(re.sub(r"<[^>]+>", " ", tr).split())[:80] for tr in re.findall(r"<tr.*?</tr>", body, re.S)]
                if rows: out[label] = rows
                if rows and label == "Open queries":   # also fetch each query's text for drafting replies
                    det = []
                    trs = re.findall(r"<tr.*?</tr>", r.text.split("<tbody", 1)[-1], re.S)
                    if not trs or not any(re.search(r'href="[^"#]', t) for t in trs):
                        det.append("RAW LIST :: " + r.text[:6000])          # unknown layout - keep the raw list for review
                    for tr in trs:
                        for href in re.findall(r'href="([^"#]+)"', tr)[:1]:
                            try:
                                page = self._get(re.sub(r"^https?://[^/]+", "", href))
                                main = page.text.split("<body", 1)[-1]
                                main = re.sub(r"(?s)<(script|style|nav|header|footer|aside).*?</\1>", " ", main)
                                det.append(href + " :: " + " ".join(re.sub(r"<[^>]+>", " ", main).split())[:3000])
                            except Exception as e:
                                det.append(f"{href} :: could not read ({e})")
                    self.query_details = det
            except Exception as e:
                log.warning("could not read %s: %s", path, e)
        return out

    def _download(self, path, dest):
        r = self._get(path)
        if not r.content.startswith(b"%PDF"):
            raise RuntimeError(f"{path} did not return a PDF (content-type {r.headers.get('content-type')})")
        with open(dest, "wb") as f:
            f.write(r.content)
        return dest

    def student_sheet(self, sid, dest):
        return self._download(f"/admin/helper/studentsheet/download/{sid}", dest)

    def question_paper(self, pfid, dest):
        return self._download(f"/admin/helper/questionpaper/download/{pfid}", dest)

    def answer_key(self, pfid, dest):
        return self._download(f"/admin/helper/solutionsheet/download/{pfid}", dest)

    # ---------- upload ----------
    def upload(self, sid, pdf_path, score, feedback):
        if float(score) != int(score):
            raise ValueError("portal accepts whole-number scores only")
        page = self._get(f"/admin/checker/upload/solutions/{sid}").text
        tok = _token(page)
        ptid = re.search(r'name="paper_transaction_id"[^>]*value="([^"]*)"', page) or \
            re.search(r'value="([^"]*)"[^>]*name="paper_transaction_id"', page)
        title = re.search(r'name="paper_title"[^>]*value="([^"]*)"', page) or \
            re.search(r'value="([^"]*)"[^>]*name="paper_title"', page)
        if not tok or not ptid:
            raise RuntimeError("upload form not found - the site may have changed")
        with open(pdf_path, "rb") as f:
            files = [("solutions[]", (os.path.basename(pdf_path), f, "application/pdf"))]
            data = {"_token": tok, "paper_transaction_id": ptid.group(1), "paper_title": title.group(1) if title else "",
                    "score": str(int(score)), "checker_feedback": feedback}
            r = self.s.post(f"{BASE}/admin/checker/upload/solutions", data=data, files=files, timeout=300,
                            allow_redirects=True, headers={"Referer": f"{BASE}/admin/checker/upload/solutions/{sid}"})
        if "/admin/login" in r.url:
            raise LoginError("session expired during upload - not uploaded")
        r.raise_for_status()
        # confirm on the list
        time.sleep(3)
        row = next((x for x in self.my_checkings() if x["id"] == sid), None)
        ok = bool(row and row["status"] in ("Under Audit", "Checked"))
        log.info("upload %s -> %s", sid, row and row["status"])
        return ok
