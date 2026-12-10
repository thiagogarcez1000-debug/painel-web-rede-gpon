"""Rota da fibra pelo traçado real da rede (W09 - RF05). Sprint 4, implementado em 02/12/2026.

Lê dados/rede.geojson (cabos, caixas CTO/CEO e OLTs), exportado pelo Painel NOC a partir do KMZ da rede
(integracao_noc.py). Monta um grafo: vértices dos cabos em sequência, pontas de cabos próximas (<= 8 m) ligadas,
caixas ligadas ao cabo mais próximo (<= 25 m) e OLTs ligadas aos cabos num raio de 60 m. A rota vai do ponto até a
CTO cadastrada (ou a CTO mais próxima, até 300 m) e daí, pelo menor caminho, até uma OLT.
Sem o arquivo, o detalhe volta a mostrar a distância em linha reta (Sprint 3)."""
import heapq
import json
import math
from collections import defaultdict
from pathlib import Path

LAT0 = -16.33
CX = 111320 * math.cos(math.radians(LAT0))
CY = 110540
CEL = 30.0


def dist(a, b):
    return math.hypot((a[0] - b[0]) * CY, (a[1] - b[1]) * CX)


class Rede:
    def __init__(self, geo):
        self.nos, self.info, self.adj = [], [], []
        self.grade = defaultdict(list)
        self.cabos, self.caixas, self.olts = [], {}, []
        pontas = []
        for f in geo.get("features", []):
            p, g = f.get("properties", {}), f.get("geometry", {})
            if g.get("type") == "LineString" and len(g.get("coordinates", [])) >= 2:
                ci = len(self.cabos)
                cs = [(c[1], c[0]) for c in g["coordinates"]]
                self.cabos.append({"nome": p.get("nome", ""), "tipo": p.get("tipo", ""), "c": cs})
                ant = None
                for j, c in enumerate(cs):
                    i = self._no(c, ("v", ci))
                    if ant is not None:
                        self._lig(ant, i, dist(self.nos[ant], c), ci)
                    if j in (0, len(cs) - 1):
                        pontas.append(i)
                    ant = i
            elif g.get("type") == "Point":
                c = (g["coordinates"][1], g["coordinates"][0])
                if p.get("camada") == "olt" or p.get("tipo") == "OLT":
                    self.olts.append({"nome": p.get("nome", ""), "c": c})
                else:
                    self.caixas[p.get("nome", "")] = {"nome": p.get("nome", ""), "tipo": p.get("tipo", ""), "c": c}
        for i in pontas:
            for j, d in self._perto(self.nos[i], 8):
                if self.info[j][1] != self.info[i][1]:
                    self._lig(i, j, d, -1)
        self.no_caixa = {}
        for nome, b in self.caixas.items():
            i = self._no(b["c"], ("b", nome))
            self.no_caixa[nome] = i
            for j, d in self._perto(b["c"], 25):
                if self.info[j][0] == "v":
                    self._lig(i, j, d, -2)
        self.no_olt = {}
        for o in self.olts:
            i = self._no(o["c"], ("o", o["nome"]))
            self.no_olt[i] = o["nome"]
            for j, d in self._perto(o["c"], 60):
                if self.info[j][0] == "v":
                    self._lig(i, j, d, -3)

    def _k(self, p):
        return (int(p[0] * CY // CEL), int(p[1] * CX // CEL))

    def _no(self, p, inf):
        i = len(self.nos)
        self.nos.append(p)
        self.info.append(inf)
        self.adj.append([])
        self.grade[self._k(p)].append(i)
        return i

    def _lig(self, a, b, w, c):
        self.adj[a].append((b, w, c))
        self.adj[b].append((a, w, c))

    def _perto(self, p, raio):
        k0, k1 = self._k(p)
        r = int(raio // CEL) + 1
        for a in range(k0 - r, k0 + r + 1):
            for b in range(k1 - r, k1 + r + 1):
                for j in self.grade.get((a, b), ()):
                    d = dist(p, self.nos[j])
                    if d <= raio:
                        yield j, d

    def rota(self, lat, lon, cto=""):
        """{olt, metros, linha_reta_m, cto, passos, coords} ou None se não houver caminho."""
        p = (lat, lon)
        cto = (cto or "").strip()
        if cto in self.no_caixa:
            ini, nome_cto = self.no_caixa[cto], cto
        else:
            cand = sorted(((dist(p, b["c"]), n) for n, b in self.caixas.items() if str(b["tipo"]).upper() == "CTO"))
            if not cand or cand[0][0] > 300:
                return None
            nome_cto = cand[0][1]
            ini = self.no_caixa[nome_cto]
        drop = dist(p, self.nos[ini])
        D, ant, h = {ini: 0.0}, {}, [(0.0, ini)]
        fim = None
        while h:
            d, u = heapq.heappop(h)
            if d > D[u]:
                continue
            if u in self.no_olt:
                fim = u
                break
            for v, w, c in self.adj[u]:
                if d + w < D.get(v, 1e18):
                    D[v], ant[v] = d + w, (u, c)
                    heapq.heappush(h, (d + w, v))
        if fim is None:
            return None
        seq, x = [], fim
        while x != ini:
            seq.append((x, ant[x][1]))
            x = ant[x][0]
        seq.reverse()
        coords = [p, self.nos[ini]]
        passos = [{"k": "drop", "n": "Ponto até a CTO", "m": round(drop)}, {"k": "caixa", "n": nome_cto, "t": "CTO"}]
        atual = None
        for n, c in seq:
            coords.append(self.nos[n])
            if c >= 0:
                if atual is None or atual["ci"] != c:
                    atual = {"k": "cabo", "ci": c, "n": self.cabos[c]["nome"], "t": self.cabos[c]["tipo"], "m": 0.0}
                    passos.append(atual)
                atual["m"] += dist(coords[-2], coords[-1])
            if self.info[n][0] == "b":
                nome = self.info[n][1]
                passos.append({"k": "caixa", "n": nome, "t": self.caixas[nome]["tipo"]})
                atual = None
        for ps in passos:
            ps.pop("ci", None)
            if "m" in ps:
                ps["m"] = round(ps["m"])
        olt = self.no_olt[fim]
        metros = sum(dist(coords[i - 1], coords[i]) for i in range(1, len(coords)))
        return {"olt": olt, "cto": nome_cto, "metros": round(metros), "linha_reta_m": round(dist(p, self.nos[fim])),
                "passos": passos, "coords": [[round(a, 6), round(b, 6)] for a, b in coords]}

    def vizinhanca(self, coords, margem_m=250):
        """Cabos que passam dentro do retângulo da rota (+ margem), para o fundo do mapa."""
        las = [c[0] for c in coords]; los = [c[1] for c in coords]
        dla, dlo = margem_m / CY, margem_m / CX
        a, b, c, d = min(las) - dla, max(las) + dla, min(los) - dlo, max(los) + dlo
        return [cb for cb in self.cabos if any(a <= y <= b and c <= x <= d for y, x in cb["c"])][:400]


_cache = {"mtime": None, "rede": None}


def carregar(caminho):
    """Rede em cache, recarregada quando o arquivo muda. None se o arquivo não existir."""
    arq = Path(caminho)
    if not arq.exists():
        return None
    mt = arq.stat().st_mtime
    if _cache["mtime"] != mt:
        _cache["rede"] = Rede(json.loads(arq.read_text(encoding="utf-8")))
        _cache["mtime"] = mt
    return _cache["rede"]


def svg(rota, cabos, largura=560, altura=340, margem=24):
    """Desenha a rota sobre os cabos vizinhos (sem mapa de fundo: a rede interna não acessa servidores de mapas)."""
    pts = rota["coords"] + [p for cb in cabos for p in cb["c"]]
    las = [p[0] for p in rota["coords"]]; los = [p[1] for p in rota["coords"]]
    la0, la1, lo0, lo1 = min(las), max(las), min(los), max(los)
    pad_la, pad_lo = max((la1 - la0) * 0.15, 0.0008), max((lo1 - lo0) * 0.15, 0.0008)
    la0, la1, lo0, lo1 = la0 - pad_la, la1 + pad_la, lo0 - pad_lo, lo1 + pad_lo
    esc = min((largura - 2 * margem) / ((lo1 - lo0) * CX), (altura - 2 * margem) / ((la1 - la0) * CY))

    def xy(p):
        return (round(margem + (p[1] - lo0) * CX * esc, 1), round(altura - margem - (p[0] - la0) * CY * esc, 1))
    del pts
    fundo = [" ".join("%s,%s" % xy(p) for p in cb["c"]) for cb in cabos]
    linha = " ".join("%s,%s" % xy(p) for p in rota["coords"])
    ini, fim = xy(rota["coords"][0]), xy(rota["coords"][-1])
    cto = xy(rota["coords"][1])
    return {"w": largura, "h": altura, "fundo": fundo, "rota": linha, "ponto": ini, "olt": fim, "cto": cto,
            **_escala(esc)}


def _escala(esc):
    """Barra de escala entre ~40 e ~160 px: 50, 100, 200, 500 m, 1 ou 2 km."""
    for m in (50, 100, 200, 500, 1000, 2000, 5000):
        if m * esc >= 40:
            return {"escala_px": round(m * esc, 1), "escala_txt": f"{m // 1000} km" if m >= 1000 else f"{m} m"}
    return {"escala_px": round(5000 * esc, 1), "escala_txt": "5 km"}
