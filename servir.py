"""Servidor de produção simples para a VM: Flask atrás do servidor WSGI da biblioteca padrão, porta 8780.
Usa waitress se estiver instalado; senão, wsgiref com threads."""
from app import create_app

app = create_app()
try:
    from waitress import serve
    serve(app, host="0.0.0.0", port=8780, threads=8)
except ImportError:
    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

    class Servidor(ThreadingMixIn, WSGIServer):
        daemon_threads = True

    class Quieto(WSGIRequestHandler):
        def log_message(self, *a):
            pass
    make_server("0.0.0.0", 8780, app, server_class=Servidor, handler_class=Quieto).serve_forever()
