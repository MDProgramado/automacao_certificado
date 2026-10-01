import pymupdf
doc = pymupdf.open("templates/Certificado eqd.pdf")
page = doc[0]
W, H = page.rect.width, page.rect.height
print(f"Pagina: {W:.1f} x {H:.1f} pt\n")
d = page.get_text("dict")
for b in d["blocks"]:
    if b.get("type") != 0:
        print(f"[IMAGEM] bbox={[round(v,1) for v in b['bbox']]}")
        continue
    print(f"[TEXTO]  bbox={[round(v,1) for v in b['bbox']]}")
    for l in b["lines"]:
        for s in l["spans"]:
            print(f"    {s['bbox'][0]:7.1f},{s['bbox'][1]:7.1f} -> {s['bbox'][2]:7.1f},{s['bbox'][3]:7.1f} | {s['font']:28s} {s['size']:6.2f} {s['color']:#08x} | {s['text']!r}")
