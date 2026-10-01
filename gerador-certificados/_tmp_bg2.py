import pymupdf
doc = pymupdf.open("templates/Certificado eqd.pdf")
page = doc[0]
for nome, r in [
    ("abaixo do coordenador [292,712,892,745]", pymupdf.Rect(292, 712, 892, 745)),
    ("faixa lateral esq [0,680,290,745]",      pymupdf.Rect(0, 680, 290, 745)),
    ("faixa lateral dir [895,680,1190,745]",   pymupdf.Rect(895, 680, 1190, 745)),
    ("abaixo do local_data [290,618,900,650]", pymupdf.Rect(290, 618, 900, 650)),
]:
    pix = page.get_pixmap(clip=r, dpi=24)
    cores = {}
    for i in range(0, len(pix.samples), pix.n):
        c = tuple(pix.samples[i:i+pix.n]); cores[c] = cores.get(c,0)+1
    top = sorted(cores.items(), key=lambda kv: -kv[1])[:2]
    print(f"{nome}: " + ", ".join(f"#{c[0]:02x}{c[1]:02x}{c[2]:02x} ({n})" for c,n in top))
