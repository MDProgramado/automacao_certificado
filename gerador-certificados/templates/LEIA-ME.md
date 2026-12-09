# Modelos base do certificado

Os templates são **arquivos PDF**. Os que estão nesta pasta vão embutidos no
`.exe` e são copiados para a pasta de modelos do usuário na primeira
execução. Os modelos do dia a dia entram pela interface (aba **Importar
modelo**), não por aqui.

---

## Convenção de marcadores (jeito recomendado)

Escreva no PDF o texto final, com cada parte variável **entre colchetes**,
no lugar, fonte, tamanho e cor em que deve sair:

```
Certificamos que [Nome do Participante] participou da palestra [Palestra],
realizada em [Data do evento], com carga horária de [Carga horária].
[Cidade], [Data de emissão]
[Nome e Cargo do Coordenador]
```

| Campo (seletor na importação) | Placeholder | Marcadores que o programa já reconhece |
|---|---|---|
| nome | `{nome}` | `[Nome]`, `[Nome do Participante]`, `[Nome completo]` |
| palestra | `{palestra}` | `[Palestra]`, `[Título da Palestra]` |
| data do evento | `{data_evento}` | `[Data do evento]`, `[Data da palestra]` |
| carga horária | `{carga_horaria}` | `[Carga horária]` |
| data de emissão | `{data_emissao}` | `[Data de emissão]` |
| coordenador | `{coordenador}` | `[Coordenadora]`, `[Nome do coordenador]` |
| cargo | `{cargo_coordenador}` | `[Cargo]` |
| coordenador e cargo | `{coordenador_e_cargo}` | `[Nome e Cargo do Coordenador]` (vira "Nome - Cargo") |
| cidade | `{cidade}` | `[Cidade]` |
| projeto | `{projeto}` | `[Projeto]`, `[Nome do Projeto]` |
| ignorar | — | qualquer um: o texto fica como está no PDF |

Regras:

- O texto do marcador é livre; a sugestão é só um ponto de partida e pode
  ser trocada no seletor. Cada troca é salva na hora no `.json`.
- Um marcador pode quebrar de linha (`[Nome do` / `Participante]`).
- Linhas vizinhas com a mesma fonte, tamanho e cor formam um parágrafo, que
  é reescrito inteiro e reflui com o nome real. Negrito e itálico no meio da
  frase são preservados.
- O marcador é removido por **redação** (`PDF_REDACT_IMAGE_NONE`): sai o
  texto, ficam imagens e desenhos do fundo. Nada de retângulo branco.
- Nome que não cabe: a fonte do parágrafo diminui até **70%**; abaixo
  disso o certificado daquela pessoa falha com mensagem clara (o piso fica
  em `escala_minima` no `.json` do bloco, se precisar mudar).
- Fontes: o programa procura a fonte do PDF em `fontes/` da pasta de dados
  (pelo nome do arquivo ou pelo nome interno) e nas fontes do sistema. Sem
  ela, a tela de importação avisa e usa Helvetica (ou Times, se serifada).
  Copie os `.ttf`/`.otf` do modelo para `fontes/` para o resultado ficar
  idêntico.
- Sem nenhum marcador, o programa abre o editor de posições (schemas v1/v2
  abaixo continuam valendo).

O `.json` gerado é um schema v2 com `"origem": "marcadores"`, blocos do tipo
`paragrafo` com `"formato": "html"` e um mapa `"marcadores"` com a escolha de
cada um.

---

## Onde ficam os arquivos do usuário

