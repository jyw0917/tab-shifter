"""원본/결과 같은 영역을 위아래로 붙인 비교 PNG 생성.
사용법: python poc/compare.py <원본.pdf> <결과.pdf> <페이지(1부터)> <x0,y0,x1,y1> <출력.png> [제목]
"""
import sys

import fitz

src, dst, pno, clip, out = sys.argv[1], sys.argv[2], int(sys.argv[3]) - 1, sys.argv[4], sys.argv[5]
title = sys.argv[6] if len(sys.argv) > 6 else ""
rect = fitz.Rect(*map(float, clip.split(",")))
zoom = 2.5
da, db = fitz.open(src), fitz.open(dst)
pa = da[pno].get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=rect)
pb = db[pno].get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=rect)

label_h = 40
w, h = pa.width, pa.height
doc = fitz.open()
page = doc.new_page(width=w, height=(h + label_h) * 2 + 10)
font = fitz.Font(fontfile="C:/Windows/Fonts/malgun.ttf")
page.insert_font(fontname="malgun", fontbuffer=font.buffer)
for i, (pix, lab) in enumerate([(pa, "원본"), (pb, "결과 " + title)]):
    y = i * (h + label_h + 10)
    page.draw_rect(fitz.Rect(0, y, w, y + label_h), color=None, fill=(0.93, 0.95, 1) if i else (0.95, 0.95, 0.95))
    page.insert_text((12, y + 28), lab, fontname="malgun", fontsize=20)
    page.insert_image(fitz.Rect(0, y + label_h, w, y + label_h + h), pixmap=pix)
doc[0].get_pixmap().save(out)
