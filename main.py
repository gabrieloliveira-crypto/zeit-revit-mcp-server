# -*- coding: utf-8 -*-
import asyncio
import os
import re
import sys
import time
import httpx
import anyio
import fila_revit
from mcp.server.fastmcp import FastMCP, Image, Context
import base64
from typing import Optional, Dict, Any, Union

# Create a generic MCP server for interacting with Revit
# Use stateless_http=True and json_response=True for better compatibility
mcp = FastMCP(
    "Revit MCP Server", 
    host="127.0.0.1", 
    port=8000,
    stateless_http=True,
    json_response=True
)

# Configuration
REVIT_HOST = os.environ.get("REVIT_HOST", "localhost")
# Default pyRevit Routes port. A second Revit instance binds to 48885, so a
# second MCP entry ("revit2") sets REVIT_PORT=48885 to talk to that one.
REVIT_PORT = int(os.environ.get("REVIT_PORT", "48884"))
BASE_URL = f"http://{REVIT_HOST}:{REVIT_PORT}/revit_mcp"

# Shared HTTP client with keep-alive connection pooling. Reusing a single
# AsyncClient across all tool calls avoids the per-request TCP/handshake cost
# of creating a new client each time — meaningful when a session fires dozens
# of calls at the local Routes server.
_http_client: Optional[httpx.AsyncClient] = None


def _get_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            base_url=BASE_URL,
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
        )
    return _http_client


# --- ZEIT 2026-12-04: registro de chamadas (um JSON por linha) -------------
# So metadados: quando, porta, rota, duracao, resultado e tamanho. Nao grava o
# codigo enviado nem a resposta. Serve para medir uso por ferramenta e tempo.
# Desligar: REVIT_MCP_LOG=0. Trocar o arquivo: REVIT_MCP_LOG=<caminho>.
_LOG_ENV = os.environ.get("REVIT_MCP_LOG", "")
_LOG_PATH = None if _LOG_ENV == "0" else (
    _LOG_ENV or os.path.join(os.path.dirname(os.path.abspath(__file__)), "log", "chamadas.jsonl")
)


