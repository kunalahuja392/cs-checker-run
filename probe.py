"""Read-only look at how the portal sends a sheet back. Prints form/link shapes only: no names, no page text."""
import os, re, sys, portal
p = portal.Portal(); p.login()
rows = {r["id"]: r for r in p.my_checkings()}
num = lambda s: re.sub(r"https?://[^/]+", "", s)
def shape(tag, h):
    for f in re.findall(r"(?is)<form.*?</form>", h):
        if "logout" in f[:300]: continue
        o = re.match(r"(?is)<form[^>]*>", f).group(0)
        print(tag, "FORM", num(" ".join(re.findall(r'(?i)(?:action|method)="[^"]*"', o))),
              [re.findall(r'(?i)\b(?:name|type|required)(?:="[^"]*")?', x) for x in re.findall(r"(?is)<(?:input|textarea|select|button)[^>]*>", f)])
    for m in set(re.findall(r'(?i)["\'`]([^"\'`\s<>]*reject[^"\'`\s<>]*)["\'`]', h)): print(tag, "REJECT-REF", num(m)[:160])
# Structure only: field names, counts, status words and yes/no. Never a value typed by or about a student.
ids = list(map(int, sys.argv[1].split(",")))
XHR = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}
for sid in ids: print(sid, "STATUS", (rows.get(sid) or {}).get("status"))
for path in ("/admin/checkings/rejected", "/admin/checkings/rejected/2x"):
    r = p._get(path); shape(path, r.text)
    print(path, "COLUMNS", re.findall(r"(?is)<th[^>]*>\s*([A-Za-z /]{2,30})\s*</th>", r.text), "ids listed", [s for s in ids if str(s) in r.text])
    try:
        d2 = p._get(path + "?draw=1&start=0&length=500", headers=XHR).json()["data"]
        print(path, "ROWS", len(d2), "FIELDS", sorted(d2[0]) if d2 else None)
        for d in d2:
            n = re.sub(r"\D", "", str(d.get("paper_transaction_id")))
            if n and int(n) in ids: print(path, n, "listed; filled fields:", sorted(k for k, v in d.items() if v not in (None, "", [])))
    except ValueError: print(path, "no JSON")
for sid in ids:
    try:
        r = p._get(f"/admin/conversation/{sid}"); shape(f"{sid} CONV", r.text)
        print(sid, "CONV mentions re-upload:", bool(re.search(r"(?i)re-?upload|upload your", re.sub(r"(?is)<script.*?</script>", "", r.text))))
    except Exception as e: print(sid, "CONV", type(e).__name__)
