"""Testes de `src/gerador.py`: pares (participante, caminho) e pasta por execução."""

from __future__ import annotations

import re
import threading
import unittest
from datetime import datetime
from pathlib import Path

from tests import _ambiente  # noqa: F401  (antes de src)
from src import armazenamento, gerador, templates
from src.dados import Participante
from src.trava_pdf import TRAVA_PDF


def _modelo():
    pasta = armazenamento.obter_pasta_modelos()
    nomes = templates.listar_modelos()
    if not nomes:
        armazenamento.garantir_modelo_exemplo()
        nomes = templates.listar_modelos()
    return templates.carregar_modelo(pasta / nomes[0])


class TestResultadoGeracao(unittest.TestCase):
    def test_pares_e_compatibilidade(self) -> None:
        modelo = _modelo()
        pessoas = [
            Participante("Ana Teste", "ana@exemplo.com"),
            Participante("Beto Teste", "beto@exemplo.com"),
        ]
        config = gerador.ConfiguracaoGeracao(dados_evento={"palestra": "Teste Unitário"})
        resultado = gerador.gerar_certificados(pessoas, modelo, config)

        self.assertEqual(resultado.erros, [])
        self.assertEqual([item.participante for item in resultado.sucesso], pessoas)
        self.assertEqual(resultado.caminhos, [item.caminho for item in resultado.sucesso])
        # Compatibilidade: cada item ainda funciona como caminho.
        self.assertTrue(all(Path(item).is_file() for item in resultado.sucesso))
        self.assertEqual(str(resultado.sucesso[0]), resultado.caminhos[0])
        unido = gerador.unir_em_pdf(resultado.sucesso, Path(resultado.pasta) / "_unido.pdf")
        self.assertTrue(Path(unido).is_file())

        pasta = Path(resultado.pasta)
        self.assertEqual(pasta.parent, armazenamento.obter_pasta_saida_padrao())
        self.assertRegex(pasta.name, r"^\d{4}-\d{2}-\d{2}_\d{4}_teste_unitario(_\d+)?$")

    def test_reexecutar_usa_pasta_nova(self) -> None:
        # Mesmo minuto: antes os dois lotes dividiam a pasta (e o send_log.csv
        # do primeiro fazia o envio do segundo pular quem já tinha recebido).
        modelo = _modelo()
        pessoa = Participante("Carla Teste", "carla@exemplo.com")
        config = gerador.ConfiguracaoGeracao(nome_execucao="reexecucao")
        a = gerador.gerar_certificados([pessoa], modelo, config)
        b = gerador.gerar_certificados([pessoa], modelo, config)
        self.assertNotEqual(a.pasta, b.pasta)
        self.assertEqual(len(list(Path(b.pasta).glob("*.pdf"))), 1)
        self.assertEqual(list(Path(b.pasta).glob("*_2.pdf")), [])

    def test_pasta_execucao_ganha_sufixo_no_mesmo_minuto(self) -> None:
        config = gerador.ConfiguracaoGeracao(nome_execucao="mesmo minuto")
        momento = datetime(2031, 1, 2, 3, 4)
        primeira = gerador.criar_pasta_execucao(config, momento)
        segunda = gerador.criar_pasta_execucao(config, momento)
        terceira = gerador.criar_pasta_execucao(config, momento)
        self.assertEqual(primeira.name, "2031-01-02_0304_mesmo_minuto")
        self.assertEqual(segunda.name, "2031-01-02_0304_mesmo_minuto_2")
        self.assertEqual(terceira.name, "2031-01-02_0304_mesmo_minuto_3")

    def test_cancelar_devolve_o_que_ja_foi_gerado(self) -> None:
        class Parar(BaseException):
            pass

        def progresso(atual: int, total: int, nome: str) -> None:
            if atual == 2:
                raise Parar()

        pessoas = [Participante(f"Pessoa {n} Teste", f"p{n}@exemplo.com") for n in range(1, 5)]
        config = gerador.ConfiguracaoGeracao(nome_execucao="cancelado")
        with self.assertRaises(Parar) as contexto:
            gerador.gerar_certificados(pessoas, _modelo(), config, callback_progresso=progresso)
        parcial = contexto.exception.resultado_parcial
        self.assertEqual([item.participante for item in parcial.sucesso], pessoas[:2])
        self.assertTrue(Path(parcial.pasta).is_dir())

    def test_trava_pdf_livre_entre_certificados(self) -> None:
        # Uma prévia pedida no meio do lote espera um certificado, não o lote.
        livre: list[bool] = []

        def tentar() -> None:
            conseguiu = TRAVA_PDF.acquire(timeout=5)
            livre.append(conseguiu)
            if conseguiu:
                TRAVA_PDF.release()

        def progresso(atual: int, total: int, nome: str) -> None:
            outra = threading.Thread(target=tentar)
            outra.start()
            outra.join()

        pessoas = [Participante("Dora Teste", "d@exemplo.com"), Participante("Eli Teste", "e@exemplo.com")]
        gerador.gerar_certificados(
            pessoas, _modelo(), gerador.ConfiguracaoGeracao(nome_execucao="trava"), callback_progresso=progresso
        )
        self.assertEqual(livre, [True, True])

    def test_nome_pasta_execucao(self) -> None:
        config = gerador.ConfiguracaoGeracao(dados_evento={"palestra": "Mesa: IA & Ética"})
        nome = gerador.nome_pasta_execucao(config, datetime(2026, 3, 4, 5, 6))
        self.assertEqual(nome, "2026-03-04_0506_mesa_ia_etica")
        self.assertTrue(
            re.fullmatch(r".+_certificados", gerador.nome_pasta_execucao(gerador.ConfiguracaoGeracao()))
        )

    def test_palestra_do_evento_vence_a_da_planilha(self) -> None:
        pessoa = Participante("Ana", "a@exemplo.com", {"Palestra": "Da Planilha"})
        com_evento = gerador._montar_contexto(
            pessoa, gerador.ConfiguracaoGeracao(dados_evento={"palestra": "Do Evento"})
        )
        sem_evento = gerador._montar_contexto(pessoa, gerador.ConfiguracaoGeracao())
        self.assertEqual(com_evento["palestra"], "Do Evento")
        self.assertEqual(sem_evento["palestra"], "Da Planilha")


if __name__ == "__main__":
    unittest.main()
