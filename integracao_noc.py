"""Integração com o Painel NOC (Sprint 4, 02-03/12/2026) – fonte real de status (CA02) e da rede do KMZ (W09).

Lê, somente leitura, dois endereços que o Painel NOC já publica para o Grafana:
    /pub/status.json   -> pontos monitorados (nome, IP, OLT, PON, CTO, posição) e status da última varredura
    /pub/rede.geojson  -> cabos, caixas e OLTs do KMZ
O token de leitura é lido do config.json do NOC no servidor; não fica no Git nem neste arquivo.

    python integracao_noc.py --uma-vez          # uma sincronização (teste)
    python integracao_noc.py --intervalo 60     # serviço: sincroniza a cada 60 s

Regras: o ponto é identificado pelo IP; mudança de status gera um evento em evento_status (histórico de quedas);
status diferente de ONLINE/OFFLINE vira SEM_TESTE; nada é apagado (ponto que saiu do NOC fica com o último status).
"""
import argparse
import json
import sqlite3
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from app import RAIZ
from app.db import criar_tabelas

TIPO_NOC = {"ONU": "UNIDADE", "CAM": "CAMERA", "WIFI": "WIFI"}
CRITICOS = ("SAMU", "UPA", "HOSPITAL", "CAIS", "POLICLÍNICA", "MATERNIDADE")


def token_do_noc(config_noc):
    return json.loads(Path(config_noc).read_text(encoding="utf-8"))["NOC"]["NOC_TOKEN_PUBLICO"]


def baixar(url_base, caminho, token, timeout=20):
    url = f"{url_base.rstrip('/')}{caminho}?" + urllib.parse.urlencode({"k": token})
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def _status(s):
    return s if s in ("ONLINE", "OFFLINE") else "SEM_TESTE"


def aplicar(banco, itens, agora=None):
    """Grava os itens do NOC no banco do painel. Devolve (pontos, mudancas)."""
    agora = agora or datetime.now().isoformat(timespec="seconds")
    criar_tabelas(banco)
    mud = 0
    with sqlite3.connect(banco) as c:
        for it in itens:
            ip = (it.get("ip") or "").strip()
            if not ip:
                continue
            olt = (it.get("olt") or "").strip() or None
            olt_id = None
            if olt:
                c.execute("INSERT OR IGNORE INTO olt (nome) VALUES (?)", (olt,))
                olt_id = c.execute("SELECT id FROM olt WHERE nome = ?", (olt,)).fetchone()[0]
            st = _status(it.get("status"))
            desde = datetime.fromtimestamp(it["desde"]).isoformat(timespec="seconds") if it.get("desde") else None
            ant = c.execute("SELECT id, status FROM ponto WHERE ip = ?", (ip,)).fetchone()
            nome = (it.get("nome") or ip).strip()
            dados = {"nome": nome, "tipo": TIPO_NOC.get(it.get("base"), "UNIDADE"), "ip": ip, "serial": it.get("serial") or None,
                     "cto": it.get("cto") or None, "porta_gpon": str(it.get("gpon") or "") or None, "olt_id": olt_id,
                     "endereco": it.get("endereco") or None, "lat": it.get("lat"), "lon": it.get("lon"),
                     "critico": int(any(k in nome.upper() for k in CRITICOS)), "status": st}
            if ant is None:
                c.execute("""INSERT INTO ponto (nome, tipo, ip, serial, cto, porta_gpon, olt_id, endereco, lat, lon, critico, status, desde)
                             VALUES (:nome, :tipo, :ip, :serial, :cto, :porta_gpon, :olt_id, :endereco, :lat, :lon, :critico, :status, :desde)""",
                          {**dados, "desde": desde or agora})
                pid = c.execute("SELECT id FROM ponto WHERE ip = ?", (ip,)).fetchone()[0]
                if st != "SEM_TESTE":
                    c.execute("INSERT INTO evento_status (ponto_id, status, quando) VALUES (?, ?, ?)", (pid, st, desde or agora))
                continue
            pid, st_ant = ant
            c.execute("""UPDATE ponto SET nome=:nome, tipo=:tipo, serial=:serial, cto=:cto, porta_gpon=:porta_gpon, olt_id=:olt_id,
                         endereco=:endereco, lat=:lat, lon=:lon, critico=:critico WHERE id=:id""", {**dados, "id": pid})
            if st != st_ant:
                quando = desde if (st == "OFFLINE" and desde) else agora
                c.execute("UPDATE ponto SET status = ?, desde = ? WHERE id = ?", (st, quando, pid))
                if st != "SEM_TESTE":
                    c.execute("INSERT INTO evento_status (ponto_id, status, quando) VALUES (?, ?, ?)", (pid, st, quando))
                mud += 1
    return len(itens), mud


def sincronizar(banco, url, token, rede_destino=None):
    t0 = time.perf_counter()
    dados = json.loads(baixar(url, "/pub/status.json", token))
    n, mud = aplicar(banco, dados.get("itens", []))
    if rede_destino:
        geo = baixar(url, "/pub/rede.geojson", token, 60)
        tmp = Path(rede_destino).with_suffix(".tmp")
        tmp.write_bytes(geo)
        tmp.replace(rede_destino)
    return {"pontos": n, "mudancas": mud, "seg": round(time.perf_counter() - t0, 2),
            "ultima_varredura_noc": dados.get("resumo", {}).get("ultima_varredura", "")}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8770")
    ap.add_argument("--config-noc", default="/opt/painel-noc/config.json")
    ap.add_argument("--banco", default=str(RAIZ / "dados" / "painel.sqlite"))
    ap.add_argument("--rede", default=str(RAIZ / "dados" / "rede.geojson"))
    ap.add_argument("--intervalo", type=int, default=60)
    ap.add_argument("--uma-vez", action="store_true")
    a = ap.parse_args()
    tk = token_do_noc(a.config_noc)
    ciclo = 0
    while True:
        try:
            r = sincronizar(a.banco, a.url, tk, a.rede if ciclo % 60 == 0 else None)   # rede: 1x por hora
            print(datetime.now().strftime("%d/%m %H:%M:%S"), r, flush=True)
        except Exception as e:
            print(datetime.now().strftime("%d/%m %H:%M:%S"), "erro:", e, flush=True)
        if a.uma_vez:
            break
        ciclo += 1
        time.sleep(a.intervalo)
