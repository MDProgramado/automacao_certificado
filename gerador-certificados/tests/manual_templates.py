"""
tests/manual_templates.py
Teste manual de `src/templates.py`, movido de dentro do módulo para deixar o
código de produção enxuto.

Como rodar:
    python -m tests.manual_templates

Roda numa pasta de dados temporária (GERADOR_CERTIFICADOS_DADOS), apagada
no final: os modelos, a saída e a configuração reais não são tocados.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
if str(RAIZ_PROJETO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROJETO))

_PASTA_TEMP = Path(tempfile.mkdtemp(prefix="manual_templates_"))
os.environ["GERADOR_CERTIFICADOS_DADOS"] = str(_PASTA_TEMP)

# Imports do módulo original (o código abaixo foi movido sem alterações).
import json  # noqa: E402,F401
import math  # noqa: E402,F401
import os  # noqa: E402,F401
import re  # noqa: E402,F401
import sys  # noqa: E402,F401
import warnings  # noqa: E402,F401
from dataclasses import dataclass, field  # noqa: E402,F401
from pathlib import Path  # noqa: E402,F401
from typing import Any, Iterator  # noqa: E402,F401
import pymupdf  # noqa: E402,F401
from src.armazenamento import obter_pasta_fontes, obter_pasta_modelos  # noqa: E402,F401

from src.templates import (  # noqa: E402
    DPI_MAXIMO_PREVIEW,
    DPI_MINIMO_PREVIEW,
    _calcular_dpi_preview,
    carregar_modelo,
    detectar_retangulo_paragrafo,
    gerar_preview,
    listar_modelos,
    obter_pasta_templates,
    resolver_fonte,
    salvar_config_modelo,
    trocar_modelo,
)


# ---------------------------------------------------------------------------
# Teste manual
# ---------------------------------------------------------------------------
def _criar_pdf_de_teste(caminho: Path, largura: float = 842.0, altura: float = 595.0) -> None:
    """
    Cria um PDF sintético de uma página para os testes.

    Args:
        caminho: Caminho do arquivo a ser criado.
        largura: Largura da página em pontos (A4 paisagem = 842).
        altura: Altura da página em pontos (A4 paisagem = 595).
    """
    documento = pymupdf.open()
    try:
        pagina = documento.new_page(width=largura, height=altura)

        # Moldura para dar noção de "template".
        pagina.draw_rect(pymupdf.Rect(20, 20, largura - 20, altura - 20), color=(0.6, 0.6, 0.6), width=2)
        pagina.insert_text((largura / 2 - 60, 90), "CERTIFICADO", fontname="hebo", fontsize=28, color=(0.1, 0.1, 0.1))

        documento.save(str(caminho))
    finally:
        documento.close()


def _criar_pdf_com_texto(
    caminho: Path,
    texto: str,
    retangulo: list[float],
    largura: float = 842.0,
    altura: float = 595.0,
) -> None:
    """
    Cria um PDF sintético com um textbox inserido em um retângulo conhecido.

    Usado pelo bloco de teste para validar `detectar_retangulo_paragrafo`.

    Args:
        caminho: Caminho do arquivo a ser criado.
        texto: Texto a inserir via `insert_textbox`.
        retangulo: [x0, y0, x1, y1] do textbox em pontos.
        largura: Largura da página em pontos.
        altura: Altura da página em pontos.
    """
    documento = pymupdf.open()
    try:
        pagina = documento.new_page(width=largura, height=altura)
        rect = pymupdf.Rect(retangulo[0], retangulo[1], retangulo[2], retangulo[3])
        pagina.insert_textbox(rect, texto, fontname="tiro", fontsize=12, color=(0, 0, 0))
        documento.save(str(caminho))
    finally:
        documento.close()


def _main_de_teste() -> None:
    """Executa os testes das funções principais deste módulo."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    pasta_templates = obter_pasta_templates()
    caminho_pdf = pasta_templates / "_teste.pdf"
    caminho_json = pasta_templates / "_teste.json"
    caminho_bak = pasta_templates / "_teste.json.bak"
    caminho_pdf_rect = pasta_templates / "_teste_rect.pdf"

    try:
        _criar_pdf_de_teste(caminho_pdf)

        print("=" * 70)
        print("1) listar_modelos()")
        modelos = listar_modelos()
        print(f"   Encontrados: {modelos}")
        print("   (padrão: arquivos '_teste*' são ocultos por serem temporários)")

        modelos_com_temp = listar_modelos(ignorar_temporarios=False)
        print(f"   Incluindo temporários: {modelos_com_temp}")
        assert "_teste.pdf" in modelos_com_temp, "listar_modelos() deveria conter '_teste.pdf'"
        assert "_teste.pdf" not in modelos, "'_teste.pdf' deveria estar oculto por padrão"

        print("-" * 70)
        print("2) carregar_modelo('_teste') — sem JSON → deve gerar v2 padrão")
        modelo = carregar_modelo("_teste")
        print(f"   Modelo: {modelo}")
        print(f"   Dimensões: {modelo.largura:g}x{modelo.altura:g} pt")
        print(f"   Páginas: {modelo.paginas}")
        print(f"   DPI declarado: {modelo.dpi_aproximado}")
        print(f"   Metadados padrão: {modelo.metadados_padrao}")
        print(f"   Versão do schema: {modelo.versao}")
        print(f"   Blocos: {sorted(modelo.blocos)}")
        assert modelo.metadados_padrao is True
        assert modelo.versao == 2
        assert "corpo" in modelo.blocos
        assert abs(modelo.largura - 842) < 1 and abs(modelo.altura - 595) < 1

        bloco_corpo = modelo.blocos["corpo"]
        print(f"   Bloco 'corpo': tipo={bloco_corpo['tipo']} retangulo={bloco_corpo['retangulo']}")
        assert bloco_corpo["tipo"] == "paragrafo"
        assert bloco_corpo["alinhamento"] == "justify"
        assert bloco_corpo["fonte"] == "tiro"

        print("-" * 70)
        print("3) salvar_config_modelo() → deve serializar v2")
        caminho_gravado = salvar_config_modelo(modelo)
        print(f"   JSON: {caminho_gravado}")
        assert Path(caminho_gravado).exists()

        with open(caminho_gravado, "r", encoding="utf-8") as fj:
            dados_gravados = json.load(fj)
        assert dados_gravados.get("versao") == 2, "JSON salvo deve ter 'versao': 2"
        assert "blocos" in dados_gravados, "JSON salvo deve ter 'blocos'"
        print(f"   Chaves no JSON: {sorted(dados_gravados)}")

        print("-" * 70)
        print("4) carregar_modelo('_teste') — com JSON v2")
        modelo_json = carregar_modelo("_teste")
        print(f"   Modelo: {modelo_json}")
        print(f"   Metadados padrão: {modelo_json.metadados_padrao}")
        print(f"   Versão do schema: {modelo_json.versao}")
        print(f"   Lê o JSON: {modelo_json.tem_config_json}")
        assert modelo_json.metadados_padrao is False
        assert modelo_json.versao == 2

        print("-" * 70)
        print("5) gerar_preview()")
        preview = gerar_preview(modelo_json, largura_max=800)
        print(f"   Preview: {preview.mode} {preview.width}x{preview.height} px")
        assert preview.width <= 800, "o preview não deveria ultrapassar largura_max"

        # Regressão do DPI: a página tem 842x595 pt, então 400 px de largura
        # pedem dpi = (400/842)*72 ≈ 34. Sem o "* 72" o preview saía minúsculo.
        largura_400 = gerar_preview(modelo_json, largura_max=400)
        print(f"   Preview 400 px: {largura_400.width}x{largura_400.height} px")
        assert 380 <= largura_400.width <= 420, (
            f"largura fora da faixa esperada: {largura_400.width} px"
        )

        # Com altura_max, o DPI cai para que a altura também caiba.
        altura_300 = gerar_preview(modelo_json, largura_max=400, altura_max=300)
        print(f"   Preview 400x300: {altura_300.width}x{altura_300.height} px")
        assert altura_300.height <= 300, (
            f"altura ultrapassou altura_max: {altura_300.height} px"
        )
        assert altura_300.height < altura_300.width, "a proporção da página foi invertida"

        # Aqui a ALTURA é que aperta: 800 px de largura pediriam ~68 dpi (altura
        # de 562 px), mas 300 px de altura cortam para ~36 dpi (~421x297 px).
        altura_limite = gerar_preview(modelo_json, largura_max=800, altura_max=300)
        print(f"   Preview 800x300: {altura_limite.width}x{altura_limite.height} px")
        assert altura_limite.height <= 300, (
            f"altura ultrapassou altura_max: {altura_limite.height} px"
        )
        assert altura_limite.width < 800, "altura_max deveria ter reduzido a largura também"

        # O cálculo em si, isolado, para documentar a conta dos 72.
        assert math.isclose(
            _calcular_dpi_preview(842, 595, 400), (400 / 842) * 72
        ), "o DPI deveria ser (largura_max / largura_pt) * 72"
        assert math.isclose(
            _calcular_dpi_preview(842, 595, 400, altura_max=300),
            min(400 / 842, 300 / 595) * 72,
        )
        assert _calcular_dpi_preview(842, 595, 999_999) == DPI_MAXIMO_PREVIEW, "teto de DPI"
        assert _calcular_dpi_preview(842, 595, 1) == DPI_MINIMO_PREVIEW, "piso de DPI"

        # O guarda-corpo dispara quando o cálculo quebra de novo.
        try:
            _calcular_dpi_preview(0, 595, 400)
            assert False, "Deveria ter levantado ValueError para largura 0"
        except ValueError:
            print("   ValueError esperado para página de largura 0: OK")
        print("   DPI, teto, piso e proporção dentro do esperado.")

        print("-" * 70)
        print("6) trocar_modelo('_teste', '_teste')")
        with warnings.catch_warnings(record=True) as avisos:
            warnings.simplefilter("always")
            modelo_trocado = trocar_modelo("_teste", "_teste")
        print(f"   Modelo: {modelo_trocado}")
        print(f"   Avisos: {len(avisos)}")
        for aviso in avisos:
            print(f"     - {aviso.category.__name__}: {aviso.message}")
        assert not avisos, "trocar o modelo por ele mesmo não deveria gerar avisos"

        print("-" * 70)
        print("7) resolver_fonte()")
        for nome in ("helv", "tiro", "COUR", "arial", "fonte_inexistente_zzz"):
            try:
                print(f"   {nome!r:24} -> {resolver_fonte(nome)}")
            except FileNotFoundError:
                print(f"   {nome!r:24} -> FileNotFoundError")

        print("-" * 70)
        print("8) detectar_retangulo_paragrafo() — valida bbox")
        TOLERANCIA_PT = 3.0
        texto_inserido = "Certificamos a participacao no evento de teste"
        retangulo_original = [100.0, 150.0, 600.0, 220.0]

        _criar_pdf_com_texto(caminho_pdf_rect, texto_inserido, retangulo_original)

        # Busca apenas pela primeira palavra para garantir match.
        trecho_busca = "Certificamos"
        retangulo_detectado = detectar_retangulo_paragrafo(caminho_pdf_rect, trecho_busca)
        print(f"   Retângulo original  : {retangulo_original}")
        print(f"   Retângulo detectado : {retangulo_detectado}")

        # O bbox detectado deve estar dentro do retângulo original (com tolerância).
        assert retangulo_detectado[0] >= retangulo_original[0] - TOLERANCIA_PT, \
            f"x0 detectado ({retangulo_detectado[0]:.1f}) fora da tolerância"
        assert retangulo_detectado[1] >= retangulo_original[1] - TOLERANCIA_PT, \
            f"y0 detectado ({retangulo_detectado[1]:.1f}) fora da tolerância"
        assert retangulo_detectado[2] <= retangulo_original[2] + TOLERANCIA_PT, \
            f"x1 detectado ({retangulo_detectado[2]:.1f}) fora da tolerância"
        assert retangulo_detectado[3] <= retangulo_original[3] + TOLERANCIA_PT, \
            f"y1 detectado ({retangulo_detectado[3]:.1f}) fora da tolerância"

        print("   Coordenadas dentro da tolerância de 3 pt. OK!")

        # Teste com ValueError esperado.
        try:
            detectar_retangulo_paragrafo(caminho_pdf_rect, "trecho_inexistente_xyz_abc")
            assert False, "Deveria ter levantado ValueError"
        except ValueError as e:
            print(f"   ValueError esperado ao buscar trecho inexistente: OK")

        print("=" * 70)
        print("OK: todos os testes passaram.")
    finally:
        for arquivo in (caminho_pdf, caminho_json, caminho_bak, caminho_pdf_rect):
            arquivo.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        _main_de_teste()
    finally:
        shutil.rmtree(_PASTA_TEMP, ignore_errors=True)
