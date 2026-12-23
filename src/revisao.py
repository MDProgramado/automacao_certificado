"""
revisao.py
Conferência da lista antes de gerar: nome que sai no certificado, e-mail e
status de cada pessoa.

Status
------
    ok               — pode gerar e enviar.
    sem e-mail       — certificado pode ser gerado, mas não há para onde
                       enviar. Fica DESMARCADO por padrão (como antes, quando
                       essas linhas eram descartadas), e pode ser corrigido.
    e-mail inválido  — formato não confere (`dados.email_valido`). Fica
                       marcado: o certificado sai, e o envio falharia.
    duplicado        — o mesmo e-mail aparece em outra linha incluída, com
                       outro nome (ou com o mesmo nome na mesma palestra).
                       Antes uma das pessoas era descartada sem aviso; agora
                       as duas ficam, e a revisão avisa. A mesma pessoa em
                       palestras diferentes não é duplicada.

A padronização de nomes ("JOÃO DA SILVA" -> "João da Silva") é opcional e
recalculável: o nome editado à mão numa linha nunca é sobrescrito por ela.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Any

from . import dados
from .dados import COLUNA_NOME_ORIGINAL, Participante

STATUS_OK = "ok"
STATUS_SEM_EMAIL = "sem e-mail"
STATUS_EMAIL_INVALIDO = "e-mail inválido"
STATUS_DUPLICADO = "duplicado"


@dataclass
class LinhaRevisao:
    """
    Uma pessoa na tela de revisão.

    Atributos:
        participante: Participante de origem (dados da planilha).
        nome_original: Nome como veio na planilha.
        nome_final: Nome que sai no certificado.
        email: E-mail (editável).
        incluir: Se entra no lote.
        status: Um dos STATUS_*.
        detalhe: Explicação curta do status.
        nome_editado: True quando o operador digitou o nome à mão.
    """

    participante: Participante
    nome_original: str
    nome_final: str
    email: str
    incluir: bool = True
    status: str = STATUS_OK
    detalhe: str = ""
    nome_editado: bool = False
    _status_inicial: bool = field(default=True, repr=False)

    def para_participante(self) -> Participante:
        """O participante com o nome e o e-mail revisados."""
        return replace(self.participante, nome=self.nome_final, email=self.email)


def _nome_original(participante: Participante) -> str:
    bruto = (participante.dados_brutos or {}).get(COLUNA_NOME_ORIGINAL)
    texto = dados.nome_sem_padronizar(bruto) if bruto is not None else ""
    return texto or participante.nome


def _nome_final(original: str, padronizar: bool) -> str:
    return dados.nome_proprio(original) if padronizar else dados.nome_sem_padronizar(original)


def _mesma_pessoa_outra_palestra(a: LinhaRevisao, b: LinhaRevisao) -> bool:
    """
    Mesmo nome (sem acentos nem caixa) e palestras diferentes.

    É a mesma pessoa com um certificado por palestra: o e-mail repetido é
    esperado e não vira "duplicado" (a mesma regra da deduplicação de
    `dados.tratar_dados`, que mantém essas linhas).
    """
    return (
        dados._normalizar(a.nome_final) == dados._normalizar(b.nome_final)
        and a.participante.palestra != b.participante.palestra
    )


def recalcular(linhas: list[LinhaRevisao], padronizar: bool | None = None) -> None:
    """
    Recalcula nomes (se `padronizar` for dado) e status de todas as linhas.

    Na primeira chamada para uma linha, `incluir` recebe o padrão do status
    (só "sem e-mail" começa desmarcado). Depois disso a escolha do operador
    é respeitada.

    Args:
        linhas: Linhas da revisão (alteradas no lugar).
        padronizar: True/False para refazer os nomes; None mantém.
    """
    if padronizar is not None:
        for linha in linhas:
            if not linha.nome_editado:
                linha.nome_final = _nome_final(linha.nome_original, padronizar)

    por_email: dict[str, list[LinhaRevisao]] = defaultdict(list)
    for linha in linhas:
        linha.email = (linha.email or "").strip().lower()
        if linha.email and (linha.incluir or linha._status_inicial):
            por_email[linha.email].append(linha)

    for linha in linhas:
        if not linha.email:
            linha.status, linha.detalhe = STATUS_SEM_EMAIL, "sem e-mail: o certificado não poderá ser enviado"
        elif not dados.email_valido(linha.email):
            linha.status, linha.detalhe = STATUS_EMAIL_INVALIDO, "confira o e-mail (formato inválido)"
        else:
            outros = [
                o for o in por_email.get(linha.email, [])
                if o is not linha and not _mesma_pessoa_outra_palestra(o, linha)
            ]
            if outros:
                nomes = ", ".join(o.nome_final for o in outros[:3])
                linha.status, linha.detalhe = STATUS_DUPLICADO, f"mesmo e-mail que: {nomes}"
            else:
                linha.status, linha.detalhe = STATUS_OK, ""
        if linha._status_inicial:
            linha.incluir = linha.status != STATUS_SEM_EMAIL
            linha._status_inicial = False


def montar_revisao(participantes: list[Participante], padronizar: bool = True) -> list[LinhaRevisao]:
    """
    Monta as linhas da revisão a partir dos participantes filtrados.

    Args:
        participantes: Participantes que passaram nos filtros da interface.
        padronizar: Aplica a padronização de nomes.

    Returns:
        list[LinhaRevisao]: Uma linha por participante, na mesma ordem.
    """
    linhas = []
    for participante in participantes:
        original = _nome_original(participante)
        linhas.append(
            LinhaRevisao(
                participante=participante,
                nome_original=original,
                nome_final=_nome_final(original, padronizar),
                email=participante.email,
            )
        )
    recalcular(linhas)
    return linhas


def editar(linha: LinhaRevisao, nome: str | None = None, email: str | None = None) -> None:
    """
    Aplica uma correção feita pelo operador numa linha.

    Corrigir o e-mail de uma linha "sem e-mail" a inclui no lote.
    """
    if nome is not None and nome.strip() and nome.strip() != linha.nome_final:
        linha.nome_final = dados.nome_sem_padronizar(nome)
        linha.nome_editado = True
    if email is not None:
        novo = email.strip().lower()
        if novo != linha.email:
            if not linha.email and novo:
                linha.incluir = True
            linha.email = novo


def resumo(linhas: list[LinhaRevisao]) -> dict[str, Any]:
    """Contagens para o rodapé da revisão."""
    incluidas = [linha for linha in linhas if linha.incluir]
    return {
        "total": len(linhas),
        "incluidos": len(incluidas),
        "sem_email": sum(1 for linha in linhas if linha.status == STATUS_SEM_EMAIL),
        "invalidos": sum(1 for linha in linhas if linha.status == STATUS_EMAIL_INVALIDO),
        "duplicados": sum(1 for linha in linhas if linha.status == STATUS_DUPLICADO),
    }


def participantes_confirmados(linhas: list[LinhaRevisao]) -> list[Participante]:
    """Os participantes marcados para gerar, com nome e e-mail revisados."""
    return [linha.para_participante() for linha in linhas if linha.incluir]


def nome_mais_longo(linhas: list[LinhaRevisao]) -> str:
    """Nome incluído mais longo: o exemplo que mais testa o espaço do modelo."""
    candidatos = [linha.nome_final for linha in linhas if linha.incluir] or [
        linha.nome_final for linha in linhas
    ]
    return max(candidatos, key=len) if candidatos else "Nome de Exemplo"
