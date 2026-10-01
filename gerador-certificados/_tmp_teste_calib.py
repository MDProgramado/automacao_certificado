import warnings
from dataclasses import replace
from pathlib import Path
from src import gerador, templates
from src.dados import Participante

m = templates.carregar_modelo(Path("templates/Certificado eqd.pdf"))
print("versao:", m.versao, "| blocos:", list(m.blocos))
for n, b in m.blocos.items():
    print(f"  {n}: {b}")

casos = [
    ("Ana Souza", "Química e Arte"),
    ("Christoffer Araujo Souza de Jesus", "Química e Arte"),
    ("Uemille Ramos Lisboa", "Farmacologia e Sociedade"),
]
dados = {
    "projeto": "Educação Química em Debate (EQD)",
    "cidade": "Salvador - BA",
    "coordenador": "Profa. Ana Lima",
    "cargo_coordenador": "Coordenadora do Evento",
    "data_evento": "23 de setembro de 2026",
    "carga_horaria": "2 horas",
}
cfg = gerador.ConfiguracaoGeracao(titulo_evento="CERTIFICADO",
                                  carga_horaria_padrao="2 horas",
                                  dados_evento=dados)
for nome, palestra in casos:
    p = Participante(nome=nome, email="a@b.c", dados_brutos={"Palestra": palestra})
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            saida = Path(gerador.gerar_certificado(p, m, cfg))
        print(f"OK   {nome[:38]:40s} -> {saida.stat().st_size} bytes")
    except Exception as e:
        print(f"FALHA {nome[:38]:40s} -> {type(e).__name__}: {e}")
