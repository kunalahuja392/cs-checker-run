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
for sid in map(int, sys.argv[1].split(",")):
    r = rows.get(sid); print(sid, "STATUS", r and r["status"])
r = p._get("/admin/checkings/mychekings", )
shape("LIST", r.text)
j = p._get("/admin/checkings/mychekings?draw=1&start=0&length=100", headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}).json()
seen = set()
for d in j["data"]:
    st = re.sub(r"<[^>]+>", "", str(d.get("checked_status") or "")).strip()
    for k, v in d.items():
        for h in re.findall(r'(?i)(?:href|onclick|data-[a-z-]+)="([^"]*)"', str(v)):
            s = re.sub(r"\d+", "N", num(h))[:120]
            if "/" in s or "reject" in s.lower():
                if (st, k, s) not in seen: seen.add((st, k, s)); print("ROW", st, k, s)
for sid in map(int, sys.argv[1].split(",")):
    for path in (f"/admin/checker/upload/solutions/{sid}",):
        try: shape(f"{sid} UPLOAD", p._get(path).text)
        except Exception as e: print(sid, path, type(e).__name__, str(e)[:80])
