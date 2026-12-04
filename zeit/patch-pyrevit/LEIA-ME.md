# Patch da Zeit no servidor Routes do pyRevit

Guardado aqui em 04/12/2026 porque o arquivo alterado fica em `C:\Program Files\pyRevit-Master\`, fora de qualquer controle de versão, e uma atualização do pyRevit o sobrescreve.

## O que o patch faz
No arquivo `pyrevitlib\pyrevit\routes\server\server.py` (pyRevit 6.5.3), duas funções passam a não fazer nada:

- `HttpRequestHandler.log_message`: o registro de acesso de cada chamada.
- `ThreadedHttpServer.handle_error`: a impressão do erro quando o cliente desiste da chamada.

Sem isso, o servidor escreve na janela de saída do pyRevit a partir de uma thread de fundo, a janela não pode ser criada ali e o Revit 2025 em diante fecha inteiro. Aplicado em 27/08/2026; marcador no código: `ZEIT PATCH 2026-08-27`.

## Arquivos
- `server.py.original`: como veio no pyRevit 6.5.3.
- `server.py.com-patch`: como está em uso.
- `conferir_patch.py`: só lê e diz se o patch ainda está lá. Rodar depois de qualquer atualização do pyRevit.

## Outras duas dependências fora do repositório
- `C:\ProgramData\pyRevit\pyRevit_config.ini` precisa da seção `[mcp-server-for-revit-python.extension]` com `disabled = false` e `private_repo = true`.
- Mudança em qualquer arquivo de `revit_mcp\` só entra depois de fechar e reabrir o Revit.

## Cópia que o Revit carrega
O Revit não lê este repositório. Ele carrega `%APPDATA%\pyRevit\Extensions\mcp-server-for-revit-python.extension\revit_mcp\`. As duas pastas `revit_mcp` têm de ficar idênticas; depois de mexer numa, copiar para a outra e conferir com `diff -rq`.