| Sistema | Pasta de dados |
|---|---|
| Windows | `%APPDATA%\GeradorCertificados\` |
| macOS | `~/Library/Application Support/GeradorCertificados/` |
| Linux | `~/.config/GeradorCertificados/` |

Dentro dela: `modelos/` (PDF + JSON), `fontes/`, `saida/<AAAA-MM-DD_HHMM_evento>/`,
`assinaturas/`, `config_evento.json`. A variável de ambiente
`GERADOR_CERTIFICADOS_DADOS` troca a pasta (usada pelos testes).

## Gerar o `.exe`

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

Saída em `dist\GeradorCertificados\`. Detalhes no README, seção "Como
construir o executável".

## Unidades: PONTOS, não pixels

Todas as coordenadas e tamanhos abaixo são expressos em **pontos**
(1 pt = 1/72 polegada), que é a unidade nativa do PDF e a que o PyMuPDF
usa em `page.rect` e `page.insert_text`. Não converta para pixels: um A4
paisagem tem 842 × 595 pt (não 1123 × 794 px).

---

## Placeholders disponíveis

Os textos nos blocos/campos aceitam os seguintes placeholders, que são
substituídos pelos dados da planilha no momento da geração:

| Placeholder | Descrição |
|---|---|
| `{nome}` | Nome completo do participante |
| `{email}` | E-mail do participante |
| `{palestra}` | Título da palestra / mesa redonda |
| `{data_evento}` | Data em que o evento ocorreu |
| `{carga_horaria}` | Carga horária total (ex.: "4 horas") |
| `{projeto}` | Nome do projeto ou organização promotora |
| `{cidade}` | Cidade em que o evento foi realizado |
| `{data_emissao}` | Data de emissão do certificado |
| `{coordenador}` | Nome do coordenador / responsável |
| `{cargo_coordenador}` | Cargo do coordenador |

---

## Metadados opcionais

Um JSON com o mesmo nome do PDF (`evento_2026.json`) descreve como o texto
é inserido. Sem ele, `src/templates.py` gera automaticamente a configuração
padrão v2 via `criar_config_padrao()` e marca o modelo com
`metadados_padrao = True`.

Há **dois schemas** suportados:

---

## Schema v1 — Campos posicionais (legado)

Usado por templates antigos. Cada campo é um ponto `(x, y)` com texto fixo.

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
    },
    "palestra": {
      "x": 421.0,
      "y": 425.0,
      "ancora": "center",
      "fonte": "helv",
      "tamanho": 18.0,
      "cor": "#333333",
      "negrito": false,
      "italico": false
    },
    "data": {
      "x": 421.0,
      "y": 452.0,
      "ancora": "center",
      "fonte": "helv",
      "tamanho": 16.0,
      "cor": "#333333",
      "negrito": false,
      "italico": false
    },
    "carga_horaria": {
      "x": 421.0,
      "y": 475.0,
      "ancora": "center",
      "fonte": "helv",
      "tamanho": 14.0,
      "cor": "#333333",
      "negrito": false,
      "italico": false
    },
    "email": {
      "x": 421.0,
      "y": 510.0,
      "ancora": "center",
      "fonte": "helv",
      "tamanho": 11.0,
      "cor": "#555555",
      "negrito": false,
      "italico": false
    }
  },
  "dpi_aproximado": 300
}
```

### Propriedades de um campo v1

| Propriedade | Tipo | Padrão | Descrição |
|---|---|---|---|
| `x`, `y` | `float` | — | Posição da âncora do texto, em pontos. Origem (0,0) no canto **superior esquerdo**. |
| `ancora` | `"center"` \| `"left"` \| `"right"` | `"center"` | Alinhamento horizontal em relação a `x`. |
| `fonte` | `string` | `"helv"` | Nome interno do PyMuPDF **ou** caminho `.ttf`/`.otf` **ou** nome lógico buscado em `templates/fontes/` e nas fontes do sistema. |
| `tamanho` | `float` | `14.0` | Tamanho da fonte em pontos. |
| `cor` | `string` | `"#212121"` | Cor em `#RRGGBB` (também aceita `"12, 34, 56"`). |
| `negrito` | `bool` | `false` | Usa a variante negrito da fonte. |
| `italico` | `bool` | `false` | Usa a variante itálica da fonte. |

---

## Schema v2 — Blocos (atual)

Introduzido para suportar **parágrafos de texto corrido** onde os placeholders
aparecem _no meio do texto_, e não em posições independentes.

A detecção é automática: presença de `"versao": 2` no JSON ativa o schema v2.

