"""Login e perfis (card W04 - RF01, CA01). Senhas guardadas só como hash (PBKDF2 do Werkzeug).
Sprint 4 (02/12/2026): sessão expira por inatividade e por duração máxima, bloqueio após 5 senhas erradas
em 15 min e token CSRF em todos os formulários POST."""
import functools
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import conectar

bp = Blueprint("auth", __name__)
PERFIS = ("admin", "operador", "consulta")
MAX_ERROS, JANELA_SEG = 5, 15 * 60
_erros = defaultdict(deque)                # login -> horários das últimas senhas erradas (memória do processo)


def bloqueado(login):
    agora = time.time()
    q = _erros[login]
    while q and agora - q[0] > JANELA_SEG:
        q.popleft()
    return len(q) >= MAX_ERROS


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


@bp.app_context_processor
def _injeta_csrf():
    return {"csrf_token": csrf_token}


@bp.before_app_request
def verificar_csrf():
    if request.method == "POST" and request.endpoint != "auth.login" and current_app.config.get("CSRF", True):
        enviado = request.form.get("csrf") or request.headers.get("X-CSRF-Token", "")
        if not enviado or not secrets.compare_digest(enviado, session.get("csrf", "")):
            abort(400)


def criar_usuario(login, nome, perfil, senha):
    if perfil not in PERFIS:
        raise ValueError("perfil inválido")
    if len(senha) < 8:
        raise ValueError("a senha precisa ter pelo menos 8 caracteres")
    db = conectar()
    db.execute("INSERT INTO usuario (login, nome, perfil, senha_hash) VALUES (?, ?, ?, ?)",
               (login.strip().lower(), nome.strip(), perfil, generate_password_hash(senha)))
    db.commit()


def registrar(acao, detalhe="", ponto_id=None):
    db = conectar()
    db.execute("INSERT INTO log_acao (usuario_id, ponto_id, acao, detalhe, quando) VALUES (?, ?, ?, ?, ?)",
               (g.usuario["id"] if g.get("usuario") else None, ponto_id, acao, detalhe,
                datetime.now().isoformat(timespec="seconds")))
    db.commit()


@bp.before_app_request
def carregar_usuario():
    uid = session.get("uid")
    g.usuario = None
    if uid:
        agora = time.time()
        cfg = current_app.config
        if agora - session.get("ult", 0) > cfg["SESSAO_INATIVA_MIN"] * 60 or agora - session.get("ini", 0) > cfg["SESSAO_MAX_HORAS"] * 3600:
            session.clear()
            g.sessao_expirada = True
            return
        session["ult"] = agora
        g.usuario = conectar().execute("SELECT id, login, nome, perfil FROM usuario WHERE id = ? AND ativo = 1",
                                       (uid,)).fetchone()


def login_obrigatorio(*perfis):
    """@login_obrigatorio() exige qualquer usuário; @login_obrigatorio('admin') exige o perfil."""
    def deco(view):
        @functools.wraps(view)
        def envolta(*a, **k):
            if g.usuario is None:
                if request.path.startswith("/api/"):
                    return {"erro": "login"}, 401
                if g.get("sessao_expirada"):
                    flash("Sua sessão expirou por inatividade. Entre novamente.")
                return redirect(url_for("auth.login", proximo=request.path))
            if perfis and g.usuario["perfil"] not in perfis:
                abort(403)
            return view(*a, **k)
        return envolta
    return deco


@bp.route("/login", methods=["GET", "POST"])
def login():
    erro = None
    if request.method == "POST":
        login_inf = request.form.get("login", "").strip().lower()
        if bloqueado(login_inf):
            registrar("login_bloqueado", login_inf)
            return render_template("login.html", erro="Muitas tentativas. Aguarde 15 minutos."), 429
        usuario = conectar().execute("SELECT * FROM usuario WHERE login = ? AND ativo = 1", (login_inf,)).fetchone()
        if usuario and check_password_hash(usuario["senha_hash"], request.form.get("senha", "")):
            _erros.pop(login_inf, None)
            session.clear()
            session.permanent = False
            session["uid"] = usuario["id"]
            session["ini"] = session["ult"] = time.time()
            session["csrf"] = secrets.token_urlsafe(24)
            g.usuario = usuario
            registrar("login")
            destino = request.args.get("proximo", "")
            return redirect(destino if destino.startswith("/") and not destino.startswith("//") else url_for("painel.inicio"))
        _erros[login_inf].append(time.time())
        registrar("login_falhou", login_inf)
        time.sleep(0.5)                       # atrasa tentativas seguidas
        erro = "Usuário ou senha incorretos."
    return render_template("login.html", erro=erro), (401 if erro else 200)


@bp.route("/sair")
def sair():
    session.clear()
    flash("Você saiu do painel.")
    return redirect(url_for("auth.login"))
