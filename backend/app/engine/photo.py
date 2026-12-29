"""사진 파일(JPG·PNG)을 한 쪽짜리 그림 PDF로 바꾼다. 그 뒤로는 그림 악보 PDF와 똑같이 다룬다."""
import fitz

MAX_SIDE = 3508  # A4를 300dpi로 스캔한 크기. 이보다 크면 줄인다
MAX_PIXELS = 80_000_000  # 풀면 메모리를 다 쓰게 되는 그림은 열지 않는다
TILE = 64


def photo_kind(data: bytes):
    """파일 앞머리로 본 그림 종류 ('jpg' | 'png'). 다른 파일이면 None"""
    return "jpg" if data.startswith(b"\xff\xd8\xff") else "png" if data.startswith(b"\x89PNG\r\n\x1a\n") else None


def photo_to_pdf(data: bytes) -> bytes:
    """휴대폰이 적어 둔 회전 정보는 MuPDF가 그림을 열 때 반영한다. 투명한 곳은 흰 종이로 본다."""
    page = fitz.open(stream=data, filetype=photo_kind(data))[0]
    info = page.get_image_info()[0]
    if info["width"] * info["height"] > MAX_PIXELS:
        raise ValueError("그림이 너무 큼")
    w, h = page.rect.width, page.rect.height
    long = min(max(info["width"], info["height"]), MAX_SIDE)
    zoom = long / max(w, h)
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY, alpha=False)
    even = even_light(pix)
    same = even is pix and long == max(info["width"], info["height"]) and (info["width"] >= info["height"]) == (w >= h) and info["transform"][1] == 0 < info["transform"][3]
    width = 595 if h >= w else 842
    out = fitz.open()
    new = out.new_page(width=width, height=width * h / w)
    new.insert_image(new.rect, stream=data if same else even.tobytes("jpg", jpg_quality=92))
    return out.tobytes()


def even_light(pix):
    """그늘지거나 누런 종이를 희게 편다. 이미 흰 그림은 그대로 둔다."""
    w, h, st, src = pix.width, pix.height, pix.stride, pix.samples
    paper = []  # 칸마다 종이 밝기: 밝은 쪽 1/5 자리의 값
    for y in range(0, h, TILE):
        row = []
        for x in range(0, w, TILE):
            some = sorted(b"".join(src[q * st + x:q * st + min(x + TILE, w):3] for q in range(y, min(y + TILE, h), 5)))
            row.append(some[len(some) * 4 // 5])
        paper.append(row)
    flat = sorted(v for row in paper for v in row)
    if flat[len(flat) // 10] > 235:
        return pix
    low = max(40, flat[len(flat) // 2] // 2)  # 까만 덩어리로 찬 칸은 종이로 치지 않는다
    clean = [v if v < 205 else min(255, 205 + (v - 205) * 2) for v in range(256)]  # 종이에 가까운 밝기만 희게 해서 칸 경계를 없앤다
    tables = [bytes(clean[min(255, v * 255 // max(1, p))] for v in range(256)) for p in range(256)]
    out = bytearray()
    for y in range(h):
        row = paper[y // TILE]
        for i, x in enumerate(range(0, w, TILE)):
            out += src[y * st + x:y * st + min(x + TILE, w)].translate(tables[max(row[i], low)])
    return fitz.Pixmap(fitz.csGRAY, w, h, bytes(out), False)
