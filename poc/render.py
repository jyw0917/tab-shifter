import sys, fitz, os
src, pno, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
zoom = float(sys.argv[4]) if len(sys.argv)>4 else 1.5
clip = None
if len(sys.argv)>5: clip = fitz.Rect(*map(float, sys.argv[5].split(",")))
doc = fitz.open(src); pix = doc[pno].get_pixmap(matrix=fitz.Matrix(zoom,zoom), clip=clip); pix.save(out)
