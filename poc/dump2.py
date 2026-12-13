import sys, fitz, re
from collections import Counter
sys.stdout.reconfigure(encoding="utf-8")
path, pno = sys.argv[1], int(sys.argv[2])
doc = fitz.open(path); page = doc[pno]
d = page.get_text("rawdict")
spans=[]
for b in d["blocks"]:
    for l in b.get("lines", []):
        for s in l["spans"]:
            t = "".join(c["c"] for c in s["chars"])
            spans.append((t, s["font"], round(s["size"],1), [round(x,1) for x in s["bbox"]], s["origin"]))
dig = Counter(); 
for t,f,sz,bb,o in spans:
    if re.fullmatch(r"\s*\d+\s*", t): dig[(f,sz)]+=1
print("digit-span fonts:", dig.most_common())
# TAB clefs
tabs=[(bb) for t,f,sz,bb,o in spans if t.strip()=="T" and "Arial" in f]
print("TAB 'T' positions:", tabs)
# horizontal lines grouped by y
ys=Counter()
for p in page.get_drawings():
    for it in p["items"]:
        if it[0]=="l":
            a,b=it[1],it[2]
            if abs(a.y-b.y)<0.2 and abs(a.x-b.x)>30: ys[round(a.y,1)]+=1
print("horizontal line ys:", sorted(ys.items())[:80])
print("--- all spans ---")
for s in spans: print(repr(s[0]), s[1], s[2], s[3], [round(v,1) for v in s[4]])
