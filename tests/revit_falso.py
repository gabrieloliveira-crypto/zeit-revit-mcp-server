# -*- coding: utf-8 -*-
"""Revit de mentira por HTTP, com o MESMO defeito do pyRevit Routes 6.5.3: um pedido e uma
resposta globais. Prova a fila sem abrir o Revit. No codigo enviado, linhas `#! dorme 1.5`,
`#! recusa` (commit desfeito), `#! erro`, `#! grava <arquivo> <texto>` dizem o que ele faz."""
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class RevitFalso:
    def __init__(self):
        self.pedido = self.resposta = None
        self.pronto = self.pendente = False
        self.ocupado = threading.Event()   # caixa de dialogo aberta: a fila nao anda
        self.vivo, self.rodou = True, []
        dono = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _responde(self, status, corpo):
                b = json.dumps(corpo).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(b)))
                    self.end_headers()
                    self.wfile.write(b)
                except OSError:
                    pass

            def do_GET(self):
                if "/status/" in self.path:
                    return self._responde(200, {"status": "active", "health": "healthy"})
                self._pela_api({"rota": self.path})

            def do_POST(self):
                self._pela_api(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

            def _pela_api(self, dados):
                dono.pedido = dados
                dono.resposta, dono.pronto = None, False
                dono.pendente = True
                while dono.pendente and dono.vivo:
                    time.sleep(0.002)
                while not dono.pronto and dono.vivo:
                    time.sleep(0.002)
                self._responde(*(dono.resposta or (500, {"error": "morto"})))

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.http.daemon_threads = True
        self.porta = self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        threading.Thread(target=self._fio_principal, daemon=True).start()

    def _fio_principal(self):
        while self.vivo:
            if self.pendente and not self.ocupado.is_set():
                self.pendente = False
                r = self._executa(self.pedido)
                self.resposta, self.pronto = r, True
            time.sleep(0.002)

    def _executa(self, dados):
        cod = dados.get("code")
        if cod is None:
            self.rodou.append(dados.get("rota") or "rota")
            return 200, {"status": "success", "message": "ok"}
        self.rodou.append(cod)
        for x in re.findall(r"#! dorme ([\d.]+)", cod):
            time.sleep(float(x))
        for arq, txt in re.findall(r"#! grava (\S+) (.+)", cod):
            with open(arq, "w", encoding="utf-8") as f:
                f.write(txt.replace("|", "\n"))
        if "#! recusa" in cod:
            return 500, {"status": "rolled_back", "error": "ROLLBACK: o Revit recusou o commit",
                         "failures": [{"description": "elemento em grupo", "element_ids": [7]}], "code_attempted": cod}
        if "#! erro" in cod:
            return 500, {"status": "error", "error": "AttributeError: Name", "error_type": "AttributeError",
                         "traceback": "x", "code_attempted": cod}
        saida = "\n".join(re.findall(r"^print\('(.*)'\)$", cod, re.M)) or "sem saida"
        return 200, {"status": "success", "output": saida, "code_executed": cod}

    def usuario(self):
        """codigos rodados, sem as sondas da fila"""
        return [c for c in self.rodou if "zeit-sonda" not in c]

    def fecha(self):
        self.vivo = False
        self.http.shutdown()
        self.http.server_close()
