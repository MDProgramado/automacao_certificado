# Checklist — teste do `.exe` numa máquina sem Python

Faça antes de distribuir uma versão nova. Use **dados fictícios** (a
planilha abaixo) — nunca a planilha real de inscritos.

## Preparação

- [ ] Máquina Windows 10/11 **sem Python instalado** (ou uma conta de
      usuário nova / máquina virtual / Windows Sandbox).
- [ ] Copie `dist\GeradorCertificados\` inteira (zip) para a máquina e
      extraia em uma pasta qualquer, por exemplo `Downloads\Gerador`.
- [ ] Anote o conteúdo da pasta extraída (para conferir no fim que nada foi
      gravado lá).
- [ ] Crie `participantes_teste.csv` com:

```csv
Nome completo,E-mail,Palestra,Você assistiu a palestra completa?
ANA SOUZA,ana@exemplo.com,Química e Arte,Sim
Bruno Costa,bruno@exemplo.com,Química e Arte,Sim
Bruno Costa Sobrinho,bruno@exemplo.com,Química e Arte,Sim
Carla Nunes,,Química e Arte,Sim
Davi Lima,davi@exemplo,Química e Arte,Sim
Maria Clara Fernandes de Albuquerque Nascimento,maria@exemplo.com,Química e Arte,Sim
```

## Primeira execução

- [ ] Dois cliques em `GeradorCertificados.exe`: abre em até ~10 s, sem
      janela preta de console e sem erro de DLL. (Se faltar DLL: instalar o
      "Microsoft Visual C++ Redistributable x64" e anotar no LEIA-ME.)
- [ ] SmartScreen/antivírus: anote se avisou (o `.exe` não é assinado).
- [ ] Aparece a janela de boas-vindas; fechar e reabrir o programa: ela não
      volta.
- [ ] `%APPDATA%\GeradorCertificados\` foi criada, com `modelos\` contendo o
      modelo padrão (`Certificado eqd.pdf` + `.json`).
- [ ] `instalar_atalho.bat` cria o atalho na Área de Trabalho, e o atalho
      abre o programa.

## Importar modelo por marcadores

- [ ] Aba **Importar modelo** → escolher um PDF com `[Nome do Participante]`
      etc.: aparece um seletor por marcador, com sugestão.
- [ ] Trocar um seletor e fechar o programa; reabrir e importar de novo: a
      escolha foi lembrada.
- [ ] Linha de fontes: com a fonte ausente aparece "⚠ ... substituída por";
      copiar o `.ttf` para `fontes\` (botão "Abrir pasta de fontes") e
      "Verificar fontes de novo": vira "✓".
- [ ] Um PDF **sem** marcadores leva ao editor de posições.

## Gerar

- [ ] Carregar `participantes_teste.csv`; preencher o Bloco 3 (dados do
      evento).
- [ ] "GERAR TODOS" abre **Conferir antes de gerar**:
  - [ ] a imagem da frase aparece com "Maria Clara Fernandes de Albuquerque
        Nascimento" (o nome mais longo), sem colchetes;
  - [ ] "ANA SOUZA" → "Ana Souza"; desmarcar "Padronizar nomes" volta para
        "ANA SOUZA";
  - [ ] Carla: "sem e-mail", desmarcada; Davi: "e-mail inválido"; os dois
        Brunos: "duplicado";
  - [ ] duplo clique na Carla → digitar `carla@exemplo.com` → ela passa a
        "ok" e é marcada; o botão mostra a nova contagem;
  - [ ] Espaço sobre o Bruno Sobrinho o exclui e o outro Bruno vira "ok".
- [ ] Confirmar: os PDFs vão para
      `%APPDATA%\GeradorCertificados\saida\AAAA-MM-DD_HHMM_<evento>\`, e o
      botão "Abrir pasta" abre essa pasta.
- [ ] Abrir 2 certificados: texto certo, fundo intacto, nada de `[`.
- [ ] Gerar de novo no mesmo minuto: o segundo lote vai para uma pasta nova
      (`..._2`), sem mexer no primeiro.
- [ ] Gerar e cancelar no meio: a aba "Enviar por e-mail" recebe só os
      certificados que saíram, e a pasta tem `lista_envio.csv`.
- [ ] Gerar um lote e, enquanto roda, pedir a pré-visualização: a prévia
      aparece (espera o certificado em andamento) e nada trava.

## Otimizar modelo

- [ ] "Otimizar modelo..." no modelo padrão: mostra antes/depois em MB e a
      diferença visual; `_original_<nome>.pdf` aparece em `modelos\` e não
      aparece na lista de modelos.

## Nada fora da pasta de dados

- [ ] A pasta extraída do programa está igual à anotada no início.
- [ ] `%TEMP%` não tem pastas `_MEI*` nem `preview-*` criadas pelo programa.

## Envio por e-mail (use só contas e endereços de teste seus)

- [ ] Troque os e-mails da planilha de teste por endereços SEUS (ex.:
      `seuemail+ana@gmail.com`, `seuemail+beto@gmail.com`).
- [ ] Aba **Enviar por e-mail** → "Escolher credentials.json..." → "Autorizar
      conta Google": o navegador abre; a tela pede só "Enviar e-mail em seu
      nome"; ao concluir, a aba mostra "✓ Conta Google autorizada".
- [ ] O token aparece no Gerenciador de Credenciais do Windows
      ("GeradorCertificados") e não há `token_gmail.json` na pasta do
      programa.
- [ ] "Enviar teste para mim": chega `[TESTE] ...` com o PDF, acentos certos
      no assunto, no corpo e no nome do anexo.
- [ ] "Enviar N e-mail(s)": a confirmação mostra a quantidade e o remetente;
      chegam os e-mails; `send_log.csv` na pasta da execução tem uma linha
      `enviado` por pessoa.
- [ ] Clicar "Enviar" de novo: 0 pendentes (todos pulados).
- [ ] Fechar o programa, reabrir, "Abrir outra execução..." na mesma pasta:
      a contagem mostra os já enviados.
- [ ] "Cancelar" durante um lote maior para depois do e-mail em andamento.
- [ ] "Desconectar" apaga a autorização; o próximo envio pede o navegador.

## Desinstalar

- [ ] Apagar a pasta do programa e `%APPDATA%\GeradorCertificados\` remove
      tudo; o atalho da Área de Trabalho pode ser apagado à mão.
