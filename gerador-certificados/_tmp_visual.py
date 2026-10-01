import warnings
from pathlib import Path
import pymupdf
from src import gerador, templates
from src.dados import Participante

m = templates.carregar_modelo(Path("templates/Certificado eqd.pdf"))
dados = {"projeto": "Educação Química em Debate (EQD)", "cidade": "Salvador - BA",
         "coordenador": "Profa. Ana Lima", "cargo_coordenador": "Coordenadora do Evento",
         "data_evento": "23 de setembro de 2026", "carga_horaria": "2 horas"}
cfg = gerador.ConfiguracaoGeracao(titulo_evento="CERTIFICADO", carga_horaria_padrao="2 horas",
                                  dados_evento=dados)
p = Participante(nome="Ana Souza", email="a@b.c", dados_brutos={"Palestra": "Química e Arte"})
with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    saida = Path(gerador.gerar_certificado(p, m, cfg))
print("saida:", saida)
d = pymupdf.open(saida)
pg = d[0]
pg.get_pixmap(dpi=70).save("_tmp_gerado.png")
for b in pg.get_text("dict")["blocks"]:
    if b.get("type") != 0: continue
    for l in b["lines"]:
        for s in l["spans"]:
            if s["bbox"][1] < 350: continue
            print(f"  {s['bbox'][0]:6.1f},{s['bbox'][1]:6.1f} {s['font']:16s} {s['size']:5.1f} {s['color']:#08x} | {s['text'][:78]!r}")
d.close()
