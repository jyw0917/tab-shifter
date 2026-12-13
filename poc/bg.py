import sys, fitz
sys.stdout.reconfigure(encoding="utf-8")
doc = fitz.open(sys.argv[1]); page = doc[0]
target = fitz.Rect(*map(float, sys.argv[2].split(",")))
for p in page.get_drawings():
    r = p["rect"]
    if r.intersects(target):
        print(p["type"], "fill", p.get("fill"), "color", p.get("color"), [round(v,1) for v in r], [it[0] for it in p["items"]][:6])
