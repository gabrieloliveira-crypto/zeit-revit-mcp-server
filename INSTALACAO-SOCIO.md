# Instalar o MCP do Revit da Zeit neste computador

> **Como usar:** abra o Claude Code (app ou terminal) numa pasta qualquer deste PC (ex.: `C:\Users\<seu usuário>`), cole o conteúdo deste arquivo inteiro na conversa e mande executar. O Claude vai rodar os comandos abaixo um a um, conferindo cada etapa. As partes marcadas **[VOCÊ]** são as únicas que exigem ação humana.

---

## Instruções para o Claude Code

Você está instalando, na máquina do usuário, o mesmo MCP do Revit que já roda na máquina do Gabriel (Zeit Engenharia). É o projeto aberto `revit-mcp-server` (servidor Python/FastMCP) mais uma extensão do pyRevit que roda dentro do Revit e expõe a API pela porta 48884. O código está no fork público da Zeit no GitHub: `gabrieloliveira-crypto/zeit-revit-mcp-server` (branch `master`, este arquivo fica na raiz). O repositório é público: o clone não precisa de permissão, mas o Git do Windows às vezes pede login mesmo assim (ver etapa 3).

Regras:
- Rode os comandos pela ferramenta **PowerShell**, um de cada vez, e confira o resultado antes de seguir. PowerShell 5.1 não aceita `&&`.
- Não invente caminhos. Use `$env:USERPROFILE` e `$env:APPDATA` em vez de digitar o nome do usuário.
- Se uma etapa falhar, pare, mostre o erro e proponha a correção. Não pule etapas.
- Ao final, faça o teste da etapa 8 e só diga que terminou se ele passar.

### Etapa 0. Pré-requisitos (só conferir)

Confira e relate ao usuário o que existe e o que falta:

```powershell
Get-ChildItem "C:\Program Files\Autodesk" | Where-Object Name -like "Revit 20*" | Select-Object -ExpandProperty Name
git --version
Test-Path "C:\Program Files\pyRevit-Master"; Test-Path "$env:APPDATA\pyRevit-Master"
Get-Command pyrevit -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
Get-Command claude -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
```

Precisa de: Revit 2024, 2025, 2026 ou 2027; Git; pyRevit. Se faltar Git, instale com `winget install --id Git.Git -e --source winget`. Se o Revit for 2023 ou anterior, pare: não é compatível.

- **pyRevit:** basta um dos dois `Test-Path` dar `True`. O instalador atual instala só para o usuário (`%APPDATA%\pyRevit-Master`); instalações antigas ficam em `C:\Program Files\pyRevit-Master`. Se os dois derem `False`, vá para a etapa 1.
- **Comando `claude` ausente** é normal para quem usa o Claude Code pelo app desktop: não é erro, só muda a etapa 7.

### Etapa 1. pyRevit (só se não estiver instalado)

**[VOCÊ]** Baixe o instalador em https://github.com/pyrevitlabs/pyRevit/releases (o `.exe` mais recente) e instale aceitando os padrões. Depois diga ao Claude que terminou.

Claude: depois que o usuário confirmar, confira de novo com os dois `Test-Path` da etapa 0 e `pyrevit env`. Se o comando `pyrevit` não for encontrado, feche e abra o PowerShell de novo (o instalador acrescenta ao PATH).

### Etapa 2. Instalar o `uv` (gerenciador Python)

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Depois confira (pode precisar reabrir o terminal para o PATH atualizar):

```powershell
& "$env:USERPROFILE\.local\bin\uv.exe" --version
```

