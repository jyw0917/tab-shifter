import sys, fitz
from collections import Counter
for path in sys.argv[1:]:
    doc = fitz.open(path)
    print("=====", path, "pages", doc.page_count, doc.metadata.get("creator"), doc.metadata.get("producer"))
    for pno, page in enumerate(doc):
        if pno > 0: break
        d = page.get_text("rawdict")
        fonts = Counter(); n=0
        for b in d["blocks"]:
            for l in b.get("lines", []):
                for s in l["spans"]:
                    t = "".join(c["c"] for c in s["chars"])
                    fonts[(s["font"], round(s["size"],1))] += len(t); n+=1
        print("page size", page.rect, "spans", n)
        for f,c in fonts.most_common(12): print("  font", f, c)
        imgs = page.get_images(); print("  images", len(imgs))
        dr = page.get_drawings(); print("  drawings", len(dr))
        kinds = Counter()
        for p in dr:
            for it in p["items"]: kinds[it[0]] += 1
        print("  draw items", kinds)
        # sample spans
        k=0
        for b in d["blocks"]:
            for l in b.get("lines", []):
                for s in l["spans"]:
                    t = "".join(c["c"] for c in s["chars"])
                    if k < 60: print("   ", repr(t), s["font"], round(s["size"],1), [round(x,1) for x in s["bbox"]])
                    k+=1
