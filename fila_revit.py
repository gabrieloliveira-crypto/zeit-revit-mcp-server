# -*- coding: utf-8 -*-
"""Fila do Revit: uma chamada por vez em cada porta, entre TODOS os processos (MCP e canal.py).

Por que existe (29/12/2026): o pyRevit Routes 6.5.3 guarda pedido e resposta num espaco unico.
Duas chamadas ao mesmo tempo trocam as respostas, ou a primeira nem roda. O pyRevit 7.1 corrige.

- Trava do sistema operacional por porta: cai sozinha se o processo morrer.
- `porta-N.json` diz o que esta em andamento. Se a trava esta livre e o arquivo ficou, quem
  enviou morreu sem resposta: antes de enviar outra, `sincroniza` manda sondas ate receber
  a resposta da propria sonda.
- `assina` poe um comentario com o numero da operacao no codigo. O Revit devolve o codigo na
  resposta; `resposta_minha` confere o numero.

Arquivo IGUAL em zeit-bim-comum e em revit-mcp-server (um teste compara). Fica na pasta do
usuario e nao em AppData, porque o app do Claude isola AppData dos outros programas.
"""
import json
import os
import re
import time
import uuid

if os.name == "nt":
    import msvcrt
else:
    import fcntl

SONDA = "pass  # zeit-sonda"
_MARCA = re.compile(r"# zeit-op: (\w+)")


def nova_op():
    return uuid.uuid4().hex[:12]


def assina(codigo, op):
    return "%s\n# zeit-op: %s\n" % (codigo, op)


def op_do_codigo(codigo):
    m = _MARCA.findall(codigo or "")
    return m[-1] if m else None


def resposta_minha(corpo, op):
    """True: e desta operacao. False: e de outra. None: a resposta nao traz o codigo."""
    if not isinstance(corpo, dict):
        return None
    cod = corpo.get("code_executed") or corpo.get("code_attempted")
    return None if cod is None else op_do_codigo(cod) == op


class Fila:
    """Vez de UMA chamada numa porta. Criar um objeto por chamada."""

    def __init__(self, porta):
        self.pasta = os.environ.get("ZEIT_FILA_REVIT") or os.path.join(os.path.expanduser("~"), ".zeit-revit-fila")
        os.makedirs(self.pasta, exist_ok=True)
        self._trava = os.path.join(self.pasta, "porta-%s.lock" % porta)
        self._estado = os.path.join(self.pasta, "porta-%s.json" % porta)
        self._f = None

    def tenta(self):
        """Pega a vez sem esperar. True se conseguiu."""
        f = open(self._trava, "a+b")
        try:
            f.seek(0)
            if os.name == "nt":
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self._f = f
        return True

    def espera(self, segundos, passo=0.1):
        fim = time.monotonic() + segundos
        while not self.tenta():
            if time.monotonic() >= fim:
                return False
            time.sleep(passo)
        return True

    def solta(self):
        """Devolve a vez. O estado so sai com `limpa`: sem resposta, fica para o proximo ver."""
        if self._f:
            self._f.close()
            self._f = None

    def _tenta_arquivo(self, acao):
        for i in range(20):                     # no Windows, quem le segura o arquivo por um instante
            try:
                return acao()
            except FileNotFoundError:
                return None
            except PermissionError:
                time.sleep(0.02)
        return acao()

    def marca(self, op, descricao):
        t = self._estado + "." + op
        with open(t, "w", encoding="utf-8") as f:
            json.dump({"op": op, "descricao": (descricao or "")[:80], "inicio": time.time(), "pid": os.getpid()}, f)
        self._tenta_arquivo(lambda: os.replace(t, self._estado))

    def limpa(self):
        self._tenta_arquivo(lambda: os.remove(self._estado))

    def em_andamento(self):
        def le():
            with open(self._estado, encoding="utf-8") as f:
                return json.load(f)
        try:
            return self._tenta_arquivo(le)
        except (OSError, ValueError):
            return None

    def quem(self):
        """texto curto do que ocupa a porta"""
        e = self.em_andamento()
        if not e:
            return "outra chamada"
        return "'%s' (operacao %s, ha %.0f s)" % (e.get("descricao") or "sem descricao", e.get("op"),
                                                  max(0, time.time() - e.get("inicio", time.time())))


def passos_sonda(pausa=1.5, maximo=6):
    """Gerador da sincronizacao, comum ao canal (sincrono) e ao MCP (assincrono).
    Entrega (codigo, op, pausa antes de enviar) e recebe o corpo da resposta por send();
    retorna True quando a sonda recebe a propria resposta."""
    sem_codigo = 0
    for i in range(maximo):
        op = nova_op()
        corpo = yield assina(SONDA, op), op, (pausa if i else 0)
        minha = resposta_minha(corpo, op)
        if minha:
            return True
        # sem documento aberto o Revit nao devolve o codigo: duas seguidas bastam
        sem_codigo = sem_codigo + 1 if minha is None else 0
        if sem_codigo >= 2:
            return True
    return False
