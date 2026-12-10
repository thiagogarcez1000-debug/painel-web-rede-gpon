"""Testes da Sprint 4 (03/12/2026): rota pelo traçado do KMZ (W09), integração com o Painel NOC (CA02/CA08),
segurança da sessão (expiração, bloqueio, CSRF) e diferença entre perfis (anotação). Dados fictícios."""
import json
import sqlite3
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app            # noqa: E402
from app import rede                  # noqa: E402
from app.auth import _erros, criar_usuario   # noqa: E402
import integracao_noc                 # noqa: E402

SENHA = "senha-de-teste-123"
# rede fictícia: OLT em (-16.330,-48.950); cabo para leste até a CTO-A; drop até o ponto
GEO = {"type": "FeatureCollection", "features": [
    {"type": "Feature", "properties": {"nome": "TR-01", "tipo": "TRONCO", "camada": "cabo"},
     "geometry": {"type": "LineString", "coordinates": [[-48.9500, -16.3300], [-48.9450, -16.3300], [-48.9450, -16.3260]]}},
    {"type": "Feature", "properties": {"nome": "CTO-A", "tipo": "CTO", "camada": "caixa"},
     "geometry": {"type": "Point", "coordinates": [-48.9450, -16.3260]}},
    {"type": "Feature", "properties": {"nome": "OLT 09", "tipo": "OLT", "camada": "olt"},
     "geometry": {"type": "Point", "coordinates": [-48.9500, -16.3300]}}]}


def item(ip, status, desde=None, nome="UBS Teste"):
    return {"base": "ONU", "nome": nome, "ip": ip, "status": status, "olt": "OLT 09", "gpon": 3, "cto": "CTO-A",
            "lat": -16.3255, "lon": -48.9448, "desde": desde}


@pytest.fixture()
def app(tmp_path):
    (tmp_path / "rede.geojson").write_text(json.dumps(GEO), encoding="utf-8")
    a = create_app({"BANCO": str(tmp_path / "t.sqlite"), "SECRET_KEY": "teste", "REDE_GEOJSON": str(tmp_path / "rede.geojson")})
    integracao_noc.aplicar(a.config["BANCO"], [item("192.0.2.10", "ONLINE"), item("192.0.2.11", "OFFLINE", time.time() - 600, "SAMU Base")])
    with a.app_context():
        for login, perfil in (("adm", "admin"), ("op", "operador"), ("con", "consulta")):
            criar_usuario(login, login.upper(), perfil, SENHA)
    _erros.clear()
    return a


def entrar(cli, login="op", senha=SENHA):
    return cli.post("/login", data={"login": login, "senha": senha})


def token(cli):
    with cli.session_transaction() as s:
        return s.get("csrf")


# ---- W09: rota pelo traçado
def test_rota_segue_o_cabo_e_e_maior_que_a_linha_reta():
    r = rede.Rede(GEO).rota(-16.3255, -48.9448, "CTO-A")
    assert r["olt"] == "OLT 09" and r["cto"] == "CTO-A"
    assert r["metros"] > r["linha_reta_m"]                      # cabo faz um "L"; linha reta é a diagonal
    assert 900 < r["metros"] < 1100                            # ~535 m + ~443 m + drop ~60 m
    assert [p["k"] for p in r["passos"]][:2] == ["drop", "caixa"]


def test_rota_sem_cto_cadastrada_usa_a_mais_proxima_e_longe_demais_nao_tem_rota():
    rd = rede.Rede(GEO)
    assert rd.rota(-16.3255, -48.9448, "CTO-INEXISTENTE")["cto"] == "CTO-A"
    assert rd.rota(-16.40, -48.80, "") is None


def test_detalhe_mostra_traçado(app):
    cli = app.test_client(); entrar(cli)
    html = cli.get("/ponto/1").get_data(as_text=True)
    assert "Pelo traçado dos cabos" in html and "OLT 09" in html


# ---- CA02 / CA08: integração com o NOC
def test_integracao_grava_status_e_eventos(app):
    banco = app.config["BANCO"]
    _, mud = integracao_noc.aplicar(banco, [item("192.0.2.10", "OFFLINE", time.time() - 120), item("192.0.2.11", "ONLINE")])
    assert mud == 2
    with sqlite3.connect(banco) as c:
        st = dict(c.execute("SELECT ip, status FROM ponto"))
        ev = c.execute("SELECT COUNT(*) FROM evento_status").fetchone()[0]
    assert st == {"192.0.2.10": "OFFLINE", "192.0.2.11": "ONLINE"}
    assert ev == 4                                             # 2 iniciais + 2 mudanças


def test_integracao_repetida_nao_duplica(app):
    banco = app.config["BANCO"]
    integracao_noc.aplicar(banco, [item("192.0.2.10", "ONLINE")])
    _, mud = integracao_noc.aplicar(banco, [item("192.0.2.10", "ONLINE")])
    with sqlite3.connect(banco) as c:
        assert c.execute("SELECT COUNT(*) FROM ponto").fetchone()[0] == 2
    assert mud == 0


def test_dados_sobrevivem_a_reinicio_do_app(app):
    banco = app.config["BANCO"]
    a2 = create_app({"BANCO": banco, "SECRET_KEY": "outra", "REDE_GEOJSON": app.config["REDE_GEOJSON"]})
    cli = a2.test_client(); entrar(cli)
    assert "SAMU Base" in cli.get("/busca?status=OFFLINE").get_data(as_text=True)


# ---- segurança
def test_sessao_expira_por_inatividade(app):
    cli = app.test_client(); entrar(cli)
    with cli.session_transaction() as s:
        s["ult"] = time.time() - 31 * 60
    r = cli.get("/")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_bloqueio_apos_5_senhas_erradas(app):
    cli = app.test_client()
    for _ in range(5):
        assert entrar(cli, senha="errada-123").status_code == 401
    assert entrar(cli).status_code == 429                     # até a senha certa é recusada por 15 min


def test_post_sem_csrf_e_recusado(app):
    cli = app.test_client(); entrar(cli, "adm")
    assert cli.post("/usuarios/novo", data={"login": "x", "nome": "X", "perfil": "consulta", "senha": SENHA}).status_code == 400
    ok = cli.post("/usuarios/novo", data={"login": "x", "nome": "X", "perfil": "consulta", "senha": SENHA, "csrf": token(cli)})
    assert ok.status_code == 302


# ---- perfis
def test_operador_anota_e_consulta_nao(app):
    op = app.test_client(); entrar(op, "op")
    op.get("/ponto/2")
    assert op.post("/ponto/2/anotacao", data={"texto": "equipe a caminho", "csrf": token(op)}).status_code == 302
    con = app.test_client(); entrar(con, "con")
    html = con.get("/ponto/2").get_data(as_text=True)
    assert "equipe a caminho" in html and "somente leitura" in html
    con.get("/ponto/2")
    assert con.post("/ponto/2/anotacao", data={"texto": "x", "csrf": token(con)}).status_code == 403
