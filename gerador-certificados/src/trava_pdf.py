"""
trava_pdf.py
Uma trava única para todo uso do PyMuPDF fora da thread principal.

O PyMuPDF não pode ser usado por duas threads ao mesmo tempo (o contexto do
MuPDF é global): a prévia, a miniatura do modelo, a otimização, a análise
de marcadores e a geração rodando juntas podiam corromper um PDF ou derrubar
o programa. Toda tarefa que abre, desenha ou grava PDF segura esta trava.

É reentrante: quem já a segura pode chamar funções que também a pedem
(por exemplo, `gerar_certificados` chama `gerar_certificado`). A geração em
lote segura a trava por certificado, e não pelo lote inteiro, para que uma
prévia pedida no meio dela espere só o certificado em andamento.
"""

from __future__ import annotations

import threading

TRAVA_PDF = threading.RLock()