```json
{
  "versao": 2,
  "blocos": {

    // Parágrafo principal com texto corrido e placeholders inline
    "corpo": {
      "tipo": "paragrafo",
      "retangulo": [84.2, 208.0, 757.8, 387.0],
      "texto": "Certificamos que {nome} participou da mesa redonda '{palestra}', promovida pelo projeto {projeto}, realizada em formato online no dia {data_evento}, com uma carga horária total de {carga_horaria}.",
      "fonte": "tiro",
      "tamanho": 14,
      "cor": "#000000",
      "alinhamento": "justify",
      "espacamento_linhas": 1.3
    },

    // Linha simples com placeholder(s) inline
    "local_data": {
      "tipo": "linha",
      "x": 421,
      "y": 520,
      "ancora": "center",
      "texto": "{cidade}, {data_emissao}",
      "fonte": "tiro",
      "tamanho": 12,
      "cor": "#000000"
    },

    // Linha com múltiplas linhas separadas por \n
    "coordenador": {
      "tipo": "linha",
      "x": 421,
      "y": 580,
      "ancora": "center",
      "texto": "{coordenador}\n{cargo_coordenador}",
      "fonte": "tiro",
      "tamanho": 12,
      "cor": "#000000"
    }

  },
  "dpi_aproximado": 300
}
```

### Tipos de bloco

#### `"tipo": "paragrafo"`

Renderiza texto corrido com quebra automática de linha dentro de um retângulo.

| Propriedade | Tipo | Padrão | Descrição |
|---|---|---|---|
| `retangulo` | `[x0, y0, x1, y1]` | — | Limites do bloco de texto em pontos. Detectável com `detectar_retangulo_paragrafo()`. |
| `texto` | `string` | `""` | Texto com placeholders `{nome}`, `{palestra}` etc. |
| `fonte` | `string` | `"tiro"` | Nome interno do PyMuPDF ou caminho de arquivo de fonte. |
| `tamanho` | `float` | `14.0` | Tamanho da fonte em pontos. |
| `cor` | `string` | `"#000000"` | Cor em `#RRGGBB`. |
| `alinhamento` | `"justify"` \| `"left"` \| `"center"` \| `"right"` | `"justify"` | Alinhamento do parágrafo. |
| `espacamento_linhas` | `float` | `1.2` | Multiplicador de espaçamento entre linhas (ex.: `1.3` = 130%). |
| `mascara` | `[x0, y0, x1, y1]` | *(ausente)* | **Opcional.** Retângulo pintado de branco antes de escrever. Ver "Máscara opcional". |

#### `"tipo": "linha"`

Renderiza uma linha de texto (ou várias, separadas por `\n`) ancorada em
um ponto `(x, y)`. Equivalente ao campo v1, mas com suporte a placeholders
inline no campo `texto`.

| Propriedade | Tipo | Padrão | Descrição |
|---|---|---|---|
| `x`, `y` | `float` | `0.0` | Posição da âncora do texto, em pontos. |
| `ancora` | `"center"` \| `"left"` \| `"right"` | `"center"` | Alinhamento horizontal em relação a `x`. |
| `texto` | `string` | `""` | Texto com placeholders `{cidade}`, `{data_emissao}` etc. |
| `fonte` | `string` | `"helv"` | Nome interno do PyMuPDF ou caminho de arquivo de fonte. |
| `tamanho` | `float` | `14.0` | Tamanho da fonte em pontos. |
| `cor` | `string` | `"#212121"` | Cor em `#RRGGBB`. |
| `mascara` | `[x0, y0, x1, y1]` | *(ausente)* | **Opcional.** Área extra a apagar antes de escrever; o placeholder que colidir com a escrita já sai sozinho. Ver "Máscara opcional". |

---

### Máscara opcional (`mascara`)

Disponível nos tipos `"linha"` e `"paragrafo"`. É um retângulo
`[x0, y0, x1, y1]` **em pontos**, preenchido de branco **antes** de o
texto novo ser escrito, servindo para **apagar o texto original do
template** naquela região.

Serve ao caso mais comum de certificado com texto duplicado: o PDF traz um
placeholder impresso (ex.: `[Nome e Cargo do Coordenador do Evento]`) e o
bloco escreve o valor real por cima, mas o original continua visível atrás.

- No tipo `"linha"` a máscara é aplicada antes de escrever as linhas.
- No tipo `"paragrafo"` a `mascara` **substitui** o `retangulo` como área a
  apagar (a caixa em que o texto flui continua sendo o `retângulo`) — às
  vezes a área a apagar é maior que a área de texto.

#### Remoção automática do placeholder colidente

