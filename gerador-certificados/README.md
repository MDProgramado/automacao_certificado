# Gerador de Certificados

Automação para gerar certificados de eventos e palestras a partir da planilha
de participantes exportada do Google Forms.

O programa é uma interface gráfica (Tkinter) que lê a planilha, escreve os
dados de cada participante sobre um modelo em PDF e salva um PDF por pessoa
na pasta `saida/`. Também dá para juntar todos os certificados em um único
PDF.

## Sumário

- [O que o programa faz](#o-que-o-programa-faz)
- [Requisitos](#requisitos)
- [Instalação](#instalação)
- [Como usar](#como-usar)
- [A planilha de participantes](#a-planilha-de-participantes)
- [Modelos de certificado](#modelos-de-certificado)
- [Fontes](#fontes)
- [Arquivos gerados](#arquivos-gerados)
- [Estrutura do projeto](#estrutura-do-projeto)
- [Testes](#testes)
- [Diagnóstico de problemas](#diagnóstico-de-problemas)
- [Limitações conhecidas](#limitações-conhecidas)
- [Licença](#licença)

## O que o programa faz

1. Lê a planilha de participantes (CSV ou XLSX) e limpa os dados: remove
   linhas sem nome ou sem e-mail, padroniza a escrita dos nomes e descarta
   duplicidades.
2. Escolhe um modelo em PDF da pasta `templates/` e mostra uma prévia.
3. Escreve nome, palestra, data e carga horária sobre o modelo, nas posições
   definidas no modelo.
4. Gera um PDF por participante em `saida/`, com barra de progresso e botão
   para cancelar.
5. Mostra na tela quantas pessoas serão certificadas e quantas têm os dados
   completos.

A aba **Editar Template** permite ajustar posição, tamanho, cor e alinhamento
de cada campo, com prévia imediata e gravação no arquivo JSON do modelo.

## Requisitos

- Python 3.10 ou superior (testado no 3.13).
- Windows, macOS ou Linux com interface gráfica.
- Tkinter, que já vem com o Python no Windows e no macOS. No Linux:
  `sudo apt install python3-tk`.
- As bibliotecas do `requirements.txt`: PyMuPDF, pandas, Pillow e openpyxl.

## Instalação

```bash
git clone <url-do-repositorio>
cd gerador-certificados

python -m venv .venv
```

Ative o ambiente virtual:

```bash
# Windows
.venv\Scripts\activate

# Linux e macOS
source .venv/bin/activate
```

Instale as dependências:

```bash
python -m pip install -r requirements.txt
```

## Como usar

```bash
python main.py
```

As pastas `templates/` e `saida/` são criadas automaticamente na primeira
execução, se ainda não existirem.

Na aba **Gerar Certificados**:

1. **Selecionar CSV...** — escolha a planilha. O programa aceita `.csv` e
   `.xlsx`; a planilha do Google Forms é exportada em CSV.
2. **Palestra** — o seletor é preenchido com as palestras encontradas na
   planilha. Deixe em "todas" para gerar de uma vez.
3. **Modelo** — escolha o modelo da pasta `templates/`. O botão **Atualizar**
   relê a pasta depois que você copiar um PDF novo para lá. A miniatura ao lado
   mostra o modelo selecionado.
4. **Data do evento** e **Carga horária** — textos que entram em todos os
   certificados. A data é digitada como `DD/MM/AAAA`; ela sai por extenso no
   certificado ("12 de agosto de 2026").
5. **Gerar apenas para quem assistiu completo** — quando marcado, só quem
   respondeu que assistiu recebe certificado. Se a planilha não tiver coluna de
   presença, a opção é ignorada e todos recebem.
6. **Pré-visualizar 1** — gera um certificado de exemplo e mostra o resultado
   em uma janela separada, para conferir a posição dos textos antes de gerar o
   lote. O arquivo da prévia é apagado em seguida.
7. **GERAR TODOS** — gera os certificados, um por vez, com barra de progresso.
   Para interromper, feche a janela e confirme: o certificado que estiver
   sendo escrito termina, e os que já saíram ficam em `saida/`.
8. **Abrir pasta de saída** — abre `saida/` no explorador de arquivos.

A área de **Registro** mostra o que aconteceu a cada etapa: linhas lidas,
descartadas, presenceados, sucessos e erros.

**Aviso de Privacidade (Dados do Evento):**
Ao fechar a janela, os campos preenchidos no bloco "3. Dados do evento" são
salvos no arquivo `config_evento.json` na raiz do projeto, para poupar
digitação na próxima execução. Este arquivo é estritamente local e não é
enviado para a internet. Tenha ciência de que dados como o nome do coordenador
ficam salvos em cache na sua máquina.

Na aba **Editar Template**: escolha o campo na lista, ajuste **X**, **Y**,
**Tamanho**, **Cor** e **Âncora**, veja a prévia e use **Aplicar alterações**.
**Salvar no JSON** grava no arquivo `.json` ao lado do PDF do modelo;
**Restaurar padrão** volta aos campos gerados automaticamente.

Para ver o log detalhado no console:

```bash
# Windows (PowerShell)
$env:GERADOR_DEBUG = "1"; python main.py

# Linux e macOS
GERADOR_DEBUG=1 python main.py
```

## A planilha de participantes

O formato esperado é o da exportação do Google Forms: uma linha por pessoa, uma
coluna por pergunta.

| Coluna | Obrigatória | Rótulos aceitos |
|---|---|---|
| Nome | sim | `nome`, `nome completo`, `nome e sobrenome`, `full name`, `nome do participante`, `participante` |
| E-mail | sim | `e-mail`, `email`, `e mail`, `correio eletronico` |
| Palestra | não | `palestra`, `qual palestra`, `nome da palestra`, `sessao`, `evento` |
| Presença | não | `voce assistiu a palestra completa`, `assistiu a palestra completa`, `compareceu`, `participou` e afins |

A comparação dos rótulos ignora acentos, maiúsculas e pontuação, então
"Nome Completo" e "nome completo" são a mesma coluna.

O que o programa faz com os dados:

- Descarta colunas totalmente vazias e aplica `strip` nos textos.
- Padroniza a escrita dos nomes: "JOÃO DA SILVA" vira "João da Silva", com as
  partículas `de`, `da`, `do`, `das`, `dos` e `e` sempre em minúsculas.
- Converte o e-mail para minúsculas.
- Remove linhas sem nome ou sem e-mail.
- Remove duplicidades por (e-mail, palestra), mantendo a primeira ocorrência.
- Considera presença as respostas `sim`, `s`, `yes`, `y`, `true` e `1`.

A leitura do CSV detecta o encoding (UTF-8 com ou sem BOM, latin-1) e o
separador (`;`, o padrão do Google Forms, ou `,`). No caso do separador, o
programa tenta de novo com ponto e vírgula e reporta um erro claro se as
colunas não fizerem sentido.

Exemplo de planilha válida:

```csv
Nome completo;E-mail;Palestra;Você assistiu a palestra completa?
Ana Souza;ana@exemplo.com;Inteligência Artificial;Sim
João da Silva;joao@exemplo.com;Inteligência Artificial;sim
Bruno Costa;bruno@exemplo.com;Python para Todos;S
Carla Nunes;;Python para Todos;Sim
```

Nesse exemplo, o certificado é gerado para Ana, João e Bruno. Carla é
descartada por não ter e-mail.

## Modelos de certificado

Os modelos são **arquivos PDF** de página única, colocados na pasta
`templates/`. A referência é A4 paisagem (842 x 595 pt), mas qualquer tamanho
funciona: as coordenadas dos campos são lidas do próprio PDF, em pontos.

O arquivo que vem com o projeto (`templates/LEIA-ME.md`) explica a estrutura
completa do JSON de metadados. Em resumo:

- Um PDF sozinho já funciona: o programa distribui os campos automaticamente
  no terço inferior da página.
- Um `.json` com o mesmo nome do PDF (`evento_2026.json`) descreve exatamente
  onde cada texto é escrito:

```json
{
  "campos": {
    "nome": {
      "x": 421.0,
      "y": 380.0,
      "ancora": "center",
      "fonte": "helv",
      "tamanho": 36.0,
      "cor": "#212121",
      "negrito": true,
      "italico": false
    }
  },
  "dpi_aproximado": 300
}
```

Campos disponíveis para o JSON: `titulo`, `evento`, `palestrante`, `nome`,
`palestra`, `data`, `local`, `carga_horaria` e `email`. Campos que não
aparecem no JSON mantêm o valor do padrão automático.

O `dpi_aproximado` é apenas informativo. As dimensões dos certificados e as
coordenadas dos textos são sempre em **pontos** (1 pt = 1/72 polegada),
porque é a unidade nativa do PDF.

Arquivos que começam com `_` ou com `.` são ignorados pela listagem de
modelos — é assim que o smoke test cria um modelo temporário sem que ele
apareça na interface.

## Fontes

As fontes internas do PyMuPDF não precisam de arquivo externo:

| Nome no JSON | Fonte |
|---|---|
| `helv` | Helvetica |
| `tiro` | Times-Roman |
| `cour` | Courier |
| `symb` | Symbol |
| `zadb` | ZapfDingbats |

Para usar uma fonte sua, o campo `fonte` aceita:

1. O caminho do arquivo (`.ttf`, `.otf` ou `.ttc`), absoluto ou relativo.
2. Um nome lógico, como `"arial"`, resolvido nesta ordem: pasta
   `templates/fontes/`, depois as fontes do sistema.
3. As variantes de negrito e itálico são procuradas automaticamente: colocando
   `Arial.ttf` na pasta permite usar `negrito: true` e `italico: true`, que
   procuram `Arial-Bold.ttf` e `Arial-Italic.ttf` ao lado.

Se a fonte não for encontrada, o erro lista exatamente quais caminhos foram
tentados.

## Arquivos gerados

Os certificados vão para `saida/`, com o nome
`certificado_<participante>_<palestra>.pdf`. Nomes longos ou com acentos são
convertidos para minúsculas sem acento, para não dar problema em sistemas
antigos.

O programa nunca sobrescreve um certificado existente: se o nome já está em
uso, o próximo arquivo recebe o sufixo `_2`, depois `_3`. Rodar a geração duas
vezes no mesmo dia produz dois conjuntos de arquivos, e não apaga o primeiro.

A pré-visualização é montada em uma pasta temporária dentro de
`saida/_pre-visualizacao/` e apagada assim que a imagem aparece na tela.

## Estrutura do projeto

```
gerador-certificados/
├── main.py                  # ponto de entrada: pastas, logging, tratamento de erros
├── requirements.txt
├── README.md
├── src/
│   ├── __init__.py
│   ├── dados.py             # leitura e tratamento da planilha
│   ├── templates.py         # modelos, metadados, fontes e prévia
│   ├── gerador.py           # escrita dos PDFs e união em arquivo único
│   └── gui.py               # interface Tkinter
├── tests/
│   ├── __init__.py
│   └── smoke_test.py        # teste do fluxo completo
├── templates/               # modelos em PDF (+ JSON opcional) e fontes
│   └── LEIA-ME.md           # documentação do formato dos modelos
└── saida/                   # certificados gerados
```

## Testes

O teste de fumaça (`smoke test`) roda o fluxo inteiro e não depende do pytest:

```bash
python -m tests.smoke_test
```

Ele imprime o resultado de cada etapa e um resumo no final:

```
[1/8] Ambiente: pastas e modelo disponível ... OK
[2/8] Dados: planilha, tratamento e presença ... OK
[3/8] Templates: carregar modelo e gerar preview ... OK
[4/8] Geração unitária: nome dentro do PDF ... OK
[5/8] Geração em lote: resultados e progresso ... OK
[6/8] União: PDF único com todas as páginas ... OK
[7/8] Sobrescrita: sufixo _2 sem apagar o original ... OK
[8/8] Limpeza: remover tudo o que o teste criou ... OK

8/8 etapas OK em 0.8s
```

Uma etapa que falha não interrompe as outras: o teste mostra todas as falhas
de uma vez. O código de saída é `0` quando tudo passa e `1` quando alguma
etapa falha, o que permite usá-lo em CI. O teste cria arquivos temporários
apenas em `templates/` e `saida/`, e apaga tudo o que criou ao final — mesmo
quando é interrompido.

Os módulos também têm um modo de demonstração, útil para conferir cada parte
separadamente:

```bash
python -m src.dados       # leitura e tratamento da planilha
python -m src.templates   # modelos, metadados e fontes
python -m src.gerador     # geração de certificados e união
```

Nenhum desses três comandos abre a interface gráfica.

## Diagnóstico de problemas

**"Não foi possível identificar a coluna de nome"**
O rótulo da coluna não está na lista de nomes aceitos. A mensagem de erro
mostra quais colunas foram encontradas: renomeie a coluna no Google Forms para
uma das formas aceitas, ou ajuste a planilha antes de exportar.

**O certificado saiu com o texto no lugar errado**
O modelo não tem JSON de metadados, então os campos ficaram na posição
automática. Use a aba **Editar Template** para ajustar e salvar no JSON.

**A fonte não foi encontrada**
O erro lista as pastas e os arquivos que foram tentados. Coloque a fonte em
`templates/fontes/` ou informe o caminho completo no campo `fonte` do JSON.

**"Nenhum certificado informado para unir"**
A lista de certificados a unir está vazia. Gere os certificados antes de
chamar a união.

**A janela não abre no Linux**
Falta o Tkinter: `sudo apt install python3-tk`.

**O console mostra acentos quebrados**
O terminal está em uma codificação antiga. Rode com `python -X utf8 main.py`,
ou defina a codificação UTF-8 no terminal.

## Limitações conhecidas

- Os modelos são PDFs de página única. Se o PDF tiver mais de uma página, só a
  primeira é usada e o programa avisa.
- Os textos são escritos com as fontes do PyMuPDF ou com fontes TrueType/OpenType
  locais. Não há suporte a tipos decorativos com efeitos, curvas de texto ou
  imagens rasterizadas dentro do texto.
- O modelo não é alterado: os certificados são cópias do PDF com o texto
  escrito por cima. Para mudar o desenho, é preciso editar o PDF de origem.
- Nomes com sufixo `_2` podem se acumular em `saida/` se o evento for
  reprocessado muitas vezes. A limpeza é manual, por opção: o programa não
  apaga nada que você possa querer guardar.
- Não há geração em segundo plano entre execuções do programa: fechar a
  janela durante uma geração interrompe o lote, mas os certificados já
  gravados ficam em `saida/`.
- A planilha é lida inteira na memória. Planilhas com dezenas de milhares de
  linhas podem ficar lentas.

## Licença

Este projeto ainda não tem licença definida. Adote uma antes de distribuir:
a escolha mais comum para ferramentas internas é a MIT, que permite uso,
modificação e redistribuição com atribuição.

Até a licença ser escolhida, trate o código como uso interno.
