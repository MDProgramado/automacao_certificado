"""
envio.py
Envio dos certificados pela API do Gmail — um e-mail por pessoa, com o PDF
anexado.

Premissas
---------
    - O e-mail sai da conta Google autorizada NESTE computador, por este
      usuário do Windows. O token fica na pasta de dados do usuário (de
      preferência no Gerenciador de Credenciais do Windows, via `keyring`),
      nunca no repositório nem ao lado do `.exe`.
    - Escopo ÚNICO: `https://www.googleapis.com/auth/gmail.send`. O programa
      só consegue ENVIAR: não lê, não apaga e não lista e-mails. Por isso
      também não consegue descobrir sozinho qual é o endereço da conta — o
      operador informa o seu e-mail, e o "Enviar teste para mim" confirma.
    - `credentials.json` (cliente OAuth do tipo "App para computador",
      criado no Google Cloud) é copiado para a pasta de dados do usuário.
      Fica fora do git (`.gitignore`) e fora do executável.

Segurança do lote
-----------------
    - `send_log.csv` na pasta da execução: e-mail, arquivo, status, id da
      mensagem, horário. Gravado linha a linha; rodar de novo PULA quem já
      tem status "enviado".
    - Pausa entre envios; cancelamento limpo entre um envio e outro (e
      durante as esperas).
    - Nova tentativa automática SÓ quando o Gmail certamente recusou o
      pedido (429, 403 de ritmo, servidor não encontrado, conexão recusada).
      Um 5xx, um tempo esgotado ou uma conexão caída no meio deixam o
      e-mail "incerto": ele pode ter saído. Não é reenviado sozinho (nem na
      retomada); o operador confere a pasta "Enviados" e decide.
    - Contagem das últimas 24 horas (todas as execuções), como o Gmail
      conta: o lote para sozinho ao chegar ao limite seguro (400; o Gmail
      aceita ~500 numa conta comum) e diz a partir de quando volta a caber.
      Se o próprio Gmail avisar que a conta chegou ao limite, o lote também
      para, sem marcar ninguém como erro.

As bibliotecas do Google são importadas só quando usadas: o resto do
programa abre mesmo sem elas.
"""

from __future__ import annotations

import base64
import csv
import email.utils
import http.client
import io
import json
import os
import random
import re
import shutil
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from .caminhos import dados_usuario

ESCOPOS = ["https://www.googleapis.com/auth/gmail.send"]

SUBPASTA_ENVIO = "envio"
ARQUIVO_CREDENCIAIS = "credentials.json"
ARQUIVO_TOKEN = "token_gmail.json"
ARQUIVO_PREFERENCIAS = "preferencias_envio.json"
# Horários dos envios das últimas 24 h (substitui o antigo envios_por_dia.json).
ARQUIVO_CONTAGEM = "envios_recentes.json"
ARQUIVO_LOG = "send_log.csv"
ARQUIVO_LISTA = "lista_envio.csv"

SERVICO_KEYRING = "GeradorCertificados"
USUARIO_KEYRING = "gmail-token"

# Limites em 24 horas CORRIDAS (não por dia do calendário), como o Gmail conta.
LIMITE_GMAIL_DIA = 500
LIMITE_SEGURO_DIA = 400
JANELA_LIMITE = timedelta(hours=24)
PAUSA_PADRAO = 1.0
TENTATIVAS = 5
# O Gmail pediu para esperar mais que isto (s): é o limite da conta, não um
# pico de ritmo — o lote para em vez de ficar esperando.
ESPERA_MAXIMA_REPETIR = 60.0
# send_log.csv preso (aberto no Excel): tentativas e espera entre elas (s).
TENTATIVAS_LOG = 10
ESPERA_LOG = 3.0

STATUS_ENVIADO = "enviado"
STATUS_ERRO = "erro"
STATUS_INCERTO = "incerto"
STATUS_SEM_EMAIL = "sem e-mail"

COLUNAS_LOG = ("email", "arquivo", "status", "id_mensagem", "horario")
COLUNAS_LISTA = ("nome", "email", "palestra", "arquivo")

ASSUNTO_PADRAO = "Seu certificado — {palestra}"
CORPO_PADRAO = (
    "Olá, {nome}!\n\n"
    "Segue em anexo o seu certificado de participação em \"{palestra}\".\n\n"
    "Obrigado pela presença!\n"
)

_PLACEHOLDER = re.compile(r"\{(nome|palestra)\}")


class ErroEnvio(RuntimeError):
    """Problema de configuração do envio, com mensagem para o operador."""


class LimiteDiarioAtingido(ErroEnvio):
    """
    O Gmail recusou o envio porque a conta chegou ao limite dela.

    Atributos:
        libera_em: Quando o Gmail disse que volta a aceitar (hora local), se disse.
    """

    def __init__(self, mensagem: str, libera_em: datetime | None = None) -> None:
        super().__init__(mensagem)
        self.libera_em = libera_em


