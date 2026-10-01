"""
Lê o PDF do certificado EQD e gera templates/Certificado eqd.json
já calibrado com o texto real do EQD e os blocos do rodapé.

Roda uma vez. Depois você ajusta fino na GUI (posições) e salva.
"""
import json
import shutil
from pathlib import Path

import pymupdf

# AJUSTE AQUI se o nome do arquivo for diferente.
PDF_ORIGEM = Path("templates/Certificado eqd.pdf")
JSON_DESTINO = Path("templates/Certificado eqd.json")

if not PDF_ORIGEM.exists():
    raise SystemExit(f"Não encontrei: {PDF_ORIGEM}")

doc = pymupdf.open(PDF_ORIGEM)
page = doc[0]
W, H = page.rect.width, page.rect.height

print(f"Página: {W:.1f} x {H:.1f} pt")
print()

# --- Localiza o parágrafo do corpo ----------------------------------------
inicio = page.search_for("Certificamos")
fim = page.search_for("horas")
if not inicio or not fim:
    # fallback: pega o bloco de texto mais largo da página
    print("AVISO: 'Certificamos' ou 'horas' não encontrado. Usando fallback.")
    blocos = page.get_text("dict")["blocks"]
    cand = []
    for b in blocos:
        if b.get("type") != 0:
            continue
        x0, y0, x1, y1 = b["bbox"]
        if (x1 - x0) > W * 0.5 and y0 > H * 0.3:
            cand.append((x1 - x0, b))
    if not cand:
        raise SystemExit("Não consegui localizar o parágrafo do corpo.")
    _, bloco = max(cand, key=lambda t: t[0])
    rect_corpo = [round(v, 1) for v in bloco["bbox"]]
else:
    r_ini, r_fim = inicio[0], fim[0]
    x0 = min(r_ini.x0, r_fim.x0) - 2
    y0 = r_ini.y0 - 2
    x1 = max(r_ini.x1, r_fim.x1) + 2
    y1 = r_fim.y1 + 2
    rect_corpo = [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]

# --- Localiza o rodapé: "Salvador" e "Coordenador" -------------------------
r_salvador = page.search_for("Salvador")
r_coordenador = page.search_for("Coordenador")

if r_salvador:
    x_centro_data = (r_salvador[0].x0 + r_salvador[0].x1) / 2
    y_data = r_salvador[0].y0
else:
    x_centro_data, y_data = W / 2, H * 0.72
    print("AVISO: 'Salvador' não encontrado; usando posição padrão.")

if r_coordenador:
    x_centro_coord = (r_coordenador[0].x0 + r_coordenador[0].x1) / 2
    y_coord = r_coordenador[0].y0
else:
    x_centro_coord, y_coord = W / 2, H * 0.82
    print("AVISO: 'Coordenador' não encontrado; usando posição padrão.")

# --- Monta o JSON ----------------------------------------------------------
json_v2 = {
    "versao": 2,
    "blocos": {
        "corpo": {
            "tipo": "paragrafo",
            "retangulo": rect_corpo,
            "texto": (
                "Certificamos que {nome} participou da mesa redonda "
                "'{palestra}', promovida pelo projeto {projeto}, "
                "realizada em formato online no dia {data_evento}, "
                "com uma carga horária total de {carga_horaria}."
            ),
            "fonte": "tiro",
            "tamanho": 14.0,
            "cor": "#000000",
            "alinhamento": "justify",
            "espacamento_linhas": 1.3,
        },
        "local_data": {
            "tipo": "linha",
            "x": round(x_centro_data, 1),
            "y": round(y_data, 1),
            "ancora": "center",
            "texto": "{cidade}, {data_emissao}",
            "fonte": "tiro",
            "tamanho": 12.0,
            "cor": "#000000",
        },
        "coordenador": {
            "tipo": "linha",
            "x": round(x_centro_coord, 1),
            "y": round(y_coord, 1),
            "ancora": "center",
            "texto": "{coordenador}\n{cargo_coordenador}",
            "fonte": "tiro",
            "tamanho": 12.0,
            "cor": "#000000",
        },
    },
}

# Backup do JSON atual, se existir
if JSON_DESTINO.exists():
    backup = JSON_DESTINO.with_suffix(".json.bak2")
    shutil.copy2(JSON_DESTINO, backup)
    print(f"Backup do JSON anterior: {backup}")

JSON_DESTINO.write_text(
    json.dumps(json_v2, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)

print()
print(f"JSON salvo em: {JSON_DESTINO}")
print()
print(f"  corpo      : retangulo = {rect_corpo}")
print(f"  local_data : ({x_centro_data:.1f}, {y_data:.1f})")
print(f"  coordenador: ({x_centro_coord:.1f}, {y_coord:.1f})")
print()
print("Agora rode: python main.py")
print("Na aba 'Editar Template', selecione 'Certificado eqd.pdf' e confira a prévia.")
