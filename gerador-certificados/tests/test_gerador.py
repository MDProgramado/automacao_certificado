"""Testes de `src/gerador.py`: pares (participante, caminho) e pasta por execução."""

from __future__ import annotations

import re
import unittest
from datetime import datetime
from pathlib import Path

from tests import _ambiente  # noqa: F401  (antes de src)
from src import armazenamento, gerador, templates
from src.dados import Participante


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
        self.assertRegex(pasta.name, r"^\d{4}-\d{2}-\d{2}_\d{4}_teste_unitario$")

    def test_reexecutar_substitui_sem_sufixo(self) -> None:
        modelo = _modelo()
        pessoa = Participante("Carla Teste", "carla@exemplo.com")
        config = gerador.ConfiguracaoGeracao(nome_execucao="reexecucao")
        a = gerador.gerar_certificados([pessoa], modelo, config)
        b = gerador.gerar_certificados([pessoa], modelo, config)
        if a.pasta == b.pasta:  # mesmo minuto: mesma pasta, mesmo arquivo
            self.assertEqual(a.caminhos, b.caminhos)
        self.assertEqual(list(Path(b.pasta).glob("*_2.pdf")), [])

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