### Etapa 3. Clonar o repositório da Zeit

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\zeit-dev" | Out-Null
git clone https://github.com/gabrieloliveira-crypto/zeit-revit-mcp-server.git "$env:USERPROFILE\zeit-dev\revit-mcp-server"
```

Se o Git pedir login do GitHub e a janela do navegador travar, troque para o login por código e rode o clone de novo:

```powershell
git config --global credential.gitHubAuthModes device
```

Aí o Git mostra um código de 8 letras: **[VOCÊ]** abre https://github.com/login/device, digita o código e autoriza.

Confira que clonou direito:

```powershell
Get-ChildItem "$env:USERPROFILE\zeit-dev\revit-mcp-server" | Select-Object -ExpandProperty Name
```

Tem que aparecer, entre outros, `main.py`, `startup.py`, `revit_mcp` e `pyproject.toml`.

### Etapa 4. Instalar as dependências Python

```powershell
& "$env:USERPROFILE\.local\bin\uv.exe" --directory "$env:USERPROFILE\zeit-dev\revit-mcp-server" sync
```

Se não houver Python 3.11 ou superior no PC, o `uv` baixa um sozinho. Ao terminar deve existir a pasta `.venv` dentro do repositório.

### Etapa 5. Instalar a extensão dentro do pyRevit

A extensão é uma cópia da pasta do repositório dentro da pasta de extensões do pyRevit, com o nome terminando em `.extension` (o pyRevit só carrega `startup.py` e a pasta `revit_mcp`). Copiar com `robocopy`, que exclui as pastas de verdade (`Copy-Item -Exclude` não exclui pasta inteira e levava `.venv` e `.git` junto):

```powershell
$ext = "$env:APPDATA\pyRevit\Extensions\mcp-server-for-revit-python.extension"
New-Item -ItemType Directory -Force "$env:APPDATA\pyRevit\Extensions" | Out-Null
if (Test-Path $ext) { Rename-Item $ext "$ext.bak-$(Get-Date -Format yyyyMMdd-HHmm)" }
robocopy "$env:USERPROFILE\zeit-dev\revit-mcp-server" $ext /E /XD .venv .git .pytest_cache __pycache__ log tests /NFL /NDL /NJH /NP
Test-Path "$ext\startup.py"; Test-Path "$ext\revit_mcp"; Test-Path "$ext\.venv"
```

Os dois primeiros `Test-Path` têm que dar `True` e o terceiro `False`. O `robocopy` termina com código 1 quando copiou arquivos: isso é sucesso.

### Etapa 6. Ligar o Routes e a extensão no pyRevit

São duas coisas, e as duas são obrigatórias: o servidor Routes (porta 48884) e a própria extensão, que vem **desligada** de fábrica (`"default_enabled": "False"` no `extension.json`). Sem a segunda, a porta responde mas a rota `revit_mcp` dá erro 500 "Route does not exist".

Achar o arquivo de configuração do pyRevit. Instalação só para o usuário fica em `%APPDATA%`; para todos os usuários, em `ProgramData`:

```powershell
$cfg = @("$env:APPDATA\pyRevit\pyRevit_config.ini", "C:\ProgramData\pyRevit\pyRevit_config.ini") | Where-Object { Test-Path $_ } | Select-Object -First 1
$cfg
```

Se não achar nenhum, **[VOCÊ]** abre o Revit uma vez (o pyRevit cria o arquivo ao carregar), fecha, e o Claude roda de novo.

Ligar o Routes:

```powershell
pyrevit configs routes enable
pyrevit configs routes port 48884
```

Se der erro de permissão (arquivo em `ProgramData`), **[VOCÊ]** abre um PowerShell como administrador e roda os dois comandos lá. Alternativa pela interface: no Revit, aba pyRevit, Settings, seção Routes, marcar "Enable Routes Server", salvar.

Ligar a extensão (acrescenta a seção só se ainda não existir; com o arquivo em `ProgramData`, rodar como administrador):

```powershell
$txt = Get-Content $cfg -Raw
if ($txt -notmatch '\[mcp-server-for-revit-python\.extension\]') { Add-Content -Path $cfg -Value "`r`n[mcp-server-for-revit-python.extension]`r`ndisabled = false" -Encoding utf8 }
Select-String -Path $cfg -Pattern '^\[routes\]','^\[mcp-server-for-revit-python\.extension\]' -Context 0,2
```

Tem que aparecer `enabled = true` embaixo de `[routes]` e `disabled = false` embaixo da seção da extensão.

### Etapa 7. Cadastrar o servidor no Claude Code

**Se o comando `claude` existe** (etapa 0):

```powershell
claude mcp add revit --scope user -e UV_LINK_MODE=copy -- "$env:USERPROFILE\.local\bin\uv.exe" --directory "$env:USERPROFILE\zeit-dev\revit-mcp-server" run main.py
claude mcp get revit
```

**Se usa só o app desktop** (sem o comando `claude`): editar `%USERPROFILE%\.claude.json` com a ferramenta de editar arquivo, depois de copiar o arquivo para `.claude.json.bak`. Dentro do objeto de primeiro nível `mcpServers` (criar se não existir), acrescentar a entrada abaixo, trocando `<USERPROFILE>` pelo valor real de `$env:USERPROFILE` com as barras dobradas:

```json
"revit": {
  "type": "stdio",
  "command": "<USERPROFILE>\\.local\\bin\\uv.exe",
  "args": ["--directory", "<USERPROFILE>\\zeit-dev\\revit-mcp-server", "run", "main.py"],
  "env": {"UV_LINK_MODE": "copy"}
}
```

Conferir que o JSON continua válido:

```powershell
Get-Content "$env:USERPROFILE\.claude.json" -Raw | ConvertFrom-Json | Select-Object -ExpandProperty mcpServers | Select-Object -ExpandProperty revit
```

### Etapa 8. Teste final

**[VOCÊ]** **Feche o Revit e abra de novo** (o Reload do pyRevit num Revit já aberto não basta depois de instalar a extensão e ligar o Routes). Abra um Revit só (se abrir dois, o segundo pega a porta 48885 e o MCP não acha) e qualquer projeto `.rvt`. Espere a aba pyRevit carregar. Depois diga ao Claude que está pronto.

Claude: confira primeiro direto na porta, sem o MCP no meio:

```powershell
Invoke-RestMethod "http://localhost:48884/revit_mcp/status/"
```

Tem que voltar um JSON com `status: active`. Se der `Unable to connect` ou 500, veja "Problemas comuns" abaixo.

Depois, **[VOCÊ]** abre uma **conversa nova** no Claude Code (a conversa em que o servidor foi cadastrado não carrega as ferramentas dele) e pergunta: "qual o status do Revit e qual o nome do modelo aberto?". Ele deve responder usando `get_revit_status` e `get_revit_model_info`. Se funcionar, a instalação acabou.

---

## Problemas comuns (aprendidos na máquina do Gabriel e do Juan)

**`/status/` dá 500 "Route does not exist".** A extensão está desligada: falta a seção `[mcp-server-for-revit-python.extension]` com `disabled = false` (etapa 6). Depois de acrescentar, feche e abra o Revit.

**"No active Revit document" ou "All connection attempts failed" com o arquivo aberto.** O pyRevit subiu o Routes em outra porta, em geral a 48885 (segundo Revit aberto, ou porta ocupada). Descubra a porta pelo processo do Revit:

```powershell
$pid_revit = (Get-Process Revit).Id; Get-NetTCPConnection -State Listen -OwningProcess $pid_revit | Select-Object LocalPort
```

Se for 48885, feche os Revits extras e abra um só. Para usar dois Revit de propósito, cadastre um segundo servidor `revit2` igual ao da etapa 7 com `REVIT_PORT=48885` no `env`.

**Aba pyRevit não aparece no Revit.** pyRevit não carregou. Rode `pyrevit attach master default --installed` (como administrador se o pyRevit foi instalado para todos os usuários) e abra o Revit de novo.

**Extensão não carrega (sem erro, mas `/status/` dá 404).** Confira que a pasta se chama exatamente `mcp-server-for-revit-python.extension` e que `startup.py` está na raiz dela.

**Revit 2026 fecha sozinho quando uma chamada é cancelada.** Bug do servidor Routes do pyRevit com .NET 8. O patch está em `zeit\patch-pyrevit\` deste repositório, com LEIA-ME.

**O servidor devolve erro "rolled_back".** O Revit desfez a transação (elemento dentro de grupo de modelo, parede com altura quase zero). Antes desta versão isso voltava como "success" e a mudança sumia em silêncio. Trabalhar em lotes pequenos e sempre conferir numa chamada separada se gravou.

**Acentos corrompem.** Textos com acento mandados pelo código chegam errados no Revit (`Ã¡`) e caminhos com acento criam pastas duplicadas. Montar acentos com `unichr(0xE1)` etc. e derivar caminhos de `doc.PathName`, nunca digitar "Área de Trabalho" no código.

**Cada chamada já abre uma transação.** Não criar `DB.Transaction` própria no código enviado (erro "Starting a new transaction is not permitted").

**`ElementId(int)` ambíguo no IronPython.** Usar `DB.ElementId(System.Int64(id))`. `ElementId.IntegerValue` não existe no Revit 2024 em diante: usar `.Value`.