class EnvioIncerto(ErroEnvio):
    """
    O pedido pode ter chegado ao Gmail, mas a confirmação não voltou (5xx,
    tempo esgotado, conexão caída). Repetir sozinho poderia mandar o mesmo
    e-mail duas vezes.
    """


# ---------------------------------------------------------------------------
# Pastas e arquivos locais
# ---------------------------------------------------------------------------
def pasta_envio() -> Path:
    """`<dados do usuário>/envio/`, criada se preciso."""
    return dados_usuario(SUBPASTA_ENVIO)


def caminho_credenciais() -> Path:
    """Onde o `credentials.json` do cliente OAuth fica guardado."""
    return pasta_envio() / ARQUIVO_CREDENCIAIS


def importar_credenciais(origem: str | Path) -> Path:
    """
    Copia o `credentials.json` baixado do Google Cloud para a pasta de dados.

    Raises:
        ErroEnvio: Se o arquivo não for um cliente OAuth "App para computador".
    """
    origem = Path(origem)
    try:
        conteudo = json.loads(origem.read_text(encoding="utf-8"))
    except (OSError, ValueError) as erro:
        raise ErroEnvio(f"Não foi possível ler '{origem.name}': {erro}") from erro
    if "installed" not in conteudo:
        tipo = next(iter(conteudo), "desconhecido")
        raise ErroEnvio(
            "Este arquivo não é de um cliente OAuth do tipo \"App para computador\" "
            f"(tipo encontrado: {tipo!r}). No Google Cloud, crie as credenciais em "
            "APIs e serviços > Credenciais > Criar credenciais > ID do cliente OAuth > "
            "App para computador, e baixe o JSON."
        )
    destino = caminho_credenciais()
    shutil.copyfile(origem, destino)
    _restringir_permissoes(destino)
    return destino


def _restringir_permissoes(caminho: Path) -> None:
    """
    Deixa o arquivo legível só pelo dono (0600 no Linux/macOS).

    No Windows o `chmod` não controla quem lê: a proteção vem da própria
    pasta `%APPDATA%`, cujo acesso o NTFS já restringe ao usuário.
    """
    try:
        os.chmod(caminho, 0o600)
    except OSError:
        pass


def _ler_json(caminho: Path, padrao: Any) -> Any:
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return padrao


