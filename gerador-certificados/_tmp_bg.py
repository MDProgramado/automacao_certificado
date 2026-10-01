import pymupdf
doc = pymupdf.open("templates/Certificado eqd.pdf")
page = doc[0]
# Amostra cores do fundo nas areas de interesse
for nome, r in [
    ("corpo      [225,376,965,549]", pymupdf.Rect(225, 376, 965, 549)),
    ("local_data [400,586,790,618]", pymupdf.Rect(400, 586, 790, 618)),
    ("coordenador[390,679,795,711]", pymupdf.Rect(390, 679, 795, 711)),
    ("divisor    [357,663,833,680]", pymupdf.Rect(357, 663, 833, 680)),
    ("titulo     [309,232,881,330]", pymupdf.Rect(309, 232, 881, 330)),
]:
    # renderiza a regiao e mede a cor mais comum
    pix = page.get_pixmap(clip=r, dpi=36)
    cores = {}
    for i in range(0, len(pix.samples), pix.n):
        c = tuple(pix.samples[i:i+pix.n])
        cores[c] = cores.get(c, 0) + 1
    top = sorted(cores.items(), key=lambda kv: -kv[1])[:3]
    desc = ", ".join(f"#{c[0]:02x}{c[1]:02x}{c[2]:02x} ({n})" for c, n in top)
    print(f"{nome}: {desc}")
