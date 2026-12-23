# Gerador de Certificados

> Automação desktop para emissão em lote de certificados de eventos e
> palestras, a partir da planilha de inscritos exportada do Google Forms.
> Da planilha aos PDFs prontos, com prévia, conferência antes do lote,
> cancelamento e envio opcional pelo Gmail.

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![PyMuPDF](https://img.shields.io/badge/PDF-PyMuPDF-00447C)
![Plataforma](https://img.shields.io/badge/plataforma-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey)
![Status](https://img.shields.io/badge/status-em%20produção-brightgreen)
[![CI](https://github.com/MDProgramado/automacao_certificado/actions/workflows/ci.yml/badge.svg)](https://github.com/MDProgramado/automacao_certificado/actions/workflows/ci.yml)

**Resultado real:** 50 certificados emitidos para o projeto EQD. À mão, isso levava
cerca de 10 horas; com o programa, cerca de 5 minutos, já com o envio por e-mail.

---

## Índice

- [O problema](#o-problema)
- [Resultados](#resultados)
- [O que o programa faz](#o-que-o-programa-faz)
- [Destaques de engenharia](#destaques-de-engenharia)
- [Arquitetura](#arquitetura)
- [Fluxo completo da aplicação](#fluxo-completo-da-aplicação)
- [Decisões técnicas](#decisões-técnicas)
- [Funcionalidades](#funcionalidades)
  - [Pipeline de dados da planilha](#pipeline-de-dados-da-planilha)
  - [Motor de templates (v1 e v2)](#motor-de-templates-v1-e-v2)
  - [Geração em lote: progresso, cancelamento e segurança](#geração-em-lote-progresso-cancelamento-e-segurança)
  - [Camada de armazenamento](#camada-de-armazenamento)
- [Qualidade de código](#qualidade-de-código)
- [Testes](#testes)
- [Stack](#stack)
- [Início rápido](#início-rápido)
- [Como construir o executável](#como-construir-o-executável)
- [Formato da planilha](#formato-da-planilha)
- [Preparar o modelo: marcadores entre colchetes](#preparar-o-modelo-marcadores-entre-colchetes)
- [Enviar por e-mail (Gmail)](#enviar-por-e-mail-gmail)
- [Onde ficam os arquivos](#onde-ficam-os-arquivos)
- [Estrutura do projeto](#estrutura-do-projeto)
- [Limitações conhecidas e roadmap](#limitações-conhecidas-e-roadmap)
- [Licença](#licença)

---

## O problema

Um projeto de eventos acadêmicos — o **Educação Química em Debate (EQD)**,
do Instituto de Química da UFBA — recebe as inscrições pelo Google Forms.
Ao final de cada parada, alguém precisa emitir
um certificado por participante, com nome, palestra, data e carga horária,
sobre um modelo institucional.

Fazer isso à mão é lento e propenso a erro. Fazer com uma macro de planilha
é frágil. Este projeto resolve o problema de ponta a ponta: **lê a planilha
como ela sai do Forms, limpa e valida os dados, escreve sobre o modelo PDF e
salva um certificado por pessoa** — com prévia antes do lote e cancelamento
durante.

Já foi usado em produção para gerar certificados reais das paradas do EQD.

---

## Resultados

- **50 certificados reais** emitidos para participantes do EQD.
- **Antes:** cerca de 10 horas de trabalho à mão.
- **Agora:** cerca de 5 minutos, já com o envio por e-mail.

Testes automatizados, rodados na CI a cada PR (Linux com Python 3.10 e 3.13,
e Windows com Python 3.13): 65 testes unitários e o teste de fumaça de 8
etapas.

---

## O que o programa faz

1. **Lê a planilha** (CSV ou XLSX), detectando automaticamente encoding
   (`utf-8-sig`, `utf-8`, `latin-1`) e separador (`,` ou `;`).
2. **Limpa e valida os dados**: remove linhas sem nome e repetições exatas
   da mesma pessoa (e-mail + palestra + nome), padroniza a escrita dos nomes
   (opcional), valida o formato do e-mail e filtra por presença.
3. **Importa o modelo por marcadores**: no PDF padrão, os campos são
   escritos entre colchetes (`[Nome do Participante]`); o programa os
   encontra, sugere o campo de cada um e guarda o mapeamento sozinho.
4. **Gera em lote**: um PDF por participante, com barra de progresso,
   log detalhado e botão de cancelamento.
5. **Deixa conferir antes**: antes do lote, a janela "Conferir antes de
   gerar" mostra a frase do certificado com o nome mais longo e a tabela
   nome na planilha → nome no certificado, e-mail e status (ok / sem e-mail
   / e-mail inválido / duplicado), com correção na hora. Há também a
   pré-visualização de 1 ou 5 certificados e o editor visual de campos.
6. **Organiza cada execução**: cada lote vai para
   `saida/AAAA-MM-DD_HHMM_<evento>/`; um segundo lote no mesmo minuto vai
   para `..._2/` (nunca mistura PDFs nem o `send_log.csv` de dois lotes). Dentro
   do lote, o sufixo `_2` no arquivo só aparece para duas pessoas diferentes
   com o mesmo nome.
7. **Envia por e-mail (opcional)**: um e-mail por pessoa, com o PDF anexado,
   pela API do Gmail da conta autorizada no computador — com teste para si
   mesmo, confirmação, registro `send_log.csv` e retomada.
8. **Cuida da primeira execução**: cria um modelo de exemplo embutido
   quando a pasta de modelos está vazia, abre uma janela de boas-vindas
   com os três passos (uma única vez, lembrada por um marcador) e traz
   uma janela de Ajuda completa no botão do cabeçalho.

---

## Destaques de engenharia

O que separa este projeto de um script que "só funciona no meu computador":

- **Arquitetura em camadas com regra de dependência explícita**
  (`gui → {dados, templates, gerador} → armazenamento`). Nenhum módulo de
  negócio conhece Tkinter — a interface é apenas um consumidor.
- **Thread-safety por contrato**: o worker nunca toca em um widget; a UI nunca
  bloqueia. A comunicação é unidirecional, via `queue.Queue` + `after()`.
- **Padrão de cancelamento corrigido**: `CancelarGeracao(BaseException)`
  atravessa o `except Exception` que protege o callback do gerador — é o tipo
  de detalhe que costuma quebrar em produção e foi resolvido de propósito.
- **Zero binários externos**: PyMuPDF substituiu `reportlab` + `pypdfium2` +
  `pdf2image`/poppler. Um `pip install` e roda, inclusive no Python 3.13.
- **Resiliência de I/O**: nunca sobrescreve arquivos (sufixo `_2`, `_3`...),
  remove PDF parcial em falha, `finally: close()` em toda abertura, e
  remoção com retries no smoke test (Windows/OneDrive/antivírus seguram
  arquivos).
- **Tipagem forte**: `from __future__ import annotations`, dataclasses,
  `X | None`, generics e docstrings com `Args`/`Returns`/`Raises`.
- **Tratamento de erros em 3 camadas**: traceback no log → `messagebox`
  amigável → `stderr` como fallback, com códigos de saída documentados
  (`0`/`1`/`130`).
- **Pre-flight check**: antes de abrir a janela, `_validar_ambiente()`
  confere 14 funções, TkVersion e `ImageTk` e lista o que falta em linguagem
  humana — em vez de um `ImportError` no meio da tela.
- **Mensagens de erro acionáveis**: quando falta uma coluna, o erro lista
  *as colunas encontradas* **e** *os rótulos aceitos*, para o usuário
  corrigir sem abrir o código.
- **Teste de fumaça de 8 etapas**, sem dependências de teste, com exit code
  `0`/`1` — pronto para CI.

---

## Arquitetura

```
                        ┌──────────────────────────────┐
                        │            main.py           │
                        │  logging · pastas · erros    │
                        │     códigos de saída         │
                        └──────────────┬───────────────┘
                                       │ cria
                                       ▼
        ┌─────────────────────────────────────────────────────┐
        │                    src/gui.py                       │
        │   Aba "Gerar Certificados"   │  Aba "Editar Template"│
        │   (4 blocos + log)           │  (editor visual)      │
        └───────┬───────────────┬──────┴──────────┬────────────┘
                │               │                 │   apenas consome
   ┌────────────▼───┐   ┌───────▼──────┐   ┌──────▼────────┐
   │  src/dados.py  │   │src.templates │   │  src/gerador  │
   │  ler CSV/XLSX  │   │ modelos, JSON│   │ escrever PDFs │
   │  limpar/dedup  │   │ fontes, prév.│   │ lote, união   │
   │  presença      │   │ v1 e v2      │   │ progresso     │
   └───────┬────────┘   └──────┬───────┘   └──────┬────────┘
           │                   │                   │
           └───────────────────┴───────┬───────────┘
                                       ▼
                        ┌──────────────────────────────┐
                        │      src/armazenamento.py    │
                        │  caminhos graváveis          │
                        │  pasta do usuário · migração │
                        └──────────────────────────────┘
```

**Regra de dependência:** `gui` importa os módulos de negócio; os módulos de
negócio importam apenas `armazenamento`. Nenhum deles importa `tkinter`.
Isso permite rodar cada etapa isoladamente pela linha de comando
(`python -m src.dados`, `python -m src.gerador`) e é o que viabiliza os
testes headless.

---

## Fluxo completo da aplicação

```
python main.py
   │
   ├─ logging configurado (INFO; DEBUG com GERADOR_DEBUG=1)
   ├─ pasta de dados criada/migrada (armazenamento)
   ├─ _validar_ambiente()  →  checagem prévia de 14 dependências
   └─ GUI (ttk.Notebook, 2 abas)
        │
        ├── ABA 1 · Gerar Certificados
        │    1. Fonte de dados ──► thread de carga
        │         carregar_csv()   → encoding + separador detectados
        │         tratar_dados()   → strip, dedup, nome por extenso, presença
        │         fila de eventos  → seletor de palestras + contadores
        │
        │    2. Seleção ── palestra · modelo (importar/miniatura) ·
        │                  filtro "assistiu completo"
        │
        │    3. Dados do evento ── data por extenso, carga horária,
        │         coordenador, assinatura (imagem)  → config_evento.json
        │
        │    4. Geração ──► snapshot (deepcopy do modelo)
        │                      │
        │                      ▼
        │                   thread worker
        │                      │  por participante:
        │                      │   open(modelo) → máscara → spans colidentes
        │                      │   removidos → escrita v1/v2 → save(deflate)
        │                      │   → saida/certificado_<slug>.pdf
        │                      ▼
        │                   fila: progresso | concluído | cancelado | erro
        │
        └── ABA 2 · Editar Template
             campo → X/Y/tamanho/cor/âncora/máscara → prévia ao vivo
             → Aplicar · Salvar no JSON · Restaurar padrão
```

**Contrato de concorrência** (o ponto mais delicado do app):

```
worker (thread)  ──fila.put(...)──►  queue.Queue  ──self.after(100ms)──►  UI (main thread)
```

- A worker **nunca** escreve em um widget.
- A UI **nunca** bloqueia: carga e geração rodam fora da thread principal.
- A worker opera sobre um **snapshot** (`deepcopy` do modelo + `replace` da
  config) — o usuário pode mexer na interface durante a geração sem corromper
  o lote.

---

## Decisões técnicas

| Decisão | Alternativa descartada | Por quê |
|---|---|---|
| **PyMuPDF** para PDF | `reportlab` + `pypdfium2` + `pdf2image` | Os templates **já são** PDFs e a saída também. O PyMuPDF entrega leitura em pontos, escrita de texto e rasterização num único pacote, com wheels para Python 3.13 e **sem binários externos** (poppler). |
| **Tkinter/ttk** | Flask/web, PyQt | Desktop offline, zero dependência de instalação (vem com o Python), distribuível como `.exe`. Tema `clam` por previsibilidade entre sistemas. |
| **pandas + openpyxl** | `csv` da stdlib | Detecção de colunas por rótulo normalizado, `groupby`/`agg` do resumo de presença, leitura de `.xlsx`. |
| **JSON ao lado do PDF** | Banco de dados | O modelo é um artefato portátil: PDF + `.json` com as posições. Copiar dois arquivos leva o template inteiro para outra máquina. |
| **Pasta de dados do usuário** | Gravar no diretório do projeto | Essencial para distribuir como `.exe`: o PyInstaller extrai para um temp a cada start — nada ao lado do executável sobrevive. |
| **Cancelamento via `BaseException`** | Flag booleana | O gerador protege o callback de progresso com `except Exception`; uma flag seria engolida. `BaseException` atravessa essa barreira de propósito. |
| **Smoke test sem pytest** | pytest | O teste precisa rodar com o mesmo `requirements.txt` do programa — um runner a menos, zero fricção para quem só quer verificar. |

---

## Funcionalidades

### Pipeline de dados da planilha

`src/dados.py` — a etapa que mais evoluiu, porque planilha do mundo real é
suja:

- **Detecção de formato**: encoding (`utf-8-sig` → `utf-8` → `latin-1`) e
  separador (`,` → `;`, com retry) testados por tentativa, não por chute.
- **Detecção de colunas por rótulo normalizado**: acentos, maiúsculas e
  pontuação são ignorados, com fallback por substring e pontuação de chaves.
  Ausência de coluna gera erro listando o que foi encontrado **e** o que é
  aceito.
- **Higiene**: descarte de colunas vazias, `strip` geral, remoção de linhas
  sem nome ou e-mail.
- **Normalização de nomes**: `"JOÃO DA SILVA"` → `"João da Silva"`, com as
  partículas `de/da/do/das/dos/e` e contrações (`d'`) tratadas.
- **Deduplicação** por (e-mail, palestra), mantendo a primeira ocorrência.
- **Filtro de presença**: `sim`, `s`, `yes`, `y`, `true`, `1` — com
  degradação elegante: se a planilha não tem coluna de presença, o filtro é
  ignorado e todos recebem.
- **Planilha de palestra única**: o seletor some e o nome vem do formulário
  de dados do evento.

### Motor de templates (v1 e v2)

Dois schemas de metadados, ambos salvos em `.json` ao lado do PDF:

- **v1 — `campos`**: posições pontuais `(x, y)` com âncora, fonte, tamanho e
  cor, escritas com `insert_text`. A `y` é o topo da linha, convertida para
  baseline com `ASCENDER_FALLBACK = 0.8` (valor medido para
  Times/Helvetica/Arial).
- **v2 — `blocos`** (padrão atual): tipos `paragrafo` (retângulo + wrap e
  justificação via `insert_textbox`), `linha` e `imagem` (assinatura ou
  logotipo, com opacidade).
- **Placeholders** (`{nome}`, `{palestra}`, `{data_evento}`,
  `{carga_horaria}`, `{coordenador}`...): chave ausente vira string vazia,
  nunca `KeyError` no meio de um lote.
- **Herança de estilo**: bloco sem fonte/cor herda o estilo do span
  original do PDF na mesma região — com memoização (`CacheEstilo`), um lote
  de N participantes custa **uma única varredura** do template.
- **Máscara inteligente**: retângulo branco antes de escrever **e** remoção
  automática dos spans colidentes (com 4 pt de folga) — resolve o clássico
  bug de texto duplicado por cima do modelo.
- **Edição visual**: a aba *Editar Template* ajusta posição, tamanho, cor,
  âncora, alinhamento e máscara com prévia imediata, e grava no JSON.

### Geração em lote: progresso, cancelamento e segurança

- **Prévia antes do lote**: `Pré-visualizar 1` ou `Prévia aleatória (5)` —
  esta última ordenada por tamanho de nome, para pegar os casos extremos de
  quebra de linha.
- **Barra de progresso + log por nível** (`ℹ ✓ ⚠ ✗` com cores), alimentado
  pela fila de eventos.
- **Cancelamento seguro**: a exceção chega ao worker, o certificado em
  andamento termina, os já gravados ficam na pasta da execução — com
  `lista_envio.csv`, então o lote parcial também pode ser enviado.
- **Uma tarefa de PDF por vez** (`src/trava_pdf.py`): o PyMuPDF não aceita
  duas threads; prévia, miniatura, otimização, análise e geração dividem uma
  trava (a geração a solta entre um certificado e outro).
- **Idempotência**: nunca sobrescreve — sufixo `_2`, `_3`... — então rodar o
  lote duas vezes não apaga o primeiro.
- **Saída otimizada**: `save(garbage=3, deflate=True)`; nomes sanitizados
  sem acento; união em PDF único (`unir_em_pdf`) que remove o parcial em
  falha e bloqueia destino = entrada.

### Camada de armazenamento

Todo caminho gravável passa por `src/armazenamento.py`, que centraliza:

- A pasta de dados por sistema operacional (`%APPDATA%`, `~/Library/...`,
  `~/.config/...`, fallback `~/.gerador_certificados/`).
- Subpastas `modelos/`, `saida/`, `fontes/`, `assinaturas/`.
- **Migração não-destrutiva** do modo antigo: `templates/` é copiado para a
  pasta de dados e *renomeado* para `templates_backup_migrado/` — nada é
  apagado.
- Persistência de `config_evento.json` e de arquivos recentes.

O comentário no topo do arquivo documenta **por que** essa camada existe
(PyInstaller extrai para temp a cada start) — decisões explicadas no código,
não só na cabeça de quem escreveu.

---

## Qualidade de código

| Prática | Onde |
|---|---|
| Dataclasses de domínio (`ConfiguracaoGeracao`, `ResultadoGeracao`) | `src/gerador.py` |
| Docstrings com `Args`/`Returns`/`Raises` | todos os módulos `src/` |
| Import tardio de Tkinter só no caminho de erro | `main.py` |
| `finally: documento.close()` em toda abertura de PDF | `src/gerador.py` |
| `# noqa: BLE001` **com justificativa** onde a exceção é engolida de propósito | `src/gerador`, `src/gui.py` |
| Cache de estilo memoizado no lote | `src/gerador.py` |
| Erros com colunas encontradas + rótulos aceitos | `src/dados.py` |
| Remoção com retries (Windows/OneDrive/antivírus) | `tests/smoke_test.py` |
| Modo demonstração por módulo (`python -m src.dados`) | `dados`, `templates`, `gerador` |
| Logging com níveis e `GERADOR_DEBUG=1` | `main.py` |

---

## Testes

```bash
python -m unittest discover -s tests -t .   # 65 testes unitários (tests/test_*.py)
python -m tests.smoke_test                  # fluxo inteiro, 8 etapas, exit 0/1
```

Os dois usam só a biblioteca padrão + as dependências do programa, e apontam
a pasta de dados para uma pasta temporária (`GERADOR_CERTIFICADOS_DADOS`):
nunca tocam nos modelos, certificados ou dados reais do usuário. Todos os
nomes e e-mails dos testes são fictícios.

```
[1/8] Ambiente: pastas e modelo disponível ... OK
[2/8] Dados: planilha, tratamento e presença ... OK
[3/8] Templates: carregar modelo e gerar preview ... OK
[4/8] Geração unitária: nome dentro do PDF ... OK
[5/8] Geração em lote: resultados e progresso ... OK
[6/8] União: PDF único com todas as páginas ... OK
[7/8] Sobrescrita: substitui; _2 só para homônimos ... OK
[8/8] Limpeza: remover tudo o que o teste criou ... OK
```

| Arquivo | O que cobre |
|---|---|
| `tests/test_dados.py` | planilha com duas palestras, sem coluna de palestra |
| `tests/test_gerador.py` | pares (participante, caminho), pasta por execução, sobrescrita |
| `tests/test_marcadores.py` | modelo sintético com fundo colorido: detecção de marcadores (inclusive quebrados), negrito inline, nenhum `[` na saída, pixels do fundo intactos, nome longo reduzido até o piso de 70% |
| `tests/test_revisao.py` | e-mail válido, padronização opcional, duplicados avisados, recorte da frase, `otimizar_modelo` |
| `tests/test_envio.py` | Gmail **falso** (sem rede): MIME com anexo e acentos, retomada pelo log, o que repetir e o que fica "incerto", erro permanente, cancelamento, limite em 24 h e limite do Gmail, token, escopo único |
| `tests/manual_*.py` | verificações que abrem janelas ou imprimem demonstrações (`python -m tests.manual_gui_revisao`, etc.) |

---

## Stack

| Camada | Tecnologia |
|---|---|
| Linguagem | Python 3.10+ (testado no 3.13) |
| Interface | Tkinter/ttk — tema `clam`, fontes Segoe UI/Consolas |
| PDF | PyMuPDF (`pymupdf`) |
| Dados | pandas, openpyxl |
| Imagens/preview | Pillow |
| Persistência | JSON + arquivos em disco (sem banco) |
| Testes | unittest + smoke test, stdlib + deps de produção |
| Redes/serviços | só o envio opcional: Gmail API (`google-api-python-client`, `google-auth-oauthlib`, `keyring`) |

---

## Início rápido

```bash
git clone https://github.com/MDProgramado/automacao_certificado.git
cd automacao_certificado

python -m venv .venv

# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

python -m pip install -r requirements.txt
python main.py
```

Requisitos: Python 3.10+, interface gráfica disponível. No Linux, o Tkinter
vem fora do pacote padrão: `sudo apt install python3-tk`.

| Comando | O que faz |
|---|---|
| `python main.py` | Abre a interface |
| `python -m unittest discover -s tests -t .` | Testes unitários |
| `python -m tests.smoke_test` | Teste de fumaça de 8 etapas (exit 0/1) |
| `python -m tests.manual_dados` | Demo do pipeline de planilha |
| `python -m tests.manual_templates` | Demo dos modelos e preview |
| `python -m tests.manual_gerador` | Demo da geração e união |
| `python calibrar_eqd.py` | Recalibra o JSON do modelo EQD a partir do PDF real |
| `GERADOR_DEBUG=1 python main.py` | Log detalhado no console |
| `python -X utf8 main.py` | Workaround para acentos quebrados no terminal |

---

## Como construir o executável

Dá para distribuir o programa como aplicativo compilado — quem recebe não
precisa ter Python instalado.

### Pré-requisitos

```bash
python -m pip install -r requirements.txt       # dependências do programa
python -m pip install -r requirements-dev.txt   # PyInstaller, só para o build
```

### Passo a passo (Windows)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

ou, com dois cliques / no `cmd`, `scripts\build.bat`. O `build.ps1` roda os
testes antes (pule com `-PularTestes`), gera o ícone se faltar, empacota com
`GeradorCertificados.spec` e copia `instalar_atalho.bat`, `icone.ico` e
`leia-me_distribuicao.txt` para `dist\GeradorCertificados\`. No
Linux/macOS: `./scripts/build.sh`.

O resultado é `dist/GeradorCertificados/GeradorCertificados.exe` ao lado da
pasta `_internal/` (cerca de 200 MB no total, medido em 23/12/2026 com Python 3.13).

### A receita: `GeradorCertificados.spec`

O `.spec` é versionado e é a fonte única do build
(`python -m PyInstaller --noconfirm GeradorCertificados.spec`).

| Escolha | Motivo |
|---|---|
| modo `--onedir` | O `--onefile` se descompacta em `%TEMP%` a cada execução. O `--onedir` roda da própria pasta: abre mais rápido, sofre menos falsos positivos de antivírus e **não grava nada na pasta temporária**. |
| sem console (`console=False`) | O log aparece na aba de registro da interface. |
| `templates/` embutido como dado | Lido com `caminhos.recurso()` (que usa `sys._MEIPASS` no `.exe`) e copiado para a pasta de modelos do usuário na primeira execução. |
| equivalente a `--collect-data sv_ttk` | Coleta os arquivos do tema se o pacote estiver instalado. Hoje a interface usa o tema `clam` do próprio Tk e não importa o `sv_ttk`, então nada muda no `.exe`. |
| `collect_submodules("openpyxl")`, `PIL.ImageTk` | O pandas importa o leitor de Excel dinamicamente; a análise estática não o enxerga. |
| `excludes` (numba, llvmlite, matplotlib...) | Dependências opcionais do pandas que o programa não usa. |

**Nada é gravado ao lado do `.exe` nem em `%TEMP%`**: tudo o que o programa
grava (modelos, fontes, certificados, prévias, configurações) vai para a
[pasta de dados do usuário](#onde-ficam-os-arquivos). As prévias usam uma
subpasta dela, e não a pasta temporária do sistema.

**Tamanho e o pandas.** pandas + numpy (com tzdata) ocupam cerca de
42 MB dos ~200 MB (pandas 3.1, numpy 2.5). Trocar o pandas por `csv` + `openpyxl` reduziria o
pacote em ~21%, mas exige reescrever o `src/dados.py`, que é todo apoiado
em DataFrames. Fica como sugestão para uma versão futura.

### Teste numa máquina sem Python

Antes de distribuir uma versão nova, siga o
[checklist de teste manual](docs/checklist_teste_exe.md).

### Como distribuir

1. Envie a pasta **`dist/GeradorCertificados/` inteira** (zip funciona). Ela
   já acompanha o `leia-me_distribuicao.txt` — o passo a passo para quem
   recebe, com os caminhos das pastas e a solução de problemas comuns.
2. Quem receber roda **`instalar_atalho.bat` uma vez** — ele cria o atalho
   "Gerador de Certificados" na Área de Trabalho do usuário atual, com ícone
   e pasta de inicialização corretos, **sem pedir administrador**.
3. Pronto: a partir daí é só usar o atalho. A pasta de dados continua em
   `%APPDATA%\GeradorCertificados\` ([detalhes](#onde-ficam-os-arquivos)).

---

## Formato da planilha

Uma linha por pessoa, uma coluna por pergunta — o formato do Google Forms.

| Coluna | Obrigatória | Rótulos aceitos |
|---|---|---|
| Nome | sim | `nome`, `nome completo`, `nome e sobrenome`, `full name`, `nome do participante`, `participante` |
| E-mail | sim | `e-mail`, `email`, `e mail`, `correio eletronico` |
| Palestra | não | `palestra`, `qual palestra`, `nome da palestra`, `sessao`, `evento` |
| Presença | não | `voce assistiu a palestra completa`, `assistiu a palestra completa`, `compareceu`, `participou` e afins |

```csv
Nome completo;E-mail;Palestra;Você assistiu a palestra completa?
Ana Souza;ana@exemplo.com;Inteligência Artificial;Sim
João da Silva;joao@exemplo.com;Inteligência Artificial;sim
Bruno Costa;bruno@exemplo.com;Python para Todos;S
Carla Nunes;;Python para Todos;Sim
```

Neste exemplo, Ana, João e Bruno recebem certificado. Carla aparece na
conferência como "sem e-mail", desmarcada: dá para digitar o e-mail ali
mesmo e incluí-la. Pessoas diferentes com o mesmo e-mail continuam na lista,
marcadas como "duplicado"; só a repetição exata da mesma pessoa (mesmo nome,
e-mail e palestra) é descartada, e o registro diz quantas foram.

---

## Preparar o modelo: marcadores entre colchetes

O jeito mais simples de usar um certificado novo é escrever, no próprio PDF
(no Canva, Word, Illustrator...), o texto final com os campos variáveis
**entre colchetes**, no lugar e no estilo em que devem sair:

```
Certificamos que [Nome do Participante] participou da palestra [Palestra],
realizada em [Data do evento], com carga horária de [Carga horária].

[Cidade], [Data de emissão]
[Nome e Cargo do Coordenador]
```

Na aba **Importar modelo**, escolha o PDF: cada marcador vira uma linha com
um seletor (nome, palestra, data do evento, carga horária, data de emissão,
coordenador, cargo, coordenador e cargo, cidade, projeto ou *ignorar*). O
programa sugere o campo pelo texto do marcador, e cada troca é salva na hora
no `.json` ao lado do PDF.

- O texto em volta (fonte, tamanho, cor, alinhamento, negrito no meio da
  frase) é preservado; o marcador é **apagado de verdade** do PDF (redação),
  sem retângulo branco por cima — fundos coloridos e imagens ficam intactos.
- Um marcador quebrado em duas linhas conta como um só.
- Nomes longos: a fonte do parágrafo diminui até 70% do tamanho original;
  abaixo disso, aquele certificado falha com uma mensagem clara.
- Fontes: se a fonte do modelo estiver em `fontes/` (pasta de dados) ou
  instalada no sistema, é usada; senão a tela de importação avisa e mostra
  a substituta (Helvetica/Times).
- Sem nenhum marcador no PDF, o programa abre o editor de posições.

Detalhes do formato em [`templates/LEIA-ME.md`](templates/LEIA-ME.md).

---

## Enviar por e-mail (Gmail)

A aba **Enviar por e-mail** manda cada certificado para o e-mail da pessoa,
um e-mail por pessoa, com o PDF anexado. Gerar e enviar são passos
separados: gerar nunca envia nada.

**Premissas.** O e-mail sai da conta Google autorizada **neste computador,
por este usuário do Windows**. O programa pede só o escopo
`https://www.googleapis.com/auth/gmail.send` — consegue enviar, mas não ler,
apagar ou listar e-mails. Por isso ele também não descobre sozinho o
endereço da conta: você o informa na aba, e o "Enviar teste para mim"
confirma qual conta está enviando.

### Configuração única no Google Cloud

1. Em <https://console.cloud.google.com/>, crie um projeto (ex.: "Certificados").
2. **APIs e serviços › Biblioteca** → ative a **Gmail API**.
3. **APIs e serviços › Tela de consentimento OAuth** (Google Auth Platform):
   - tipo de usuário **Externo** (conta Gmail comum) ou **Interno** (se for
     uma organização Google Workspace e só gente dela for usar);
   - nome do app, e-mail de suporte e e-mail do desenvolvedor;
   - em **Acesso a dados / Escopos**, adicione apenas `.../auth/gmail.send`;
   - em **Público / Usuários de teste**, adicione o e-mail de cada conta
     que vai enviar (no modo Teste cabem até **100 usuários de teste**).
4. **APIs e serviços › Credenciais › Criar credenciais › ID do cliente
   OAuth**, tipo **App para computador** (Desktop app). Baixe o JSON.
5. No programa: **Escolher credentials.json...** — o arquivo é copiado para
   `%APPDATA%\GeradorCertificados\envio\credentials.json`. Ele **não**
   vai para o git (`.gitignore`) nem para dentro do `.exe`; cada computador
   recebe o seu.
6. **Autorizar conta Google**: o navegador abre, você entra na conta e
   aceita. Como o app não é verificado pelo Google, aparece o aviso "O Google
   não verificou este app" → **Continuar** (é o seu próprio projeto).

**Modo Teste expira em 7 dias.** Enquanto a tela de consentimento estiver em
"Teste", a autorização vale **7 dias**; depois o programa abre o navegador
de novo para reautorizar (é só aceitar). Para não expirar, publique o app
em "Produção" — com um escopo sensível como `gmail.send` isso pede a
verificação do Google — ou, num Workspace, use o tipo **Interno**.

**Onde fica o token.** No Gerenciador de Credenciais do Windows (via
`keyring`, serviço "GeradorCertificados"). Sem `keyring`, num arquivo
`envio/token_gmail.json` na pasta de dados do usuário, com permissão só do
dono (no Windows, a própria `%APPDATA%` já é restrita ao usuário). Nunca no
repositório. "Desconectar" apaga o token deste computador; para revogar no
Google: myaccount.google.com › Segurança › Apps com acesso à conta.

### Enviar

1. Gere os certificados: a execução entra sozinha na aba de envio (ou use
   **Abrir outra execução...** e escolha uma pasta em `saida/`).
2. Ajuste assunto e texto; `{nome}` e `{palestra}` são trocados para cada
   pessoa (UTF-8: acentos funcionam no assunto, no corpo e no anexo).
3. **Enviar teste para mim** — manda um certificado de exemplo, com
   `[TESTE]` no assunto, só para o seu e-mail.
4. **Enviar N e-mail(s)** — a confirmação mostra a quantidade e o remetente.

### Segurança do lote

- **`send_log.csv`** na pasta da execução: `email, arquivo, status,
  id_mensagem, horario`, gravado a cada e-mail. Enviar de novo a mesma
  execução **pula quem já tem status `enviado`** e tenta de novo só os que
  falharam.
- `lista_envio.csv` (nome, e-mail, palestra, arquivo) também fica na pasta
  da execução, para retomar o envio em outro dia sem gerar de novo.
- Pausa configurável entre e-mails (padrão 1 s). **Cancelar** para depois
  do e-mail em andamento, e o log fica consistente.
- **Nova tentativa só quando é seguro.** Se o Gmail certamente recusou o
  pedido (HTTP 429, 403 de ritmo, sem internet antes de conectar), o
  programa espera (2, 4, 8, 16 s..., ou o tempo que o Gmail pedir) e tenta
  de novo. Se a resposta não voltou (HTTP 5xx, tempo esgotado, conexão caída
  no meio), o e-mail **pode ter saído**: ele fica como **`incerto`** no
  `send_log.csv` e **não é reenviado sozinho** — nem na retomada. Confira a
  pasta "Enviados" do Gmail; ao clicar em Enviar, o programa pergunta se deve
  incluir os incertos.
- **Limite em 24 horas.** Uma conta Gmail comum aceita cerca de **500
  destinatários em 24 horas corridas** (não por dia do calendário). O
  programa guarda o horário de cada envio (de todas as execuções) e **para
  sozinho em 400 nas últimas 24 h**, avisando já na confirmação e dizendo a
  partir de quando volta a caber. Se o próprio Gmail avisar que a conta
  chegou ao limite, o lote também para, sem marcar ninguém como erro. O
  resto fica pendente: depois, abra a mesma execução e clique em Enviar — o
  `send_log.csv` pula quem já recebeu.
- Pessoas sem e-mail não são enviadas; e-mails corrigidos na conferência
  antes de gerar são os usados no envio.

---

## Onde ficam os arquivos

Tudo que o programa grava fica na **pasta de dados do usuário**, fora do
projeto — é o que permite distribuir como `.exe`.

| Sistema | Caminho |
|---|---|
| Windows | `%APPDATA%\GeradorCertificados\` |
| macOS | `~/Library/Application Support/GeradorCertificados/` |
| Linux | `~/.config/GeradorCertificados/` (ou `$XDG_CONFIG_HOME`) |
| Fallback | `~/.gerador_certificados/` |

| Dentro dela | Conteúdo |
|---|---|
| `modelos/` | PDFs de modelo e seus `.json` de metadados (o original de um modelo otimizado fica como `_original_<nome>.pdf`) |
| `saida/` | certificados gerados, uma subpasta por execução (`AAAA-MM-DD_HHMM_<evento>/`, com `lista_envio.csv` e `send_log.csv`) |
| `fontes/` | fontes `.ttf`/`.otf`/`.ttc` importadas |
| `assinaturas/` | imagem da assinatura |
| `envio/` | `credentials.json`, preferências do e-mail, contagem diária (e o token, se não houver `keyring`) |
| `config_evento.json` | dados do evento (cache local, nunca sai da máquina) |
| `recentes.json` | último arquivo usado em cada campo |

Desinstalar = apagar a pasta. Backup = copiar a pasta.

Para testar sem mexer nos seus dados, aponte a pasta para outro lugar com a
variável de ambiente `GERADOR_CERTIFICADOS_DADOS` (é o que os testes fazem).

---

## Estrutura do projeto

```
automacao_certificado/
├── main.py                  # entrada: logging, pastas, erros, exit codes
├── GeradorCertificados.spec # receita do PyInstaller (--onedir)
├── requirements.txt         # deps de runtime, com o "porquê" de cada uma
├── requirements-dev.txt     # PyInstaller — só para empacotar
├── calibrar_eqd.py          # calibra o JSON do modelo EQD no PDF real
├── .gitignore               # build/, dist/, dados locais, assets gerados
├── .github/workflows/ci.yml # testes no Linux e no Windows a cada PR
├── scripts/
│   ├── build.ps1            # build Windows: testes + PyInstaller + cópias
│   ├── build.bat            # build Windows (mesmo .spec)
│   ├── build.sh             # build Linux/macOS
│   ├── gerar_icone.py       # gera assets/icone.ico com Pillow
│   └── instalar_atalho.bat  # atalho no Desktop (vai junto no dist)
├── assets/
│   ├── icone.ico            # gerado pelo script, fora do git
│   └── leia-me_distribuicao.txt  # LEIA-ME que vai no dist
├── src/
│   ├── caminhos.py          # recurso() (embutidos) e dados_usuario()
│   ├── armazenamento.py     # pastas graváveis + migração (camada 0)
│   ├── dados.py             # leitura/limpeza/validação da planilha
│   ├── revisao.py           # regras da conferência antes de gerar
│   ├── envio.py             # Gmail API: OAuth, MIME, lote, send_log.csv
│   ├── marcadores.py        # detecção de [marcadores], redação, HTML
│   ├── templates.py         # modelos, metadados v1/v2, fontes, otimização
│   ├── gerador.py           # escrita dos PDFs, lote, união, progresso
│   ├── exemplo.py           # modelo de exemplo do 1º uso + texto da ajuda
│   ├── gui.py               # interface Tkinter (abas Gerar/Importar/Editar)
│   ├── gui_importar.py      # aba "Importar modelo"
│   ├── gui_revisao.py       # janela "Conferir antes de gerar"
│   └── gui_envio.py         # aba "Enviar por e-mail"
├── tests/
│   ├── test_*.py            # unittest
│   ├── manual_*.py          # verificações manuais/demonstrações
│   └── smoke_test.py        # 8 etapas, exit 0/1
├── templates/               # modelo padrão embutido + LEIA-ME do formato
├── docs/
│   └── checklist_teste_exe.md  # teste manual do .exe sem Python
└── dist/                    # saída do build (fora do git)
```

---

## Limitações conhecidas e roadmap

Listar limitações com clareza faz parte do projeto:

- Modelos de **página única** — páginas extras são ignoradas com aviso.
- O modelo PDF **não é redesenhado**: os certificados são cópias com texto
  por cima (e máscara). Mudar o desenho exige editar o PDF de origem.
- Sem QR code nem assinatura criptográfica — a assinatura é uma imagem.
- O envio usa a cota da conta Gmail (~500 em 24 h); o programa para em 400.
  O modo Teste do Google Cloud exige reautorizar a cada 7 dias.
- A planilha é lida inteira na memória; dezenas de milhares de linhas podem
  ficar lentas.
- O `.exe` tem ~200 MB; ~42 MB são pandas/numpy (ver
  [Como construir o executável](#como-construir-o-executável)).
Possíveis passos seguintes: botão de união em PDF único na GUI e
numeração/QR de validação.

---

## Licença

Este projeto ainda não tem licença definida. Até lá, trate o código como
uso interno. Para distribuição, a MIT é a escolha mais comum para ferramentas
deste tipo.