def _gravar_json(caminho: Path, dados: Any) -> None:
    temporario = caminho.with_name(caminho.name + ".tmp")
    temporario.write_text(json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8")
    temporario.replace(caminho)


def carregar_preferencias() -> dict[str, Any]:
    """Assunto, corpo, remetente e pausa da última vez."""
    padrao = {"remetente": "", "assunto": ASSUNTO_PADRAO, "corpo": CORPO_PADRAO, "pausa": PAUSA_PADRAO}
    salvo = _ler_json(pasta_envio() / ARQUIVO_PREFERENCIAS, {})
    if isinstance(salvo, dict):
        # Só valores do tipo certo: um arquivo editado à mão não pode impedir
        # a janela de abrir (a aba de envio lê isto ao ser criada).
        for chave in ("remetente", "assunto", "corpo"):
            if isinstance(salvo.get(chave), str):
                padrao[chave] = salvo[chave]
        try:
            padrao["pausa"] = min(30.0, max(0.0, float(salvo.get("pausa", PAUSA_PADRAO))))
        except (TypeError, ValueError):
            pass
    return padrao


def salvar_preferencias(**valores: Any) -> None:
    atuais = carregar_preferencias()
    atuais.update(valores)
    _gravar_json(pasta_envio() / ARQUIVO_PREFERENCIAS, atuais)


# ---------------------------------------------------------------------------
# Token: keyring (Gerenciador de Credenciais) ou arquivo restrito
# ---------------------------------------------------------------------------
class CofreToken:
    """
    Guarda o token OAuth do usuário.

    Tenta o `keyring` (no Windows, o Gerenciador de Credenciais); se ele não
    existir ou falhar, usa `<dados>/envio/token_gmail.json` com permissão
    restrita. `usar_keyring=False` força o arquivo (testes).
    """

    def __init__(self, usar_keyring: bool = True, pasta: Path | None = None) -> None:
        self._usar_keyring = usar_keyring
        self._pasta = pasta

    @property
    def arquivo(self) -> Path:
        return (self._pasta or pasta_envio()) / ARQUIVO_TOKEN

    def _keyring(self) -> Any:
        if not self._usar_keyring:
            return None
        try:
            import keyring  # noqa: PLC0415 - opcional
        except ImportError:
            return None
        return keyring

    def carregar(self) -> str | None:
        modulo = self._keyring()
        if modulo is not None:
            try:
                valor = modulo.get_password(SERVICO_KEYRING, USUARIO_KEYRING)
                if valor:
                    return valor
            except Exception:  # noqa: BLE001 - cai para o arquivo
                pass
        try:
            return self.arquivo.read_text(encoding="utf-8")
        except OSError:
            return None

    def salvar(self, token_json: str) -> str:
        """Grava o token. Devolve onde ficou ("keyring" ou o caminho do arquivo)."""
        modulo = self._keyring()
        if modulo is not None:
            try:
                modulo.set_password(SERVICO_KEYRING, USUARIO_KEYRING, token_json)
                self.arquivo.unlink(missing_ok=True)
                return "keyring"
            except Exception:  # noqa: BLE001 - cai para o arquivo
                # `carregar` lê o keyring primeiro: um token antigo que
                # ficasse lá esconderia o novo, gravado no arquivo.
                try:
                    modulo.delete_password(SERVICO_KEYRING, USUARIO_KEYRING)
                except Exception:  # noqa: BLE001 - pode não existir
                    pass
        self.arquivo.write_text(token_json, encoding="utf-8")
        _restringir_permissoes(self.arquivo)
        return str(self.arquivo)

    def apagar(self) -> None:
        modulo = self._keyring()
        if modulo is not None:
            try:
                modulo.delete_password(SERVICO_KEYRING, USUARIO_KEYRING)
            except Exception:  # noqa: BLE001 - pode não existir
                pass
        self.arquivo.unlink(missing_ok=True)


def obter_credenciais(
    cofre: CofreToken | None = None,
    autorizar: bool = True,
    abrir_navegador: bool = True,
) -> Any:
    """
    Devolve credenciais válidas do Gmail, renovando ou pedindo autorização.

    Args:
        cofre: Onde o token fica (padrão: keyring/arquivo do usuário).
        autorizar: Se False, não abre o navegador: falha se não houver token.
        abrir_navegador: Repasse para `run_local_server`.

    Raises:
        ErroEnvio: Sem `credentials.json`, ou sem token com `autorizar=False`.
    """
    from google.auth.transport.requests import Request  # noqa: PLC0415
    from google.oauth2.credentials import Credentials  # noqa: PLC0415

    cofre = cofre or CofreToken()
    credenciais = None
    salvo = cofre.carregar()
    if salvo:
        try:
            credenciais = Credentials.from_authorized_user_info(json.loads(salvo), ESCOPOS)
        except (ValueError, KeyError):
            credenciais = None

    if credenciais is not None and credenciais.valid:
        return credenciais
    if credenciais is not None and credenciais.expired and credenciais.refresh_token:
        try:
            credenciais.refresh(Request())
            cofre.salvar(credenciais.to_json())
            return credenciais
        except Exception:  # noqa: BLE001 - token revogado/expirado: autoriza de novo
            credenciais = None

    if not autorizar:
        raise ErroEnvio("Nenhuma conta Google autorizada neste computador.")
    if not caminho_credenciais().exists():
        raise ErroEnvio(
            "Falta o credentials.json do Google Cloud. Use \"Escolher credentials.json...\" "
            "(veja no README como criá-lo)."
        )

    from google_auth_oauthlib.flow import InstalledAppFlow  # noqa: PLC0415

    fluxo = InstalledAppFlow.from_client_secrets_file(str(caminho_credenciais()), ESCOPOS)
    credenciais = fluxo.run_local_server(
        port=0,
        open_browser=abrir_navegador,
        authorization_prompt_message="Abra este endereço para autorizar o envio: {url}",
        success_message="Pronto! O Gerador de Certificados pode enviar e-mails. Pode fechar esta aba.",
        timeout_seconds=300,
    )
    if credenciais is None:
        raise ErroEnvio("A autorização não foi concluída (tempo esgotado ou janela fechada).")
    cofre.salvar(credenciais.to_json())
    return credenciais


def tem_autorizacao(cofre: CofreToken | None = None) -> bool:
    """True se há um token guardado (não testa se ainda vale)."""
    return bool((cofre or CofreToken()).carregar())


def desconectar(cofre: CofreToken | None = None) -> None:
    """Apaga o token deste computador (a autorização no Google continua até revogar lá)."""
    (cofre or CofreToken()).apagar()


def construir_servico(credenciais: Any) -> Any:
    """Cliente da API do Gmail v1."""
    from googleapiclient.discovery import build  # noqa: PLC0415

    return build("gmail", "v1", credentials=credenciais, cache_discovery=False)


# ---------------------------------------------------------------------------
# Mensagem
# ---------------------------------------------------------------------------
@dataclass
class ItemEnvio:
    """Uma pessoa a receber um certificado."""

    nome: str
    email: str
    palestra: str
    arquivo: Path

    def __post_init__(self) -> None:
        self.arquivo = Path(self.arquivo)
        self.email = (self.email or "").strip().lower()
        # Uma célula vazia no lista_envio.csv chega como None.
        self.nome = self.nome or ""
        self.palestra = self.palestra or ""


def preencher(texto: str, item: ItemEnvio) -> str:
    """Troca `{nome}` e `{palestra}`; qualquer outra chave fica como está."""
    valores = {"nome": item.nome, "palestra": item.palestra}
    return _PLACEHOLDER.sub(lambda achado: valores[achado.group(1)], texto)


def montar_mensagem(
    item: ItemEnvio,
    assunto: str,
    corpo: str,
    destinatario: str | None = None,
) -> EmailMessage:
    """
    E-mail UTF-8 com o PDF do certificado anexado.

    O remetente não é definido: o Gmail usa a conta autorizada.

    Args:
        destinatario: Troca o "Para" (usado no teste para mim).
    """
    mensagem = EmailMessage()
    mensagem["To"] = destinatario or item.email
    # Assunto numa linha só: uma palestra com quebra de linha (célula do
    # Excel com Alt+Enter) faria o cabeçalho ser recusado em TODOS os e-mails.
    mensagem["Subject"] = " ".join(preencher(assunto, item).split())
    mensagem.set_content(preencher(corpo, item), charset="utf-8")
    mensagem.add_attachment(
        item.arquivo.read_bytes(),
        maintype="application",
        subtype="pdf",
        filename=item.arquivo.name,
    )
    return mensagem


def corpo_da_api(mensagem: EmailMessage) -> dict[str, str]:
    """`{"raw": ...}` em base64 URL-safe, como a API pede."""
    return {"raw": base64.urlsafe_b64encode(mensagem.as_bytes()).decode("ascii")}


# ---------------------------------------------------------------------------
# Lista da execução e log de envio
# ---------------------------------------------------------------------------
def itens_de_resultado(certificados: list[Any], palestra_evento: str = "") -> list[ItemEnvio]:
    """
    Converte os pares (participante, caminho) da geração em itens de envio.

    A palestra segue a mesma regra do certificado: a do evento (Bloco C)
    vale mais que a da planilha.
    """
    itens = []
    for certificado in certificados:
        participante = certificado.participante
        itens.append(
            ItemEnvio(
                nome=participante.nome,
                email=participante.email,
                palestra=palestra_evento or participante.palestra,
                arquivo=Path(certificado.caminho),
            )
        )
    return itens


def salvar_lista(pasta: str | Path, itens: list[ItemEnvio]) -> Path:
    """Grava `lista_envio.csv` na pasta da execução (para retomar outro dia)."""
    caminho = Path(pasta) / ARQUIVO_LISTA
    with caminho.open("w", encoding="utf-8-sig", newline="") as arquivo:
        escritor = csv.writer(arquivo)
        escritor.writerow(COLUNAS_LISTA)
        for item in itens:
            escritor.writerow([item.nome, item.email, item.palestra, item.arquivo.name])
    return caminho


def carregar_lista(pasta: str | Path) -> list[ItemEnvio]:
    """Lê `lista_envio.csv` de uma execução anterior."""
    pasta = Path(pasta)
    caminho = pasta / ARQUIVO_LISTA
    if not caminho.exists():
        raise ErroEnvio(
            f"'{pasta.name}' não tem {ARQUIVO_LISTA}: escolha uma pasta de execução "
            "gerada por esta versão do programa."
        )
    return [
        ItemEnvio(linha["nome"], linha["email"], linha["palestra"], pasta / linha["arquivo"])
        for linha in _ler_csv(caminho)
        if linha.get("arquivo")
    ]


def _delimitador(cabecalho: str) -> str:
    """"," (como o programa grava) ou ";" (como o Excel em português salva)."""
    return ";" if cabecalho.count(";") > cabecalho.count(",") else ","


def _ler_csv(caminho: Path) -> list[dict[str, str]]:
    """
    Lê um CSV gravado pelo programa, aceitando também o mesmo arquivo depois
    de aberto e salvo no Excel (separador ";" e codificação ANSI).

    Sem isso, um send_log.csv salvo pelo Excel seria lido sem a coluna
    "status": ninguém constaria como enviado e todos receberiam de novo.
    """
    bruto = caminho.read_bytes()
    try:
        texto = bruto.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = bruto.decode("cp1252", errors="replace")
    delimitador = _delimitador(texto.split("\n", 1)[0])
    return list(csv.DictReader(io.StringIO(texto, newline=""), delimiter=delimitador))


def ler_log(pasta: str | Path) -> list[dict[str, str]]:
    caminho = Path(pasta) / ARQUIVO_LOG
    if not caminho.exists():
        return []
    return _ler_csv(caminho)


def ja_enviados(pasta: str | Path) -> set[tuple[str, str]]:
    """Pares (e-mail, nome do arquivo) com status "enviado" no log."""
    return {
        ((linha.get("email") or "").lower(), linha.get("arquivo") or "")
        for linha in ler_log(pasta)
        if linha.get("status") == STATUS_ENVIADO
    }


def _anotar_log(pasta: Path, item: ItemEnvio, status: str, id_mensagem: str, agora: datetime) -> None:
    caminho = pasta / ARQUIVO_LOG
    # Arquivo vazio (o programa caiu logo depois de criá-lo) conta como novo:
    # sem o cabeçalho, a primeira linha viraria cabeçalho na leitura e
    # ninguém mais constaria como enviado — todos receberiam de novo.
    try:
        tamanho = caminho.stat().st_size
    except FileNotFoundError:
        tamanho = 0
    novo = tamanho == 0
    sem_quebra_final = False
    delimitador = ","
    if not novo:
        with caminho.open("rb") as existente:
            # O separador segue o do cabeçalho (";" se o Excel salvou o arquivo).
            delimitador = _delimitador(existente.readline().decode("utf-8", errors="replace"))
            # Uma linha cortada no meio (queda durante a gravação) não pode
            # grudar na próxima.
            existente.seek(-1, os.SEEK_END)
            sem_quebra_final = existente.read(1) not in (b"\n", b"\r")
    with caminho.open("a", encoding="utf-8-sig" if novo else "utf-8", newline="") as arquivo:
        escritor = csv.writer(arquivo, delimiter=delimitador)
        if novo:
            escritor.writerow(COLUNAS_LOG)
        elif sem_quebra_final:
            arquivo.write("\r\n")
        escritor.writerow([item.email, item.arquivo.name, status, id_mensagem, agora.isoformat(timespec="seconds")])
        arquivo.flush()


def _anotar_log_insistindo(pasta: Path, item: ItemEnvio, status: str, id_mensagem: str, agora: datetime) -> None:
    """
    `_anotar_log`, tentando de novo por um tempo se o arquivo estiver preso.

    O caso comum é o send_log.csv aberto no Excel, que trava o arquivo para
    escrita. O e-mail já saiu: desistir de anotar faria a pessoa receber de
    novo na retomada. Por isso espera (o operador fecha o Excel) e, só se
    não der, para o lote dizendo quem ficou sem registro.

    Raises:
        ErroEnvio: Se o log continuar inacessível.
    """
    for tentativa in range(1, TENTATIVAS_LOG + 1):
        try:
            _anotar_log(pasta, item, status, id_mensagem, agora)
            return
        except OSError as erro:
            if tentativa == TENTATIVAS_LOG:
                raise ErroEnvio(
                    f"Não foi possível gravar o {ARQUIVO_LOG} ({erro}). O e-mail para "
                    f"{item.email} ficou como '{status}' mas SEM registro: confira antes de "
                    "enviar de novo. Se o arquivo estiver aberto no Excel, feche-o."
                ) from erro
            # Espera simples (sem cancelamento): o registro vem antes de parar.
            time.sleep(ESPERA_LOG)


def _chave(item: ItemEnvio) -> tuple[str, str]:
    return (item.email, item.arquivo.name)


def incertos(itens: list[ItemEnvio], pasta: str | Path) -> list[ItemEnvio]:
    """
    Itens cujo ÚLTIMO registro no log é "incerto" (e nunca "enviado").

    São e-mails que podem ter saído sem confirmação do Gmail: ficam fora da
    retomada automática até o operador conferir e pedir para reenviar.
    """
    linhas = ler_log(pasta)
    feitos = {
        ((linha.get("email") or "").lower(), linha.get("arquivo") or "")
        for linha in linhas
        if linha.get("status") == STATUS_ENVIADO
    }
    ultimo: dict[tuple[str, str], str] = {}
    for linha in linhas:
        ultimo[((linha.get("email") or "").lower(), linha.get("arquivo") or "")] = linha.get("status") or ""
    return [
        item
        for item in itens
        if item.email and _chave(item) not in feitos and ultimo.get(_chave(item), "").startswith(STATUS_INCERTO)
    ]


def pendentes(itens: list[ItemEnvio], pasta: str | Path, incluir_incertos: bool = False) -> list[ItemEnvio]:
    """
    Itens com e-mail que ainda não constam como enviados.

    Args:
        incluir_incertos: Inclui os "incertos" (ver `incertos`). Sem isso,
            eles ficam de fora: reenviar pode duplicar o e-mail.
    """
    feitos = ja_enviados(pasta)
    duvidosos = set() if incluir_incertos else {_chave(item) for item in incertos(itens, pasta)}
    return [
        item for item in itens
        if item.email and _chave(item) not in feitos and _chave(item) not in duvidosos
    ]


# ---------------------------------------------------------------------------
# Contagem das últimas 24 horas (todas as execuções)
# ---------------------------------------------------------------------------
def _ler_envios(agora: datetime) -> list[datetime]:
    """
    Horários (locais) dos envios dentro da janela de 24 h, do mais antigo
    ao mais novo. Entradas ilegíveis são ignoradas. Horários um pouco "no
    futuro" (relógio acertado para trás depois) continuam contando, por
    segurança; mais de 24 h no futuro é relógio errado e não trava o envio.
    """
    bruto = _ler_json(pasta_envio() / ARQUIVO_CONTAGEM, [])
    if not isinstance(bruto, list):
        return []
    inicio, fim = agora - JANELA_LIMITE, agora + JANELA_LIMITE
    horarios = []
    for valor in bruto:
        try:
            horario = datetime.fromisoformat(str(valor))
        except ValueError:
            continue
        if horario.tzinfo is not None:
            horario = horario.astimezone().replace(tzinfo=None)
        if inicio < horario <= fim:
            horarios.append(horario)
    return sorted(horarios)


def envios_24h(agora: datetime | None = None) -> int:
    """Envios nas últimas 24 horas, somando todas as execuções."""
    return len(_ler_envios(agora or datetime.now()))


def libera_em(limite: int = LIMITE_SEGURO_DIA, agora: datetime | None = None) -> datetime | None:
    """
    Quando volta a caber um envio dentro de `limite` (None se já cabe).

    É o momento em que envios antigos suficientes saem da janela de 24 h.
    """
    horarios = _ler_envios(agora or datetime.now())
    excesso = len(horarios) - limite
    if excesso < 0:
        return None
    return horarios[excesso] + JANELA_LIMITE


def _registrar_envio(agora: datetime) -> int:
    """Anota um envio agora. Guarda só a janela de 24 h: o arquivo não cresce."""
    horarios = _ler_envios(agora)
    horarios.append(agora)
    horarios.sort()
    _gravar_json(pasta_envio() / ARQUIVO_CONTAGEM, [h.isoformat(timespec="seconds") for h in horarios])
    return len(horarios)


# ---------------------------------------------------------------------------
# Envio
# ---------------------------------------------------------------------------
def _status_http(erro: BaseException) -> int | None:
    resposta = getattr(erro, "resp", None)
    status = getattr(resposta, "status", None) or getattr(erro, "status_code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


# Motivos ("reason") que a API do Google usa para "devagar, tente de novo"
# e para "a cota acabou".
_MOTIVOS_RITMO = {"rateLimitExceeded", "userRateLimitExceeded", "concurrentLimitExceeded"}
_MOTIVOS_COTA = {"dailyLimitExceeded", "dailyLimitExceededUnreg", "quotaExceeded"}
_TEXTO_COTA = re.compile(r"(sending|daily)\b.{0,30}\b(limit|quota)|quota exceeded", re.IGNORECASE)
_RETRY_AFTER = re.compile(r"retry after (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z)", re.IGNORECASE)

REPETIR, LIMITE, INCERTO, FALHA = "repetir", "limite", "incerto", "falha"


def _detalhes_http(erro: BaseException) -> tuple[set[str], str]:
    """Motivos (`errors[].reason`) e mensagem de um `HttpError` da API."""
    motivos: set[str] = set()
    detalhes = getattr(erro, "error_details", None)
    if isinstance(detalhes, list):
        motivos |= {str(d["reason"]) for d in detalhes if isinstance(d, dict) and d.get("reason")}
    mensagem = str(getattr(erro, "reason", "") or "")
    try:
        corpo = json.loads(getattr(erro, "content", b"") or b"{}")
        erro_json = corpo.get("error", {}) if isinstance(corpo, dict) else {}
        if isinstance(erro_json, dict):
            mensagem = mensagem or str(erro_json.get("message", ""))
            for item in erro_json.get("errors", []) or []:
                if isinstance(item, dict) and item.get("reason"):
                    motivos.add(str(item["reason"]))
    except (TypeError, ValueError, AttributeError):
        pass
    return motivos, mensagem


def _liberado_em(erro: BaseException, agora: datetime | None = None) -> datetime | None:
    """Quando o Gmail disse para tentar de novo (cabeçalho Retry-After ou "Retry after <data>")."""
    agora = agora or datetime.now()
    resposta = getattr(erro, "resp", None)
    cabecalho = resposta.get("retry-after") if hasattr(resposta, "get") else None
    if cabecalho:
        texto = str(cabecalho).strip()
        if texto.isdigit():
            return agora + timedelta(seconds=int(texto))
        try:
            data = email.utils.parsedate_to_datetime(texto)
            return data.astimezone().replace(tzinfo=None)
        except (TypeError, ValueError):
            pass
    achado = _RETRY_AFTER.search(_detalhes_http(erro)[1])
    if achado:
        data = datetime.fromisoformat(achado.group(1).replace("Z", "+00:00"))
        return data.astimezone().replace(tzinfo=None)
    return None


def classificar_erro(erro: BaseException, agora: datetime | None = None) -> str:
    """
    O que fazer depois de uma falha no envio.

    Returns:
        REPETIR: O Gmail certamente recusou o pedido (429, 403 de ritmo, sem
            DNS, conexão recusada): esperar e tentar de novo não duplica.
        LIMITE: A conta chegou ao limite de envios: parar o lote.
        INCERTO: O pedido pode ter sido aceito sem a resposta voltar (5xx,
            tempo esgotado, conexão caída no meio): não repetir sozinho.
        FALHA: Recusa definitiva deste e-mail (4xx comum, anexo ilegível...).
    """
    status = _status_http(erro)
    if status is not None:
        motivos, mensagem = _detalhes_http(erro)
        if motivos & _MOTIVOS_COTA or _TEXTO_COTA.search(mensagem):
            return LIMITE
        if status == 429 or (status == 403 and motivos & _MOTIVOS_RITMO):
            liberado = _liberado_em(erro, agora)
            agora = agora or datetime.now()
            if liberado is not None and (liberado - agora).total_seconds() > ESPERA_MAXIMA_REPETIR:
                return LIMITE
            return REPETIR
        if status >= 500:
            return INCERTO
        return FALHA
    # Falhas de rede: só as que acontecem ANTES de o pedido sair são seguras.
    if type(erro).__name__ == "ServerNotFoundError" or isinstance(erro, (ConnectionRefusedError, socket.gaierror)):
        return REPETIR
    if isinstance(erro, (OSError, http.client.HTTPException)):  # inclui timeout e conexão caída
        return INCERTO
    return FALHA


def enviar_mensagem(
    servico: Any,
    mensagem: EmailMessage,
    *,
    esperar: Callable[[float], bool],
    tentativas: int = TENTATIVAS,
    ao_esperar: Callable[[int, float, BaseException], None] | None = None,
) -> str:
    """
    Envia uma mensagem; tenta de novo só quando o Gmail certamente recusou.

    Args:
        esperar: Dorme `n` segundos; devolve True se pediram para cancelar.

    Returns:
        str: Id da mensagem no Gmail.

    Raises:
        InterruptedError: Cancelado durante uma espera.
        LimiteDiarioAtingido: A conta chegou ao limite de envios.
        EnvioIncerto: Sem confirmação; o e-mail pode ter saído.
        Exception: O erro da API, se for definitivo ou esgotar as tentativas.
    """
    corpo = corpo_da_api(mensagem)
    for tentativa in range(1, tentativas + 1):
        try:
            resposta = servico.users().messages().send(userId="me", body=corpo).execute()
            return str(resposta.get("id", ""))
        except Exception as erro:  # noqa: BLE001
            tipo = classificar_erro(erro)
            if tipo == LIMITE:
                raise LimiteDiarioAtingido(
                    f"O Gmail recusou o envio: a conta chegou ao limite de e-mails ({descrever_erro(erro)}).",
                    libera_em=_liberado_em(erro),
                ) from erro
            if tipo == INCERTO:
                raise EnvioIncerto(
                    f"Sem confirmação do Gmail ({descrever_erro(erro)}): o e-mail PODE ter saído."
                ) from erro
            if tipo != REPETIR or tentativa == tentativas:
                raise
            espera = min(60.0, 2.0 ** tentativa) + random.uniform(0, 1)
            liberado = _liberado_em(erro)
            if liberado is not None:
                espera = max(espera, min(ESPERA_MAXIMA_REPETIR, (liberado - datetime.now()).total_seconds()))
            if ao_esperar is not None:
                ao_esperar(tentativa, espera, erro)
            if esperar(espera):
                raise InterruptedError("cancelado") from erro
    raise AssertionError("inalcançável")


def descrever_erro(erro: BaseException) -> str:
    """Mensagem curta para o log e para o send_log.csv."""
    if isinstance(erro, ErroEnvio):
        return str(erro)  # já escrita para o operador
    status = _status_http(erro)
    detalhe = getattr(erro, "reason", None) or str(erro) or type(erro).__name__
    texto = f"HTTP {status}: {detalhe}" if status else f"{type(erro).__name__}: {detalhe}"
    return " ".join(texto.split())[:300]


@dataclass
class ResumoEnvio:
    """
    Resultado de `enviar_lote`.

    Atributos:
        incertos: Desta vez, sem confirmação do Gmail (podem ter saído).
        incertos_de_fora: Incertos de tentativas anteriores deixados de fora.
        limite_gmail: O limite veio do próprio Gmail (e não do limite seguro).
        libera_em: Quando volta a caber envio (hora local), se conhecido.
    """

    enviados: int = 0
    erros: list[tuple[ItemEnvio, str]] = field(default_factory=list)
    incertos: list[tuple[ItemEnvio, str]] = field(default_factory=list)
    pulados: int = 0
    sem_email: int = 0
    incertos_de_fora: int = 0
    cancelado: bool = False
    limite_atingido: bool = False
    limite_gmail: bool = False
    libera_em: datetime | None = None
    restantes: int = 0


def enviar_lote(
    servico: Any,
    itens: list[ItemEnvio],
    pasta_log: str | Path,
    assunto: str,
    corpo: str,
    *,
    pausa: float = PAUSA_PADRAO,
    limite_diario: int = LIMITE_SEGURO_DIA,
    cancelar: threading.Event | None = None,
    progresso: Callable[[int, int, ItemEnvio, str], None] | None = None,
    esperar: Callable[[float], bool] | None = None,
    agora: Callable[[], datetime] = datetime.now,
    reenviar_incertos: bool = False,
) -> ResumoEnvio:
    """
    Envia um e-mail por item e anota cada resultado no `send_log.csv`.

    Quem já consta como enviado no log é pulado; quem não tem e-mail também
    (sem linha no log). Para ao cancelar, ao atingir `limite_diario` envios
    nas últimas 24 horas (somando execuções anteriores) ou quando o Gmail
    avisa que a conta chegou ao limite.

    Args:
        progresso: `(feitos, total_pendentes, item, status)` após cada item.
        esperar: Dorme e diz se foi cancelado (padrão: `cancelar.wait`).
        reenviar_incertos: Inclui os "incertos" de tentativas anteriores
            (o operador conferiu a pasta "Enviados" do Gmail).
    """
    pasta = Path(pasta_log)
    pasta.mkdir(parents=True, exist_ok=True)
    cancelar = cancelar or threading.Event()
    if esperar is None:
        def esperar(segundos: float) -> bool:
            return cancelar.wait(segundos)

    caminho_log = pasta / ARQUIVO_LOG
    if caminho_log.exists():
        # Antes do primeiro e-mail: com o log preso (aberto no Excel), nada sai.
        try:
            with caminho_log.open("a", encoding="utf-8"):
                pass
        except OSError as erro:
            raise ErroEnvio(
                f"Não foi possível gravar o {ARQUIVO_LOG} ({erro}). Se ele estiver aberto "
                "no Excel, feche-o e tente de novo."
            ) from erro

    resumo = ResumoEnvio()
    resumo.sem_email = sum(1 for item in itens if not item.email)
    feitos = ja_enviados(pasta)
    resumo.pulados = sum(1 for item in itens if item.email and _chave(item) in feitos)
    fila = pendentes(itens, pasta, incluir_incertos=reenviar_incertos)
    if not reenviar_incertos:
        resumo.incertos_de_fora = len(incertos(itens, pasta))

    for indice, item in enumerate(fila):
        if cancelar.is_set():
            resumo.cancelado = True
            resumo.restantes = len(fila) - indice
            break
        if envios_24h(agora()) >= limite_diario:
            resumo.limite_atingido = True
            resumo.libera_em = libera_em(limite_diario, agora())
            resumo.restantes = len(fila) - indice
            break
        if indice and esperar(pausa):
            resumo.cancelado = True
            resumo.restantes = len(fila) - indice
            break

        try:
            mensagem = montar_mensagem(item, assunto, corpo)
            id_mensagem = enviar_mensagem(servico, mensagem, esperar=esperar)
        except InterruptedError:
            resumo.cancelado = True
            resumo.restantes = len(fila) - indice
            break
        except LimiteDiarioAtingido as erro:
            # Recusado pelo limite: não saiu e não é erro deste e-mail — fica
            # pendente, sem linha no log, para a próxima vez.
            resumo.limite_atingido = resumo.limite_gmail = True
            resumo.libera_em = erro.libera_em
            resumo.restantes = len(fila) - indice
            break
        except EnvioIncerto as erro:
            _anotar_log_insistindo(pasta, item, f"{STATUS_INCERTO}: {erro}", "", agora())
            _contar_envio(agora())  # pode ter saído: conta, por segurança
            resumo.incertos.append((item, str(erro)))
            if progresso:
                progresso(indice + 1, len(fila), item, STATUS_INCERTO)
            continue
        except Exception as erro:  # noqa: BLE001 - anota e segue para o próximo
            descricao = descrever_erro(erro)
            _anotar_log_insistindo(pasta, item, f"{STATUS_ERRO}: {descricao}", "", agora())
            resumo.erros.append((item, descricao))
            if progresso:
                progresso(indice + 1, len(fila), item, STATUS_ERRO)
            continue

        _anotar_log_insistindo(pasta, item, STATUS_ENVIADO, id_mensagem, agora())
        _contar_envio(agora())
        resumo.enviados += 1
        if progresso:
            progresso(indice + 1, len(fila), item, STATUS_ENVIADO)

    return resumo


def _contar_envio(agora: datetime) -> None:
    try:
        _registrar_envio(agora)
    except OSError:
        pass  # a contagem fica uma abaixo; o log, que evita repetir, está certo


def enviar_teste(
    servico: Any,
    item: ItemEnvio,
    meu_email: str,
    assunto: str,
    corpo: str,
    cancelar: threading.Event | None = None,
) -> str:
    """
    Envia o certificado de `item` para o PRÓPRIO operador, marcado [TESTE].

    Não entra no send_log.csv nem conta para o lote (conta no limite de 24 h).

    Args:
        cancelar: Interrompe as esperas entre novas tentativas
            (`InterruptedError`), como no lote.
    """
    if not meu_email or "@" not in meu_email:
        raise ErroEnvio("Informe o seu e-mail para receber o teste.")
    mensagem = montar_mensagem(item, f"[TESTE] {assunto}", corpo, destinatario=meu_email.strip())
    cancelar = cancelar or threading.Event()
    try:
        id_mensagem = enviar_mensagem(servico, mensagem, esperar=cancelar.wait)
    except EnvioIncerto:
        _contar_envio(datetime.now())  # pode ter saído
        raise
    _contar_envio(datetime.now())
    return id_mensagem
