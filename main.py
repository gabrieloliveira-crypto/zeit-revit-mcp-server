# -*- coding: utf-8 -*-
import os
import sys
import httpx
import anyio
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
              size=0, error="", data: Optional[Dict] = None) -> None:
    """Acrescenta uma linha ao registro. Nunca levanta erro."""
    if not _LOG_PATH:
        return
    try:
        import json
        import time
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


async def revit_image(endpoint: str, ctx: Context = None) -> Union[Image, str]:
    """GET request that returns an Image object"""
    import time
    started = time.perf_counter()
    try:
        client = _get_client()
        response = await client.get(endpoint, timeout=60.0)
        _log_call("GET", endpoint, started, status=response.status_code,
                  ok=response.status_code == 200, size=len(response.content))

        if response.status_code == 200:
            data = response.json()
            image_bytes = base64.b64decode(data["image_data"])
            return Image(data=image_bytes, format="png")
        else:
            return f"Error: {response.status_code} - {response.text}"
    except Exception as e:
        _log_call("GET", endpoint, started, error=type(e).__name__)
        # ZEIT 2026-12-04: o tipo do erro vai junto; timeout do httpx tem texto vazio.
        return f"Error: {type(e).__name__}: {e}"


async def _revit_call(method: str, endpoint: str, data: Dict = None, ctx: Context = None, 
                     timeout: float = 30.0, params: Dict = None) -> Union[Dict, str]:
    """Internal function handling all HTTP calls"""
    import time
    started = time.perf_counter()
    try:
        client = _get_client()

        if method == "GET":
            response = await client.get(endpoint, params=params, timeout=timeout)
        else:  # POST
            response = await client.post(
                endpoint,
                json=data,
                headers={"Content-Type": "application/json"},
                timeout=timeout,
            )

        _log_call(method, endpoint, started, status=response.status_code,
                  ok=_response_ok(response), size=len(response.content), data=data)
        return response.json() if response.status_code == 200 else f"Error: {response.status_code} - {response.text}"
    except Exception as e:
        _log_call(method, endpoint, started, error=type(e).__name__, data=data)
        # ZEIT 2026-12-04: antes voltava "Error: " vazio quando estourava o tempo
        # (ReadTimeout nao tem texto). Agora diz o tipo e avisa que o Revit pode
        # ainda estar executando a chamada.
        aviso = ""
        if isinstance(e, httpx.TimeoutException):
            aviso = (" (tempo esgotado em {:.0f} s; o Revit pode ainda estar executando: "
                     "confira o resultado em chamada separada antes de repetir)").format(timeout)
        return f"Error: {type(e).__name__}: {e}{aviso}"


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