"""Testes de `src/dados.py` (dados fictícios)."""

from __future__ import annotations

import unittest

from tests import _ambiente  # noqa: F401  (antes de src)
from src import dados
from src.dados import PALESTRA_UNICA, Participante


class TestColunaDeEmailVazia(unittest.TestCase):
    def test_ninguem_preencheu_o_email(self) -> None:
        # A coluna existe mas está toda vazia: antes a planilha era recusada
        # com "não foi possível identificar a coluna de e-mail".
        caminho = _ambiente.escrever_csv(
            "email_vazio.csv", "Nome completo,E-mail,Presença", ["Ana Teste,,Sim", "Beto Teste,,Sim"]
        )
        tratado = dados.tratar_dados(dados.carregar_csv(caminho), manter_sem_email=True)
        participantes = [Participante.from_row(linha) for _, linha in tratado.iterrows()]
        self.assertEqual([(p.nome, p.email) for p in participantes], [("Ana Teste", ""), ("Beto Teste", "")])
        # Sem manter quem não tem e-mail, sobra ninguém (e não um erro de coluna).
        self.assertEqual(len(dados.tratar_dados(dados.carregar_csv(caminho))), 0)

    def test_sem_coluna_de_email_continua_erro(self) -> None:
        caminho = _ambiente.escrever_csv("sem_email.csv", "Nome completo,Cidade", ["Ana Teste,Recife"])
        with self.assertRaises(KeyError):
            dados.tratar_dados(dados.carregar_csv(caminho), manter_sem_email=True)


class TestPalestraDoParticipante(unittest.TestCase):
    def test_planilha_com_duas_palestras(self) -> None:
        caminho = _ambiente.escrever_csv(
            "duas_palestras.csv",
            "Nome completo,E-mail,Palestra",
            [
                "Ana Teste,ana@exemplo.com,Inteligência Artificial",
                "Beto Teste,beto@exemplo.com,Python para Todos",
                "Ana Teste,ana@exemplo.com,Python para Todos",
            ],
        )
        tratado = dados.tratar_dados(dados.carregar_csv(caminho))
        participantes = [Participante.from_row(linha) for _, linha in tratado.iterrows()]

        self.assertEqual(
            [(p.nome, p.palestra) for p in participantes],
            [
                ("Ana Teste", "Inteligência Artificial"),
                ("Beto Teste", "Python para Todos"),
                ("Ana Teste", "Python para Todos"),
            ],
        )
        self.assertEqual(
            dados.listar_palestras(tratado), ["Inteligência Artificial", "Python para Todos"]
        )

    def test_planilha_sem_coluna_de_palestra_devolve_vazio(self) -> None:
        caminho = _ambiente.escrever_csv(
            "sem_palestra.csv", "Nome completo,E-mail", ["Ana Teste,ana@exemplo.com"]
        )
        tratado = dados.tratar_dados(dados.carregar_csv(caminho))
        self.assertEqual(dados.listar_palestras(tratado), [PALESTRA_UNICA])
        participante = Participante.from_row(tratado.iloc[0])
        self.assertEqual(participante.palestra, "")

    def test_participante_montado_a_mao(self) -> None:
        # Sem `from_row`: a coluna é descoberta pelos rótulos de dados_brutos.
        p = Participante("Ana", "a@exemplo.com", {"Nome": "Ana", "Qual palestra?": "IA"})
        self.assertEqual(p.palestra, "IA")
        self.assertEqual(Participante("Ana").palestra, "")
        self.assertEqual(Participante("Ana", dados_brutos={"_palestra": PALESTRA_UNICA}).palestra, "")


if __name__ == "__main__":
    unittest.main()