def _log_call(method: str, endpoint: str, started: float, *, status=None, ok=False,
              size=0, error="", data: Optional[Dict] = None, motivo="", op=None, tardia=False) -> None:
    """Acrescenta uma linha ao registro. Nunca levanta erro."""
    if not _LOG_PATH:
        return
    try:
        import json
        from datetime import datetime

        entry = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "porta": REVIT_PORT,
            "metodo": method,
            "rota": endpoint.split("?")[0],
            "ms": int((time.perf_counter() - started) * 1000),
            "http": status,
            "ok": bool(ok),
            "bytes": int(size),
        }
        if error:
            entry["erro"] = str(error)[:200]
        if motivo:
            entry["motivo"] = motivo
        if op:
            entry["op"] = op
        if tardia:
            entry["tardia"] = True
        if isinstance(data, dict) and "code" in data:
            entry["codigo_chars"] = len(str(data.get("code") or ""))
            entry["descricao"] = str(data.get("description") or "")[:60]
        os.makedirs(os.path.dirname(_LOG_PATH), exist_ok=True)
        with open(_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _response_ok(response) -> bool:
    """200 nem sempre e sucesso: a rota pode responder status 'error' ou 'rolled_back'."""
    if response.status_code != 200:
        return False
    try:
        body = response.json()
        return not (isinstance(body, dict) and body.get("status") in ("error", "rolled_back"))
    except Exception:
        return True


async def revit_get(endpoint: str, ctx: Context = None, **kwargs) -> Union[Dict, str]:
    """Simple GET request to Revit API"""
    return await _revit_call("GET", endpoint, ctx=ctx, **kwargs)


async def revit_post(endpoint: str, data: Dict[str, Any], ctx: Context = None, **kwargs) -> Union[Dict, str]:
    """Simple POST request to Revit API"""
    return await _revit_call("POST", endpoint, data=data, ctx=ctx, **kwargs)


def _motivo(response) -> str:
    """Por que falhou, em uma linha, sem codigo: nomes entre aspas e caminhos saem mascarados."""
    try:
        body = response.json()
    except Exception:
        return "resposta sem JSON"
    if not isinstance(body, dict):
        return ""
    linhas = str(body.get("error") or body.get("status") or "").strip().splitlines()
    txt = linhas[0] if linhas else ""
    tipo = str(body.get("error_type") or "")
    if tipo and tipo not in txt:
        txt = tipo + ": " + txt
    falhas = [str(f.get("description", "")) for f in body.get("failures") or [] if isinstance(f, dict)]
    if falhas:
        txt += " | " + "; ".join(falhas[:3])
    txt = re.sub(r"[A-Za-z]:[\\\\/][^\"'<>|]*", "<caminho>", txt)
    txt = re.sub(r"'[^']*'|\"[^\"]*\"", "'...'", txt)
    return txt[:200]


# --- ZEIT 2026-12-29: uma chamada por vez (motivo em fila_revit.py) ---------
# Quando o tempo acaba, o pedido continua no Revit. Aqui ele tambem continua: fica em
# segundo plano segurando a vez, e o resultado e entregue na chamada seguinte, que NAO e
# enviada, porque quem chamou decidiu sem saber no que a anterior deu.
ESPERA_FILA = float(os.environ.get("REVIT_MCP_ESPERA_FILA", "25"))
TETO_RESPOSTA = 3600.0
_pendente: Optional[Dict[str, Any]] = None      # a chamada deste servidor que passou do tempo


async def _http(method, endpoint, data, params, timeout):
    client = _get_client()
    if method == "GET":
        return await client.get(endpoint, params=params, timeout=timeout)
    return await client.post(endpoint, json=data, headers={"Content-Type": "application/json"}, timeout=timeout)


async def _pega_vez(fila) -> bool:
    fim = time.monotonic() + ESPERA_FILA
    while not fila.tenta():
        if time.monotonic() >= fim:
            return False
        await asyncio.sleep(0.1)
    return True


async def _sincroniza() -> bool:
    """Sondas ate a porta devolver a resposta da propria sonda. False se o tempo acabar."""
    fim = time.monotonic() + ESPERA_FILA
    passos = fila_revit.passos_sonda()
    try:
        codigo, op, pausa = next(passos)
        while True:
            await asyncio.sleep(pausa)
            resta = fim - time.monotonic()
            if resta <= 0:
                return False
            try:
                r = await _http("POST", "/execute_code/", {"code": codigo, "description": "sonda da fila"}, None, resta)
                corpo = r.json()
            except httpx.ConnectError:
                return True                     # Revit fechado: nada mais roda ali
            except httpx.HTTPError:
                return False
            except ValueError:
                corpo = None
            codigo, op, pausa = passos.send(corpo)
    except StopIteration as e:
        return bool(e.value)


def _texto_erro(e) -> str:
    # ZEIT 2026-12-04: o tipo do erro vai junto; ha excecao do httpx com texto vazio.
    txt = "Error: {}: {}".format(type(e).__name__, e)
    if isinstance(e, httpx.ConnectError):
        return txt + " (nenhum Revit responde na porta {}; nada foi enviado)".format(REVIT_PORT)
    return txt + (" (a conexao caiu depois do envio: nao se sabe se o Revit executou; "
                  "confira o modelo antes de repetir)")


async def _executa(fila, op, method, endpoint, data, params, started, reg):
    """Envia, registra e devolve a vez. Devolve (response, None) ou (None, texto do erro)."""
    try:
        enviar = data
        if endpoint == "/execute_code/" and isinstance(data, dict):
            enviar = dict(data, code=fila_revit.assina(data.get("code") or "", op))
        try:
            r = await _http(method, endpoint, enviar, params, httpx.Timeout(10.0, read=TETO_RESPOSTA))
        except Exception as e:
            if isinstance(e, httpx.ConnectError):
                fila.limpa()
            _log_call(method, endpoint, started, error=type(e).__name__, data=data, op=op, tardia=reg["tardia"])
            return None, _texto_erro(e)
        try:
            minha = fila_revit.resposta_minha(r.json(), op) if enviar is not data else None
        except ValueError:
            minha = None
        if minha is False:
            _log_call(method, endpoint, started, status=r.status_code, error="RespostaTrocada", data=data, op=op,
                      tardia=reg["tardia"])
            return None, ("Error: RESPOSTA TROCADA: o Revit devolveu a resposta de outra chamada. Nao se sabe se "
                          "a sua (operacao {}) executou; confira o modelo antes de repetir").format(op)
        ok = _response_ok(r)
        _log_call(method, endpoint, started, status=r.status_code, ok=ok, size=len(r.content), data=data,
                  motivo="" if ok else _motivo(r), op=op, tardia=reg["tardia"])
        fila.limpa()
        return r, None
    finally:
        fila.solta()


def _resumo(resultado) -> str:
    r, erro = resultado
    if erro:
        return erro
    try:
        body = r.json()
    except ValueError:
        return r.text[:4000]
    if "image_data" in body:
        return "imagem gerada (peca de novo para ve-la)"
    from tools.utils import format_response
    return format_response(body)[:4000]


async def _chama(method, endpoint, data=None, params=None, timeout=30.0):
    """Uma chamada, na vez dela. Devolve (response, None) ou (None, texto do erro)."""
    global _pendente
    started = time.perf_counter()

    ant = _pendente
    if ant:
        await asyncio.wait({ant["tarefa"]}, timeout=ESPERA_FILA)
        if not ant["tarefa"].done():
            _log_call(method, endpoint, started, error="NaoEnviada", data=data)
            return None, ("Error: NAO ENVIADA: a operacao anterior '{}' ({}) ainda roda no Revit ha {:.0f} s. Espere e "
                          "consulte get_revit_status; veja se ha caixa de dialogo aberta. Nao repita a anterior."
                          ).format(ant["descricao"], ant["op"], time.time() - ant["inicio"])
        if _pendente is ant:
            _pendente = None
            _log_call(method, endpoint, started, error="NaoEnviada", data=data)
            return None, ("NAO ENVIADA. Antes, o resultado da operacao que tinha passado do tempo, '{}' ({}):\n{}\n---\n"
                          "Ela ja terminou. Se a chamada de agora ainda fizer sentido, envie de novo."
                          ).format(ant["descricao"], ant["op"], _resumo(ant["tarefa"].result()))

    fila = fila_revit.Fila(REVIT_PORT)
    if not await _pega_vez(fila):
        _log_call(method, endpoint, started, error="NaoEnviada", data=data)
        return None, "Error: NAO ENVIADA: o Revit da porta {} esta ocupado com {}. Tente daqui a pouco.".format(
            REVIT_PORT, fila.quem())
    entregue = False
    try:
        if fila.em_andamento():                 # quem enviou a ultima morreu sem resposta
            quem = fila.quem()
            if not await _sincroniza():
                _log_call(method, endpoint, started, error="NaoEnviada", data=data)
                return None, ("Error: NAO ENVIADA: {} ficou sem resposta e o Revit ainda nao liberou. "
                              "Veja se ha caixa de dialogo aberta.").format(quem)
            fila.limpa()
        op = fila_revit.nova_op()
        descricao = str((data or {}).get("description") or endpoint)[:80]
        fila.marca(op, descricao)
        reg = {"tardia": False, "op": op, "descricao": descricao, "inicio": time.time()}
        reg["tarefa"] = asyncio.create_task(_executa(fila, op, method, endpoint, data, params, started, reg))
        entregue = True                         # daqui em diante a tarefa devolve a vez
    finally:
        if not entregue:
            fila.solta()

    try:
        await asyncio.wait({reg["tarefa"]}, timeout=timeout)
    except asyncio.CancelledError:              # a conversa cancelou; o Revit nao para
        if not reg["tarefa"].done():
            reg["tardia"] = True
        _pendente = reg
        raise
    if reg["tarefa"].done():
        return reg["tarefa"].result()
    reg["tardia"] = True
    _pendente = reg
    _log_call(method, endpoint, started, error="ReadTimeout", data=data, op=op)
    return None, ("Error: ReadTimeout: (tempo esgotado em {:.0f} s; o Revit pode ainda estar executando a operacao {}. "
                  "NAO repita: a proxima chamada traz o resultado dela)").format(timeout, op)


async def _status(method, endpoint, timeout):
    """/status/ responde fora da API do Revit: nao entra na fila e conta o que esta rodando."""
    started = time.perf_counter()
    try:
        r = await _http(method, endpoint, None, None, timeout)
    except Exception as e:
        _log_call(method, endpoint, started, error=type(e).__name__)
        return "Error: {}: {}".format(type(e).__name__, e)
    _log_call(method, endpoint, started, status=r.status_code, ok=_response_ok(r), size=len(r.content),
              motivo="" if _response_ok(r) else _motivo(r))
    if r.status_code != 200:
        return f"Error: {r.status_code} - {r.text}"
    body = r.json()
    fila = fila_revit.Fila(REVIT_PORT)
    if isinstance(body, dict) and fila.em_andamento():
        body["operacao_em_andamento"] = fila.quem()
    return body


async def revit_image(endpoint: str, ctx: Context = None) -> Union[Image, str]:
    """GET request that returns an Image object"""
    r, erro = await _chama("GET", endpoint, timeout=60.0)
    if erro:
        return erro
    if r.status_code != 200:
        return f"Error: {r.status_code} - {r.text}"
    try:
        return Image(data=base64.b64decode(r.json()["image_data"]), format="png")
    except Exception as e:
        return f"Error: {type(e).__name__}: {e}"


async def _revit_call(method: str, endpoint: str, data: Dict = None, ctx: Context = None, 
                     timeout: float = 30.0, params: Dict = None) -> Union[Dict, str]:
    """Internal function handling all HTTP calls"""
    if endpoint == "/status/":
        return await _status(method, endpoint, timeout)
    r, erro = await _chama(method, endpoint, data, params, timeout)
    if erro:
        return erro
    if r.status_code != 200:
        return f"Error: {r.status_code} - {r.text}"
    try:
        return r.json()
    except ValueError as e:
        return f"Error: {type(e).__name__}: {e}"


# Register all tools BEFORE the main block
from tools import register_tools
register_tools(mcp, revit_get, revit_post, revit_image)


async def run_combined_async():
    """Run server with both SSE and streamable-http endpoints.

    This allows clients to connect via either:
    - SSE: GET /sse, POST /messages/
    - Streamable-HTTP: POST/GET /mcp
    """
    import uvicorn

    # Get the streamable-http app first - it has the proper lifespan
    # that initializes the session manager's task group
    http_app = mcp.streamable_http_app()

    # Get SSE routes (SSE doesn't need special lifespan - it creates
    # task groups per-request in connect_sse())
    sse_app = mcp.sse_app()

    # Add SSE routes to the http app (preserving its lifespan)
    for route in sse_app.routes:
        http_app.routes.append(route)

    config = uvicorn.Config(
        http_app,
        host=mcp.settings.host,
        port=mcp.settings.port,
        log_level=mcp.settings.log_level.lower(),
    )
    server = uvicorn.Server(config)
    await server.serve()


if __name__ == "__main__":
    transport = "stdio"

    if "--sse" in sys.argv:
        transport = "sse"
    elif "--http" in sys.argv or "--streamable-http" in sys.argv:
        transport = "streamable-http"
    elif "--combined" in sys.argv:
        # Run both SSE and streamable-http transports simultaneously
        print("Starting combined server with SSE (/sse, /messages/) and streamable-http (/mcp) endpoints...")
        anyio.run(run_combined_async)
        sys.exit(0)

    mcp.run(transport=transport)
