# -*- coding: utf-8 -*-
"""main.py contra um Revit de mentira: uma chamada por vez, resposta conferida, motivo no registro."""
import asyncio
import importlib
import json
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]
from revit_falso import RevitFalso  # noqa: E402


@pytest.fixture
def m(tmp_path, monkeypatch):
    r = RevitFalso()
    monkeypatch.setenv("REVIT_PORT", str(r.porta))
    monkeypatch.setenv("REVIT_HOST", "127.0.0.1")
    monkeypatch.setenv("REVIT_MCP_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setenv("ZEIT_FILA_REVIT", str(tmp_path / "fila"))
    sys.modules.pop("main", None)
    mod = importlib.import_module("main")
    mod.revit = r
    mod.log = lambda: [json.loads(x) for x in open(tmp_path / "log.jsonl", encoding="utf-8")]
    yield mod
    r.fecha()


def ex(m, cod, **k):
    return m._revit_call("POST", "/execute_code/", data={"code": cod, "description": cod[:20]}, **k)


def test_chamadas_paralelas_recebem_a_propria_resposta(m):
    async def f():
        return await asyncio.gather(*[ex(m, "print('%s')\n#! dorme 0.2" % n) for n in "abc"])
    assert [r["output"] for r in asyncio.run(f())] == ["a", "b", "c"]


def test_depois_do_tempo_esgotado_entrega_o_resultado_antes_de_enviar_outra(m):
    async def f():
        a = await ex(m, "print('velha')\n#! dorme 1", timeout=0.3)
        b = await ex(m, "print('nova')")
        c = await ex(m, "print('nova')")
        return a, b, c
    a, b, c = asyncio.run(f())
    assert "tempo esgotado" in a
    assert "NAO ENVIAD" in b and "velha" in b
    assert c["output"] == "nova"
    assert len(m.revit.usuario()) == 2


def test_enquanto_a_anterior_roda_nada_e_enviado(m, monkeypatch):
    monkeypatch.setattr(m, "ESPERA_FILA", 0.2, raising=False)

    async def f():
        await ex(m, "print('velha')\n#! dorme 1.2", timeout=0.2)
        r = await ex(m, "print('nova')", timeout=0.2)
        n = len(m.revit.usuario())
        await asyncio.sleep(1.2)
        return r, n
    r, n = asyncio.run(f())
    assert "NAO ENVIAD" in r and n == 1


def test_status_nao_entra_na_fila_e_conta_o_que_roda(m):
    async def f():
        await ex(m, "print('velha')\n#! dorme 1", timeout=0.2)
        s = await m.revit_get("/status/", timeout=5.0)
        await asyncio.sleep(1)
        return s
    s = asyncio.run(f())
    assert s["status"] == "active" and "velha" in s["operacao_em_andamento"]


def test_resposta_de_outra_chamada_e_denunciada(m):
    """um cliente antigo, sem fila, entra no meio: a resposta trocada nao passa como boa"""
    import threading
    import urllib.request

    def antigo():
        q = urllib.request.Request("http://127.0.0.1:%d/revit_mcp/execute_code/" % m.revit.porta,
                                   json.dumps({"code": "print('antigo')\n#! dorme 0.6"}).encode(), {"Content-Type": "application/json"})
        urllib.request.urlopen(q, timeout=10).read()

    async def f():
        t = threading.Thread(target=antigo)
        t.start()
        await asyncio.sleep(0.2)
        r = await ex(m, "print('minha')\n#! dorme 0.4")
        d = await ex(m, "print('depois')")
        t.join()
        return r, d
    r, d = asyncio.run(f())
    assert isinstance(r, str) and "RESPOSTA TROCADA" in r
    assert d["output"] == "depois"


def test_registro_guarda_o_motivo(m):
    async def f():
        await ex(m, "#! erro")
        await ex(m, "#! recusa")
    asyncio.run(f())
    a, b = m.log()
    assert a["motivo"].startswith("AttributeError: Name") and not a["ok"]
    assert "elemento em grupo" in b["motivo"] and not b["ok"]


def test_registro_liga_o_tempo_esgotado_ao_fim_real(m):
    async def f():
        await ex(m, "#! dorme 0.8", timeout=0.2)
        await asyncio.sleep(1)
    asyncio.run(f())
    a, b = m.log()
    assert a["erro"] == "ReadTimeout" and b["tardia"] and b["ok"] and a["op"] == b["op"] and b["ms"] >= 800


def test_revit_fechado_diz_que_nada_foi_enviado(m):
    m.revit.fecha()
    r = asyncio.run(ex(m, "print('x')"))
    assert "ConnectError" in r and "nada foi enviado" in r


def test_ferramenta_mcp_ponta_a_ponta(m):
    """pelo protocolo MCP, como o Claude chama"""
    from mcp.shared.memory import create_connected_server_and_client_session as liga

    async def f():
        async with liga(m.mcp._mcp_server) as c:
            return await c.call_tool("execute_revit_code", {"code": "print('ola')"})
    assert asyncio.run(f()).content[0].text == "ola"


def test_motivo_mascara_nomes_e_caminhos(m):
    class R:
        def json(self):
            return {"error": "IOError: nao abriu C:\\Clientes\\Fulano\\casa.rvt", "error_type": "IOError"}

    class S:
        def json(self):
            return {"error": "Exception: ambiente 'Sala do Fulano' sem nivel"}
    assert "Fulano" not in m._motivo(R()) + m._motivo(S()) and "IOError" in m._motivo(R())


def test_cancelada_pela_conversa_segura_a_vez_e_entrega_depois(m):
    async def f():
        t = asyncio.create_task(ex(m, "print('cancelada')\n#! dorme 0.8"))
        await asyncio.sleep(0.3)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass
        return await ex(m, "print('b')"), await ex(m, "print('c')")
    b, c = asyncio.run(f())
    assert "NAO ENVIADA" in b and "cancelada" in b
    assert c["output"] == "c"


def test_outro_processo_na_mesma_porta_espera_a_vez(m, tmp_path):
    """o canal.py e outro processo: disputa a mesma trava pelo arquivo fila_revit.py"""
    import subprocess
    raiz = str(Path(__file__).parent.parent)
    p = subprocess.Popen([sys.executable, "-c",
                          "import sys,time;sys.path.insert(0,sys.argv[1]);import fila_revit as f;"
                          "q=f.Fila(sys.argv[2]);q.tenta();q.marca('x1','canal');print('ok',flush=True);time.sleep(1);q.limpa();q.solta()",
                          raiz, str(m.revit.porta)], stdout=subprocess.PIPE)
    p.stdout.readline()
    m.ESPERA_FILA = 0.2
    r = asyncio.run(ex(m, "print('a')"))
    p.wait()
    assert "NAO ENVIADA" in r and "canal" in r and not m.revit.usuario()