Bloco `"linha"` **não depende da `mascara` para não sair sobreposto**.
Antes de escrever, o gerador mede a caixa da escrita nova e apaga qualquer
span do template que colidir com ela (mais 4 pt de folga em cada lado).
Assim:

- JSON antigo, **sem** `mascara`: os placeholders `[Data de emissão]` e
  `[Nome e Cargo do Coordenador do Evento]` são removidos sozinhos — era
  esse o bug que deixava os dois textos empilhados na mesma faixa.
- Bloco em região vazia: nada é apagado (a remoção só acontece quando há
  colisão real).
- Com `mascara`: as duas coisas valem — a região declarada **mais** o
  texto colidente. A `mascara` serve para apagar uma área maior que a
  própria colisão.

#### A `mascara` é opcional

Se o JSON não tem `mascara`, o bloco é renderizado normalmente (o
placeholder colidente ainda é removido, conforme acima). Nenhum JSON
antigo precisa ser reescrito.

Exemplo (bloco `"linha"` sobre um placeholder do template):

```json
"coordenador": {
  "tipo": "linha",
  "x": 421,
  "y": 580,
  "ancora": "center",
  "texto": "{coordenador}\n{cargo_coordenador}",
  "fonte": "tiro",
  "tamanho": 12,
  "cor": "#000000",
  "mascara": [230.0, 556.0, 612.0, 612.0]
}
```

Na aba **Editar Template** da interface o campo existe como a opção
**"Apagar texto original nesta região (máscara)"** (em blocos `"linha"`) e
**"Aplicar máscara em região diferente do retângulo"** (em blocos
`"paragrafo"`), que liberam os Spinboxes X0/Y0/X1/Y1.

---

## Detecção automática de versão

| Condição no JSON | Schema utilizado |
|---|---|
| `"versao": 2` + `"blocos": {...}` | **v2** — blocos |
| `"campos": {...}` (sem `"versao"`) | **v1** — campos posicionais |
| Sem arquivo JSON | **v2** gerado por `criar_config_padrao()` |

---

## Helper: `detectar_retangulo_paragrafo()`

Localiza o retângulo de um trecho de texto no PDF template para configurar
`"retangulo"` de um bloco `"paragrafo"`:

```python
from src.templates import detectar_retangulo_paragrafo

bbox = detectar_retangulo_paragrafo(
    "templates/Certificado eqd.pdf",
    trecho_inicio="Certificamos que",
    trecho_fim="carga horária total",   # opcional
)
# bbox = [x0, y0, x1, y1]  com padding de 2 pt
```

- Se `trecho_inicio` não for encontrado → `ValueError` com mensagem clara.
- Se `trecho_fim` for fornecido e não encontrado → `ValueError`.
- Retorna o bbox **unificado** (menor x0, menor y0, maior x1, maior y1) com
  padding de 2 pt em cada borda.

---

## Fontes internas do PyMuPDF

Não precisam de arquivo externo — funcionam mesmo sem nenhuma fonte instalada:

| Nome | Fonte equivalente |
|---|---|
| `helv` | Helvetica |
| `tiro` | Times-Roman (recomendado para ABNT) |
| `cour` | Courier |
| `symb` | Symbol |
| `zadb` | ZapfDingbats |

### Fontes de arquivo

Aceite um caminho absoluto (`C:\Windows\Fonts\arialbd.ttf`), um caminho
relativo, ou um nome lógico (`"arial"`) resolvido por `resolver_fonte()`,
que procura nesta ordem: `templates/fontes/` → fontes do sistema.

---

## Observações

- PDF com mais de uma página: só a **primeira** é usada, e um `AvisoModelo`
  é emitido.
- **v1**: Campos presentes apenas no JSON são adicionados; campos do padrão que
  não aparecem no JSON mantêm os valores padrão.
- **v2**: Blocos no JSON substituem completamente os blocos padrão.
- Ao trocar de modelo, `trocar_modelo()` emite `AvisoModelo` (nunca
  `ValueError`) quando a proporção difere > 5%, alguma dimensão cai > 20%, ou
  o conjunto de blocos/campos muda — assim dá para forçar a troca se quiser.
- Quando a troca envolve modelos de versões diferentes (v1 → v2), um aviso
  adicional é emitido sobre a mudança de schema.
- Novo JSON gerado pela GUI é sempre **v2**.
