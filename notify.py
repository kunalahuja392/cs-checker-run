"""Email summary after each run that checked papers: per-paper and per-page cost, plus today's totals.
Uses SMTP (e.g. Gmail with an App Password). Sends from kunalahuja392@gmail.com to kunalahuja392@gmail.com unless SMTP_USER / MAIL_TO say otherwise. Needs SMTP_PASS, optional SMTP_HOST/SMTP_PORT."""
import csv, datetime as dt, html, logging, os, smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.application import MIMEApplication
from pathlib import Path

log = logging.getLogger("notify")


def send_summary(done, issues, sent_batch, costs_csv: Path, title="Chartered Studies checker", rate=10, extra_html=""):
    user = os.environ.get("SMTP_USER") or "kunalahuja392@gmail.com"
    to = os.environ.get("MAIL_TO") or "kunalahuja392@gmail.com"
    pw = os.environ.get("SMTP_PASS")
    if not (user and pw and to) or not (done or issues):
        return
    today = dt.date.today().isoformat()
    day = []
    if costs_csv.exists():
        day = [r for r in csv.DictReader(open(costs_csv)) if r["time"].startswith(today)]
    d_rs = sum(float(r["total_rs"]) for r in day)
    d_pages = sum(int(r["pages"]) for r in day)

    rows = "".join(
        f"<tr><td>{html.escape(r['sheet'])}</td><td>{html.escape(r['student'])}</td><td>{html.escape(r['paper'])}</td>"
        f"<td>{r['score']}/{r['marks']:g}</td><td>{r['pages']}</td><td>₹{r['total_rs']:.2f}</td>"
        f"<td>₹{r['rs_per_page']:.2f}</td><td>{'Yes' if r['uploaded'] else 'No'}</td></tr>" for r in done)
    run_rs = sum(r["total_rs"] for r in done)
    run_pages = sum(r["pages"] for r in done)
    body = f"""<div style="font-family:Arial,sans-serif;font-size:14px">
<h3 style="margin:0 0 8px">{html.escape(title)} - {len(done)} paper(s) checked</h3>
<table border="1" cellpadding="5" cellspacing="0" style="border-collapse:collapse">
<tr style="background:#0f766e;color:#fff"><th>Sheet</th><th>Student</th><th>Paper</th><th>Score</th><th>Pages</th>
<th>Cost / paper</th><th>Cost / page</th><th>Uploaded</th></tr>{rows}</table>
<p><b>This run:</b> {len(done)} paper(s), {run_pages} pages, ₹{run_rs:.2f}
 (₹{run_rs / max(1, run_pages):.2f}/page, ₹{run_rs / max(1, len(done)):.2f}/paper)<br>
<b>Today so far:</b> {len(day)} paper(s), {d_pages} pages, ₹{d_rs:.2f}
 (₹{d_rs / max(1, d_pages):.2f}/page, ₹{d_rs / max(1, len(day)):.2f}/paper)<br>
{f"<b>Earning today at ₹{rate}/paper:</b> ₹{rate * len(day)} → margin ₹{rate * len(day) - d_rs:.2f}" if rate else ""}</p>{extra_html}
{"<p><b>Still with Claude (collected next run):</b> " + str(sent_batch) + " sheet(s)</p>" if sent_batch else ""}
{"<p style='color:#b91c1c'><b>Need your attention:</b><br>" + "<br>".join(html.escape(i) for i in issues) + "</p>" if issues else ""}
</div>"""
    subject = f"{title}: {len(done)} paper(s), ₹{run_rs:.2f} (₹{run_rs / max(1, run_pages):.2f}/page)" + (" - action needed" if issues else "")
    # Checked PDFs are attached for the first weeks (MAIL_PDFS_UNTIL, default 29 Dec 2026), split so each mail stays < 20 MB.
    until = os.environ.get("MAIL_PDFS_UNTIL") or "2026-12-29"
    pdfs = [Path(r["pdf"]) for r in done if r.get("pdf") and Path(r["pdf"]).exists()] if today <= until else []
    groups, cur, size = [], [], 0
    for f in pdfs:
        n = f.stat().st_size
        if cur and size + n > 20e6: groups.append(cur); cur, size = [], 0
        cur.append(f); size += n
    if cur: groups.append(cur)
    mails = []
    for k, grp in enumerate(groups or [[]]):
        m = MIMEMultipart()
        part = f" (part {k + 1}/{len(groups)})" if len(groups) > 1 else ""
        m["Subject"] = subject + part
        m["From"], m["To"] = user, to
        m.attach(MIMEText(body if k == 0 else f"<p>Checked PDFs{part}.</p>", "html", "utf-8"))
        for f in grp:
            a = MIMEApplication(f.read_bytes(), _subtype="pdf"); a.add_header("Content-Disposition", "attachment", filename=f.name); m.attach(a)
        mails.append(m)
    try:
        with smtplib.SMTP_SSL((os.environ.get("SMTP_HOST") or "smtp.gmail.com"), int(os.environ.get("SMTP_PORT", "465")), timeout=120) as s:
            s.login(user, pw)
            for m in mails:
                s.sendmail(user, [x.strip() for x in to.split(",")], m.as_string())
        log.info("summary mailed to %s (%d mail(s), %d PDF(s))", to, len(mails), len(pdfs))
    except Exception as e:
        log.warning("could not send summary email: %s", e)
