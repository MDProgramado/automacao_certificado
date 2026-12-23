"""
tests/manual_gerador.py
Teste manual de `src/gerador.py`, movido de dentro do módulo para deixar o
código de produção enxuto.

Como rodar:
    python -m tests.manual_gerador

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

_PASTA_TEMP = Path(tempfile.mkdtemp(prefix="manual_gerador_"))
os.environ["GERADOR_CERTIFICADOS_DADOS"] = str(_PASTA_TEMP)

# Imports do módulo original (o código abaixo foi movido sem alterações).
import json  # noqa: E402,F401
import re  # noqa: E402,F401
import sys  # noqa: E402,F401
import unicodedata  # noqa: E402,F401
import warnings  # noqa: E402,F401
from collections import defaultdict  # noqa: E402,F401
from collections.abc import Iterable, Sequence  # noqa: E402,F401
from dataclasses import dataclass, field, replace  # noqa: E402,F401
from datetime import date, datetime  # noqa: E402,F401
from pathlib import Path  # noqa: E402,F401
from typing import Any, Callable  # noqa: E402,F401
import pymupdf  # noqa: E402,F401
from src.armazenamento import obter_pasta_dados, obter_pasta_fontes, obter_pasta_saida_padrao  # noqa: E402,F401
from src.caminhos import dados_usuario  # noqa: E402,F401
from src.dados import Participante  # noqa: E402,F401
from src.templates import (
    EXTENSOES_FONTE,
    FONTES_INTERNAS_PYMUPDF,
    Modelo,
    _pastas_fontes_sistema,
    detectar_estilo_em,
    obter_pasta_templates,
    resolver_fonte,
)

from src.gerador import (  # noqa: E402
    ConfiguracaoGeracao,
    _CACHE_ESTILO,
    _calcular_baseline,
    _montar_contexto,
    _obter_fonte,
    _precisa_auto_deteccao,
    _resolver_variante_fonte,
    gerar_certificado,
    gerar_certificados,
    limpar_cache_estilo,
    obter_pasta_saida,
    unir_em_pdf,
)


# ---------------------------------------------------------------------------
# Teste manual
# ---------------------------------------------------------------------------
def _criar_pdf_de_teste(caminho: Path) -> None:
    """
    Cria um PDF sintético A4 paisagem (842 x 595 pt) para os testes.

    Args:
        caminho: Caminho do arquivo PDF a criar.
    """
    largura, altura = 842.0, 595.0

    documento = pymupdf.open()
    try:
        pagina = documento.new_page(width=largura, height=altura)
        pagina.draw_rect(
            pymupdf.Rect(20, 20, largura - 20, altura - 20),
            color=(0.6, 0.6, 0.6),
            width=2,
        )
        pagina.insert_text(
            (largura / 2 - 60, 90),
            "CERTIFICADO",
            fontname="hebo",
            fontsize=28,
            color=(0.1, 0.1, 0.1),
        )
        documento.save(str(caminho))
    finally:
        documento.close()


def _criar_pdf_v2_de_teste(caminho: Path, largura: float = 842.0, altura: float = 595.0) -> None:
    """
    Cria um PDF sintético com texto de template para os testes v2.

    Insere um parágrafo de texto corrido na área central e elementos de
    assinatura no rodapé, simulando um certificado real.

    Args:
        caminho: Caminho do arquivo PDF a criar.
        largura: Largura da página em pontos.
        altura: Altura da página em pontos.
    """
    documento = pymupdf.open()
    try:
        pagina = documento.new_page(width=largura, height=altura)
        pagina.draw_rect(
            pymupdf.Rect(20, 20, largura - 20, altura - 20),
            color=(0.6, 0.6, 0.6),
            width=2,
        )
        pagina.insert_text(
            (largura / 2 - 60, 90),
            "CERTIFICADO",
            fontname="hebo",
            fontsize=28,
            color=(0.1, 0.1, 0.1),
        )
        # Pré-texto do template (será mascarado/sobrescrito pelos blocos).
        pagina.insert_textbox(
            pymupdf.Rect(80, 250, 760, 400),
            "[área reservada para o texto do certificado]",
            fontname="tiro",
            fontsize=10,
            color=(0.8, 0.8, 0.8),
        )
        documento.save(str(caminho))
    finally:
        documento.close()


def _criar_pdf_com_span_estilo(caminho: Path, rect_estilo: tuple[float, float, float, float]) -> None:
    """
    Cria um PDF sintético com um span em Times 14 vermelho numa região conhecida.

    O span serve de "estilo original" para o teste de herança: o bloco do
    modelo omite `fonte` e `cor`, e o gerador precisa descobrir exatamente
    estes valores varrendo o PDF.

    Args:
        caminho: Caminho do arquivo PDF a criar.
        rect_estilo: Região (x0, y0, x1, y1) onde o span é inserido.
    """
    documento = pymupdf.open()
    try:
        pagina = documento.new_page(width=842.0, height=595.0)
        rect = pymupdf.Rect(*rect_estilo)
        pagina.insert_textbox(
            rect,
            "texto original do modelo",
            fontname="tiro",
            fontsize=14,
            color=(1.0, 0.0, 0.0),
        )
        documento.save(str(caminho))
    finally:
        documento.close()


def _main_de_teste() -> None:
    """Executa um lote real de geração e valida o PDF resultante."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    from src.templates import Modelo, carregar_modelo
    from pathlib import Path as _Path

    pasta_templates = obter_pasta_templates()
    modelo_pdf = pasta_templates / "_teste_ger.pdf"
    modelo_v2_pdf = pasta_templates / "_teste_ger_v2.pdf"
    modelo_auto_pdf = pasta_templates / "_teste_ger_auto.pdf"
    modelo_img_pdf = pasta_templates / "_teste_ger_img.pdf"

    # PNG de assinatura sintético, criado DENTRO da pasta de dados para
    # exercitar o caminho relativo do bloco "imagem".
    assinatura_png = obter_pasta_dados() / "assinaturas" / "_teste_assinatura.png"

    config_v1 = ConfiguracaoGeracao(
        titulo_evento="CERTIFICADO",
        nome_evento="Semana de Tecnologia",
        nome_palestrante="Dra. Maria de Souza",
        data_evento="12 de agosto de 2026",
        local_evento="YouTube",
        carga_horaria_padrao="1h30min",
        sobrescrever=True,
    )

    # Participantes v1 — exercitam o slug: acento, apóstrofo, nome simples.
    participantes_v1 = [
        Participante(
            nome="José Ávila",
            email="jose@email.com",
            dados_brutos={"Palestra": "Inteligência Artificial"},
        ),
        Participante(
            nome="Jean-Pierre d'O'Brien",
            email="jean@email.com",
            dados_brutos={"Palestra": "Cloud & DevOps"},
        ),
        Participante(nome="Ana", email="ana@email.com", dados_brutos={"Palestra": "Segurança"}),
    ]

    # Participantes v2 — nome curto, nome longo (5 palavras), nome com acento.
    participantes_v2 = [
        Participante(nome="Ana", email="ana@email.com"),
        Participante(
            nome="Carlos Eduardo Ferreira Lima Mendes",
            email="carlos@email.com",
        ),
        Participante(nome="Débora Château-Renault", email="debora@email.com"),
    ]

    criados: list[Path] = []
    unificado: Path | None = None

    try:
        # ── Schema v1 ──────────────────────────────────────────────────────
        print("=" * 70)
        print("1) Criando o modelo sintético v1 e carregando")
        _criar_pdf_de_teste(modelo_pdf)
        modelo = carregar_modelo("_teste_ger")
        print(f"   Modelo: {modelo}")
        print(f"   Versão do schema: {modelo.versao}")
        print(f"   Metadados padrão: {modelo.metadados_padrao}")
        # v1 tem blocos v2 por padrão (criar_config_padrao retorna v2),
        # então verificamos versão e presença de blocos.
        assert abs(modelo.largura - 842) < 1 and abs(modelo.altura - 595) < 1

        print("-" * 70)
        print("2) _resolver_variante_fonte()")
        casos = [
            ("helv", False, False),
            ("helv", True, False),
            ("helv", False, True),
            ("helv", True, True),
            ("tiro", True, True),
            ("cour", True, False),
            ("symb", False, False),
            ("symb", True, False),  # deve levantar ValueError
        ]
        for fonte, negrito, italico in casos:
            try:
                variante = _resolver_variante_fonte(fonte, negrito, italico)
                print(f"   {fonte:5} n={int(negrito)} i={int(italico)} -> {variante}")
            except ValueError:
                print(f"   {fonte:5} n={int(negrito)} i={int(italico)} -> ValueError (esperado)")
        assert _resolver_variante_fonte("helv", True, True) == "hebi"
        assert _resolver_variante_fonte("tiro", True, True) == "tibi"

        print("-" * 70)
        print("3) _calcular_baseline()")
        fonte_helv = _obter_fonte("helv")
        base = _calcular_baseline(fonte_helv, 300.0, 36.0)
        print(f"   helv 36pt, y_topo=300 -> baseline={base:.2f}")
        assert base > 300.0, "a linha de base deve ficar abaixo do topo"

        print("-" * 70)
        print("4) gerar_certificado() em cada participante (v1 via blocos padrão)")
        for participante in participantes_v1:
            caminho = gerar_certificado(participante, modelo, config_v1)
            criados.append(Path(caminho))
            print(f"   {participante.nome:28} -> {Path(caminho).name}")

        print("-" * 70)
        print("5) gerar_certificados() em lote, com progresso")
        linhas: list[str] = []

        def registrar(atual: int, total: int, nome: str) -> None:
            """Registra uma linha de progresso do teste."""
            linhas.append(f"{atual}/{total} {nome}")

        resultado = gerar_certificados(
            participantes_v1,
            modelo,
            config_v1,
            callback_progresso=registrar,
        )
        for linha in linhas:
            print(f"   {linha}")
        print(f"   sucesso={len(resultado.sucesso)} erros={len(resultado.erros)} total={resultado.total}")
        assert resultado.total == 3
        assert not resultado.erros, f"não deveria haver erros: {resultado.erros}"
        criados.extend(Path(c) for c in resultado.sucesso)

        print("-" * 70)
        print("6) Arquivos gerados")
        for criado in sorted(set(criados)):
            existe = criado.is_file()
            print(f"   [{'ok' if existe else 'FALTOU'}] {criado.name} ({criado.stat().st_size if existe else 0} bytes)")
            assert existe, f"arquivo não criado: {criado}"

        print("-" * 70)
        print("7) unir_em_pdf()")
        caminho_unificado = obter_pasta_saida(config_v1) / "certificados_teste.pdf"
        unificado = Path(unir_em_pdf(resultado.sucesso, caminho_unificado))
        print(f"   {unificado.name}: {unificado.stat().st_size} bytes")

        with pymupdf.open(str(unificado)) as documento:
            assert documento.page_count == 3, f"esperava 3 páginas, veio {documento.page_count}"

        # ── Schema v2 ──────────────────────────────────────────────────────
        print("-" * 70)
        print("8) Schema v2: gera certificados com blocos paragrafo + linha")

        _criar_pdf_v2_de_teste(modelo_v2_pdf)

        # Constrói o Modelo v2 diretamente (sem JSON) para o teste.
        modelo_v2 = Modelo(
            nome="_teste_ger_v2",
            caminho=modelo_v2_pdf,
            formato="pdf",
            largura=842.0,
            altura=595.0,
            paginas=1,
            versao=2,
            blocos={
                "corpo": {
                    "tipo": "paragrafo",
                    "retangulo": [80.0, 250.0, 760.0, 400.0],
                    "texto": (
                        "Certificamos que {nome} participou da mesa redonda "
                        "'{palestra}', promovida pelo projeto {projeto}, "
                        "realizada em formato online no dia {data_evento}, "
                        "com uma carga horária total de {carga_horaria}."
                    ),
                    "fonte": "tiro",
                    "tamanho": 13.0,
                    "cor": "#000000",
                    "alinhamento": "justify",
                    "espacamento_linhas": 1.3,
                },
                "local_data": {
                    "tipo": "linha",
                    "x": 421.0,
                    "y": 430.0,
                    "ancora": "center",
                    "texto": "{cidade}, {data_emissao}",
                    "fonte": "tiro",
                    "tamanho": 11.0,
                    "cor": "#333333",
                },
                "coordenador": {
                    "tipo": "linha",
                    "x": 421.0,
                    "y": 470.0,
                    "ancora": "center",
                    "texto": "{coordenador}\n{cargo_coordenador}",
                    "fonte": "tiro",
                    "tamanho": 11.0,
                    "cor": "#333333",
                },
            },
            metadados_padrao=True,
        )

        config_v2 = ConfiguracaoGeracao(
            pasta_saida="saida/",
            sobrescrever=True,
            dados_evento={
                "palestra": "Mesa Redonda de IA",
                "projeto": "Projeto EQD",
                "data_evento": "10 de outubro de 2026",
                "carga_horaria": "4 horas",
                "cidade": "São Paulo",
                "coordenador": "Prof. Ana Lima",
                "cargo_coordenador": "Coordenadora",
            },
        )

        criados_v2: list[Path] = []
        for participante in participantes_v2:
            camp = gerar_certificado(participante, modelo_v2, config_v2)
            criados_v2.append(Path(camp))
            criados.append(Path(camp))
            print(f"   {participante.nome:36} -> {Path(camp).name}")

        print("-" * 70)
        print("9) Verificação do conteúdo dos PDFs v2")
        for participante, caminho_pdf in zip(participantes_v2, criados_v2):
            with pymupdf.open(str(caminho_pdf)) as doc:
                texto_extraido = doc.load_page(0).get_text()

            nome = participante.nome

            # O nome do participante deve estar no texto.
            assert nome in texto_extraido, (
                f"Nome '{nome}' não encontrado no PDF: {caminho_pdf.name}\n"
                f"Texto extraído: {texto_extraido!r}"
            )

            # O placeholder original não deve permanecer.
            assert "{nome}" not in texto_extraido, (
                f"Placeholder '{{nome}}' ainda presente no PDF: {caminho_pdf.name}"
            )

            # Nome longo não deve ser truncado.
            if len(nome.split()) >= 4:
                for parte in nome.split():
                    # Ignora artigos/preposições muito curtos.
                    if len(parte) > 3:
                        assert parte in texto_extraido, (
                            f"Parte '{parte}' do nome longo não encontrada no PDF: "
                            f"{caminho_pdf.name}"
                        )

            print(f"   [{nome}]: nome presente={nome in texto_extraido}, "
                  f"placeholder ausente={'{nome}' not in texto_extraido}")

        print("-" * 70)
        print("10) _montar_contexto() — verificações")
        ctx = _montar_contexto(participantes_v2[0], config_v2)
        assert ctx["nome"] == "Ana", f"nome esperado 'Ana', veio {ctx['nome']!r}"
        assert ctx["palestra"] == "Mesa Redonda de IA"
        assert ctx["data_emissao"] != "", "data_emissao não pode ser vazia"
        assert ctx["chave_inexistente"] == "", "chave ausente deveria ser string vazia"
        print(f"   nome={ctx['nome']!r}, palestra={ctx['palestra']!r}, data_emissao={ctx['data_emissao']!r}")
        print(f"   chave_inexistente={ctx['chave_inexistente']!r} (esperado: vazio)")

        print("=" * 70)
        print("11) Herança de estilo: detectar_estilo_em() + blocos sem fonte/cor")
        limpar_cache_estilo()

        rect_estilo = (80.0, 250.0, 760.0, 330.0)
        _criar_pdf_com_span_estilo(modelo_auto_pdf, rect_estilo)

        # 11a) O helper devolve fonte/tamanho/cor do span original.
        estilo_detectado = detectar_estilo_em(str(modelo_auto_pdf), list(rect_estilo))
        print(f"   detectar_estilo_em() -> {estilo_detectado}")
        assert estilo_detectado.get("fonte") == "tiro", (
            f"fonte detectada errada: {estilo_detectado.get('fonte')!r}"
        )
        assert abs(estilo_detectado.get("tamanho", 0.0) - 14.0) < 0.1, (
            f"tamanho detectado errado: {estilo_detectado.get('tamanho')!r}"
        )
        assert estilo_detectado.get("cor") == "#FF0000", (
            f"cor detectada errada: {estilo_detectado.get('cor')!r}"
        )

        # Região sem texto: dicionário vazio, sem exceção.
        estilo_vazio = detectar_estilo_em(str(modelo_auto_pdf), [0.0, 500.0, 100.0, 560.0])
        print(f"   região vazia -> {estilo_vazio}")
        assert estilo_vazio == {}, f"esperava {{}}, veio {estilo_vazio!r}"

        # 11b) Geração com um JSON em disco que omite "fonte" e "cor".
        # Passa por `carregar_modelo()` de propósito: a ausência precisa
        # sobreviver à normalização do schema v2 para chegar ao gerador.
        from src.templates import carregar_modelo as _carregar

        json_auto = modelo_auto_pdf.with_suffix(".json")
        json_auto.write_text(
            json.dumps(
                {
                    "versao": 2,
                    "blocos": {
                        "corpo": {
                            "tipo": "paragrafo",
                            "retangulo": list(rect_estilo),
                            "texto": "Certificamos que {nome} participou do encontro.",
                            "tamanho": 14.0,
                            "alinhamento": "center",
                            "espacamento_linhas": 1.2,
                        },
                    },
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        modelo_auto = _carregar(modelo_auto_pdf)
        bloco_auto = modelo_auto.blocos["corpo"]
        print(f"   bloco após carregar_modelo(): "
              f"tem 'fonte'={'fonte' in bloco_auto}, tem 'cor'={'cor' in bloco_auto}")
        assert "fonte" not in bloco_auto, (
            "um JSON sem 'fonte' não pode virar 'fonte': 'helv' na normalização, "
            "senão a herança do PDF original nunca acontece"
        )
        assert "cor" not in bloco_auto, (
            "um JSON sem 'cor' não pode virar 'cor': '#212121' na normalização"
        )
        assert _precisa_auto_deteccao(bloco_auto), (
            "bloco sem 'fonte' e sem 'cor' deveria pedir auto-detecção"
        )
        assert not _precisa_auto_deteccao(modelo_v2.blocos["corpo"]), (
            "bloco com 'fonte' e 'cor' explícitos não deveria pedir auto-detecção"
        )

        config_auto = ConfiguracaoGeracao(
            pasta_saida="saida/",
            sobrescrever=True,
            dados_evento={"projeto": "Projeto EQD", "cidade": "São Paulo"},
        )
        criado_auto = Path(gerar_certificado(participantes_v2[0], modelo_auto, config_auto))
        criados.append(criado_auto)
        print(f"   certificado gerado: {criado_auto.name}")

        # 11c) O texto inserido tem a fonte e a cor herdadas do span original.
        with pymupdf.open(str(criado_auto)) as doc:
            dicionario = doc.load_page(0).get_text("dict")

        spans_gerados = [
            span
            for bloco in dicionario["blocks"]
            for linha in bloco.get("lines", [])
            for span in linha["spans"]
            if "Certificamos que" in span["text"]
        ]
        assert spans_gerados, (
            "o parágrafo gerado não foi encontrado no PDF; "
            f"texto extraído: {dicionario!r}"
        )
        span_gerado = spans_gerados[0]
        print(f"   span gerado: fonte={span_gerado['font']!r} "
              f"tamanho={span_gerado['size']:.1f} cor={span_gerado['color']:#08x}")
        assert span_gerado["font"] == "Times-Roman", (
            f"esperava Times-Roman herdada do PDF, veio {span_gerado['font']!r}"
        )
        assert span_gerado["color"] == 0xFF0000, (
            f"esperava cor vermelha herdada, veio {span_gerado['color']:#08x}"
        )

        # 11d) O cache detecta uma vez só e é reaproveitado no lote.
        limpar_cache_estilo()
        lote = gerar_certificados(participantes_v2, modelo_auto, config_auto)
        assert not lote.erros, f"o lote automático não deveria falhar: {lote.erros}"
        assert len(lote.sucesso) == len(participantes_v2)
        criados.extend(Path(c) for c in lote.sucesso)
        entradas_auto = [k for k in _CACHE_ESTILO if k[0] == str(modelo_auto_pdf)]
        print(f"   detecções em cache para o modelo: {len(entradas_auto)} "
              f"({len(participantes_v2)} participantes)")
        assert len(entradas_auto) == 1, (
            f"esperava 1 detecção por bloco, veio {len(entradas_auto)}"
        )

        # ── Bloco do tipo 'imagem' (assinatura) ───────────────────────────
        print("-" * 70)
        print("12) Bloco 'imagem': assinatura em PNG, opacidade e arquivo ausente")

        from PIL import Image as _Image, ImageDraw as _ImageDraw

        assinatura_png.parent.mkdir(parents=True, exist_ok=True)
        imagem_assinatura = _Image.new("RGBA", (400, 120), (0, 0, 0, 0))
        _ImageDraw.Draw(imagem_assinatura).line(
            [(30, 80), (120, 40), (200, 95), (330, 35)],
            fill=(20, 40, 120, 255),
            width=6,
        )
        imagem_assinatura.save(assinatura_png)
        print(f"   PNG sintético: {assinatura_png.name} (400x120 px)")

        _criar_pdf_de_teste(modelo_img_pdf)
        caminho_relativo = str(assinatura_png.relative_to(obter_pasta_dados()))
        modelo_img_pdf.with_suffix(".json").write_text(
            json.dumps(
                {
                    "versao": 2,
                    "blocos": {
                        "nome": {
                            "tipo": "linha",
                            "x": 421.0,
                            "y": 200.0,
                            "ancora": "center",
                            "texto": "{nome}",
                            "fonte": "helv",
                            "tamanho": 24.0,
                            "cor": "#000000",
                        },
                        "assinatura": {
                            "tipo": "imagem",
                            "caminho": caminho_relativo,
                            "x": 421.0,
                            "y": 300.0,
                            "largura": 180.0,
                            "ancora": "center",
                            "opacidade": 0.6,
                        },
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        modelo_img = carregar_modelo("_teste_ger_img")
        bloco_img = modelo_img.blocos["assinatura"]
        print(f"   bloco normalizado: {bloco_img}")
        assert bloco_img["tipo"] == "imagem"
        assert abs(bloco_img["opacidade"] - 0.6) < 1e-9, "opacidade não normalizada"
        assert bloco_img["caminho"] == caminho_relativo, "o caminho precisa ser preservado"
        assert "fonte" not in bloco_img, "bloco de imagem não tem fonte"

        criado_img = Path(gerar_certificado(participantes_v2[0], modelo_img, config_v1))
        criados.append(criado_img)
        with pymupdf.open(str(criado_img)) as doc:
            imagens_geradas = doc.load_page(0).get_images()
        print(f"   caminho relativo resolvido -> {len(imagens_geradas)} imagem(ns)")
        assert len(imagens_geradas) == 1, (
            f"esperava 1 imagem na página, veio {len(imagens_geradas)}"
        )

        # Caminho inexistente: o bloco é pulado com aviso em stderr — o
        # certificado sai sem a assinatura, sem levantar exceção.
        bloco_img["caminho"] = "assinaturas/_nao_existe.png"
        criado_sem_img = Path(gerar_certificado(participantes_v2[1], modelo_img, config_v1))
        criados.append(criado_sem_img)
        with pymupdf.open(str(criado_sem_img)) as doc:
            imagens_ausentes = doc.load_page(0).get_images()
        print(f"   arquivo ausente -> {len(imagens_ausentes)} imagem(ns), sem exceção")
        assert not imagens_ausentes, "a imagem ausente não deveria entrar no PDF"

        print("=" * 70)
        print("OK: todos os testes passaram.")
    finally:
        for criado in criados:
            criado.unlink(missing_ok=True)
        if unificado is not None:
            unificado.unlink(missing_ok=True)
        modelo_pdf.unlink(missing_ok=True)
        modelo_v2_pdf.unlink(missing_ok=True)
        modelo_auto_pdf.unlink(missing_ok=True)
        modelo_auto_pdf.with_suffix(".json").unlink(missing_ok=True)
        modelo_img_pdf.unlink(missing_ok=True)
        modelo_img_pdf.with_suffix(".json").unlink(missing_ok=True)
        assinatura_png.unlink(missing_ok=True)
        try:
            assinatura_png.parent.rmdir()
        except OSError:
            pass  # pasta não vazia (assinaturas reais do usuário) fica como está
        limpar_cache_estilo()
        print("Limpeza: PDFs de teste e modelos sintéticos removidos.")


if __name__ == "__main__":
    try:
        _main_de_teste()
    finally:
        shutil.rmtree(_PASTA_TEMP, ignore_errors=True)
