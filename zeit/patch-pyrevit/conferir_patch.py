# -*- coding: utf-8 -*-
"""Confere se o patch da Zeit no servidor Routes do pyRevit ainda esta aplicado.

Por que existe: sem o patch, o Revit 2025+ fecha inteiro quando uma chamada HTTP
do MCP e abortada (thread de fundo escrevendo na janela de saida do pyRevit).
Uma atualizacao do pyRevit sobrescreve o arquivo e o defeito volta.

Uso (so leitura, nao altera nada):
    python conferir_patch.py
Saida: codigo 0 se o patch esta la, 1 se sumiu, 2 se nao achou o arquivo.

Para reaplicar: abrir o PowerShell como administrador e copiar
server.py.com-patch desta pasta por cima do server.py do pyRevit, DEPOIS de
conferir que a versao do pyRevit e a mesma em que o patch foi feito (6.5.3).
Em versao diferente, refazer as duas alteracoes a mao (ver LEIA-ME.md).
"""
import os
import sys

ALVO = r"C:\Program Files\pyRevit-Master\pyrevitlib\pyrevit\routes\server\server.py"
VERSAO = r"C:\Program Files\pyRevit-Master\pyrevitlib\pyrevit\version"
MARCADOR = "ZEIT PATCH 2026-08-27"
ESPERADO = 2  # log_message e handle_error


def main():
    if not os.path.exists(ALVO):
        print("NAO ACHEI o arquivo do pyRevit: " + ALVO)
        return 2
    with open(ALVO, encoding="utf-8", errors="replace") as f:
        achados = f.read().count(MARCADOR)
    versao = "?"
    if os.path.exists(VERSAO):
        with open(VERSAO, encoding="utf-8", errors="replace") as f:
            versao = f.read().strip()
    print("pyRevit instalado: " + versao)
    if achados >= ESPERADO:
        print("OK: patch aplicado ({} marcadores).".format(achados))
        return 0
    print("ATENCAO: patch ausente ou incompleto ({} de {} marcadores). "
          "O Revit pode fechar quando uma chamada do MCP for abortada.".format(achados, ESPERADO))
    return 1


if __name__ == "__main__":
    sys.exit(main())
