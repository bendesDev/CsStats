"""Cálculo das estatísticas a partir do banco. Tudo derivado na leitura.

summary(conn, f)            -> painel geral
player_detail(conn, pid, f) -> página do jogador
meta(conn)                  -> dias, mapas e jogadores disponíveis p/ filtros
"""
from collections import Counter, defaultdict, namedtuple
from datetime import datetime, timedelta
from itertools import combinations

Filters = namedtuple("Filters", "period map bots")

TRADE_WINDOW = 5      # segundos para a vingança contar como troca
MIN_ROUNDS = 10       # amostra mínima para entrar em rankings/médias
MIN_ROUNDS_INSIGHT = 20

# preços do CS:S (aprox.) para a análise de economia
PRICES = {
    "glock": 400, "usp": 500, "p228": 600, "deagle": 650, "elite": 800, "fiveseven": 750,
    "m3": 1700, "xm1014": 3000, "mac10": 1400, "tmp": 1250, "mp5navy": 1500, "ump45": 1700,
    "p90": 2350, "galil": 2000, "famas": 2250, "ak47": 2500, "m4a1": 3100, "sg552": 3500,
    "aug": 3500, "scout": 2750, "awp": 4750, "g3sg1": 5000, "sg550": 4200, "m249": 5750,
    "vest": 650, "vesthelm": 1000, "flashbang": 200, "hegrenade": 300, "smokegrenade": 300,
    "defuser": 200, "nvgs": 1250, "primammo": 60, "secammo": 50,
}
SNIPERS = {"awp", "scout", "g3sg1", "sg550"}
# gasto médio por jogador na rodada (o log só mostra compras; arma guardada não conta)
ECO_MAX, FORCE_MAX = 1000, 2500
ECO_LABEL = {"pistola": "Pistola", "eco": "Eco", "forcado": "Forçado", "completo": "Completo"}


# --------------------------------------------------------------------------
# Filtros
# --------------------------------------------------------------------------
def period_range(period):
    now = datetime.now()
    today = datetime(now.year, now.month, now.day)
    if period == "today":
        return today.timestamp(), None
    if period in ("7d", "30d", "90d"):
        return (today - timedelta(days=int(period[:-1]) - 1)).timestamp(), None
    try:
        d = datetime.strptime(period, "%Y-%m-%d")
        return d.timestamp(), (d + timedelta(days=1)).timestamp()
    except (ValueError, TypeError):
        return None, None


def round_filter(f):
    lo, hi = period_range(f.period)
    cond, args = ["1=1"], []
    if lo is not None:
        cond.append("r.started_at >= ?")
        args.append(lo)
    if hi is not None:
        cond.append("r.started_at < ?")
        args.append(hi)
    if f.map:
        cond.append("m.map = ?")
        args.append(f.map)
    sub = ("SELECT r.id FROM rounds r JOIN matches m ON m.id = r.match_id WHERE "
           + " AND ".join(cond))
    return sub, args


def day_of(ts):
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


# --------------------------------------------------------------------------
# Carga e agregação
# --------------------------------------------------------------------------
def C():
    return defaultdict(float)


class Data:
    def __init__(self, conn, f):
        self.f = f
        sub, args = round_filter(f)
        q = lambda sql: conn.execute(sql.replace("{SUB}", sub), args).fetchall()
        self.players = {r["id"]: {"name": r["name"], "bot": bool(r["is_bot"])}
                        for r in conn.execute("SELECT id, name, is_bot FROM players")}
        self.rounds = q("SELECT r.id, r.match_id, r.num, r.started_at, r.ended_at, r.winner, r.reason, m.map "
                        "FROM rounds r JOIN matches m ON m.id = r.match_id WHERE r.id IN ({SUB}) "
                        "ORDER BY r.started_at, r.id")
        self.matches = {r["id"]: dict(r) for r in q(
            "SELECT * FROM matches WHERE id IN (SELECT match_id FROM rounds WHERE id IN ({SUB}))")}
        self.rp = defaultdict(dict)
        for r in q("SELECT round_id, player_id, team FROM round_players WHERE round_id IN ({SUB})"):
            self.rp[r["round_id"]][r["player_id"]] = r["team"]
        self.kills = defaultdict(list)
        for r in q("SELECT * FROM kills WHERE round_id IN ({SUB}) ORDER BY ts, id"):
            self.kills[r["round_id"]].append(r)
        self.damage = defaultdict(list)
        for r in q("SELECT attacker, victim, attacker_team, victim_team, weapon, dmg, round_id "
                   "FROM damage WHERE round_id IN ({SUB})"):
            self.damage[r["round_id"]].append(r)
        self.bomb = defaultdict(list)
        for r in q("SELECT round_id, player, event FROM bomb WHERE round_id IN ({SUB})"):
            self.bomb[r["round_id"]].append(r)
        self.buys = defaultdict(list)
        for r in q("SELECT round_id, player, team, item FROM purchases WHERE round_id IN ({SUB})"):
            self.buys[r["round_id"]].append(r)
        self.mvps = defaultdict(list)
        for r in q("SELECT round_id, player FROM mvps WHERE round_id IN ({SUB})"):
            self.mvps[r["round_id"]].append(r["player"])

        self.flags = {
            "damage": any(self.damage.values()),
            "headshot": any(k["headshot"] for ks in self.kills.values() for k in ks),
            "buys": any(self.buys.values()),
            "mvp": any(self.mvps.values()),
        }
        self._aggregate()

    def human(self, pid):
        p = self.players.get(pid)
        return p is not None and (self.f.bots or not p["bot"])

    def name(self, pid):
        p = self.players.get(pid)
        return p["name"] if p else (pid or "?")

    def _aggregate(self):
        P = defaultdict(C)                    # por jogador
        PW = defaultdict(C)                   # (jogador, arma)
        PM = defaultdict(C)                   # (jogador, mapa)
        PD = defaultdict(C)                   # (jogador, dia)
        PS = defaultdict(C)                   # (jogador, lado)
        H2H = Counter()                       # (matador, vítima)
        DUO = defaultdict(C)                  # (a, b) mesmo time
        W = defaultdict(C)                    # arma
        M = defaultdict(C)                    # mapa
        D = defaultdict(C)                    # dia (grupo)
        ECO = defaultdict(C)                  # categoria de compra
        ECOVS = defaultdict(C)                # (cat, cat adversário)
        ITEMS = defaultdict(Counter)          # jogador -> itens comprados
        PMATCH = defaultdict(set)
        SIDE = defaultdict(C)

        for r in self.rounds:
            rid, winner, mp = r["id"], r["winner"], r["map"]
            day = day_of(r["started_at"])
            parts = dict(self.rp.get(rid, {}))
            kills = self.kills.get(rid, [])
            for k in kills:
                if k["killer"] and k["killer_team"] in ("CT", "T"):
                    parts.setdefault(k["killer"], k["killer_team"])
                if k["victim_team"] in ("CT", "T"):
                    parts.setdefault(k["victim"], k["victim_team"])

            M[mp]["rounds"] += 1
            D[day]["rounds"] += 1
            if winner:
                M[mp]["win_" + winner] += 1
                SIDE[winner]["wins"] += 1
            SIDE["all"]["rounds"] += 1

            for pid, team in parts.items():
                P[pid]["rounds"] += 1
                P[pid]["rounds_" + team] += 1
                PS[(pid, team)]["rounds"] += 1
                PM[(pid, mp)]["rounds"] += 1
                PD[(pid, day)]["rounds"] += 1
                PMATCH[pid].add(r["match_id"])
                if winner == team:
                    P[pid]["wins"] += 1
                    PS[(pid, team)]["wins"] += 1
                    PM[(pid, mp)]["wins"] += 1

            # --- kills ---
            dead, per_round = set(), Counter()
            enemy = []
            for k in kills:
                v, a = k["victim"], k["killer"]
                dead.add(v)
                P[v]["deaths"] += 1
                vt = parts.get(v)
                if vt:
                    PS[(v, vt)]["deaths"] += 1
                PM[(v, mp)]["deaths"] += 1
                PD[(v, day)]["deaths"] += 1
                D[day]["deaths"] += 1
                if not a or a == v:
                    P[v]["suicides"] += 1
                    continue
                if k["killer_team"] == k["victim_team"]:
                    P[a]["teamkills"] += 1
                    continue
                enemy.append(k)
                wpn = k["weapon"] or "?"
                hs = k["headshot"]
                P[a]["kills"] += 1
                P[a]["hs"] += hs
                PS[(a, k["killer_team"])]["kills"] += 1
                PM[(a, mp)]["kills"] += 1
                PD[(a, day)]["kills"] += 1
                D[day]["kills"] += 1
                PW[(a, wpn)]["kills"] += 1
                PW[(a, wpn)]["hs"] += hs
                W[wpn]["kills"] += 1
                W[wpn]["hs"] += hs
                M[mp]["kills"] += 1
                M[mp]["hs"] += hs
                H2H[(a, v)] += 1
                per_round[a] += 1
                if wpn in SNIPERS:
                    P[a]["sniper"] += 1
                if wpn == "knife":
                    P[a]["knife"] += 1
                if wpn == "hegrenade":
                    P[a]["grenade"] += 1

            if enemy:
                first = enemy[0]
                P[first["killer"]]["op_win"] += 1
                P[first["victim"]]["op_loss"] += 1
                if winner:
                    M[mp]["op_rounds"] += 1
                    M[mp]["op_conv"] += first["killer_team"] == winner
                    P[first["killer"]]["op_conv"] += first["killer_team"] == winner

            # --- trocas: matar quem matou um companheiro em até 5 s ---
            for i, k in enumerate(enemy):
                for j in enemy[i + 1:]:
                    if j["ts"] - k["ts"] > TRADE_WINDOW:
                        break
                    if j["victim"] == k["killer"] and j["killer_team"] == k["victim_team"]:
                        P[j["killer"]]["trade_k"] += 1
                        P[k["victim"]]["traded_d"] += 1
                        break

            for pid, n in per_round.items():
                P[pid][f"k{min(n, 5)}"] += 1

            for pid in parts:
                if pid not in dead:
                    P[pid]["surv"] += 1

            # --- clutch: último vivo contra 1+ ---
            alive = {"CT": {p for p, t in parts.items() if t == "CT"},
                     "T": {p for p, t in parts.items() if t == "T"}}
            start = {t: len(s) for t, s in alive.items()}
            clutch = {}
            for k in kills:
                for s in alive.values():
                    s.discard(k["victim"])
                for team, opp in (("CT", "T"), ("T", "CT")):
                    if team in clutch or start[team] < 2:
                        continue
                    if len(alive[team]) == 1 and alive[opp]:
                        clutch[team] = (next(iter(alive[team])), len(alive[opp]))
            for team, (pid, vs) in clutch.items():
                P[pid]["clutch_att"] += 1
                P[pid][f"clutch_1v{vs}_att"] += 1
                if winner == team:
                    P[pid]["clutch_won"] += 1
                    P[pid][f"clutch_1v{vs}_won"] += 1

            # --- dano (só em inimigos) ---
            for d in self.damage.get(rid, []):
                if d["attacker"] == d["victim"] or d["attacker_team"] == d["victim_team"]:
                    continue
                P[d["attacker"]]["dmg"] += d["dmg"]
                PW[(d["attacker"], d["weapon"] or "?")]["dmg"] += d["dmg"]
                PM[(d["attacker"], mp)]["dmg"] += d["dmg"]
                at = parts.get(d["attacker"])
                if at:
                    PS[(d["attacker"], at)]["dmg"] += d["dmg"]

            for b in self.bomb.get(rid, []):
                if b["event"] == "Planted_The_Bomb":
                    P[b["player"]]["plants"] += 1
                    M[mp]["plants"] += 1
                elif b["event"] == "Defused_The_Bomb":
                    P[b["player"]]["defuses"] += 1
                    M[mp]["defuses"] += 1
            for pid in self.mvps.get(rid, []):
                P[pid]["mvp"] += 1

            # --- compras e economia ---
            buys = self.buys.get(rid, [])
            if buys:
                spend = Counter()
                for b in buys:
                    price = PRICES.get(b["item"], 0)
                    spend[b["player"]] += price
                    ITEMS[b["player"]][b["item"]] += 1
                for pid in parts:
                    P[pid]["spend"] += spend.get(pid, 0)
                    P[pid]["spend_rounds"] += 1
                cat = {}
                for team in ("CT", "T"):
                    members = [p for p, t in parts.items() if t == team]
                    if not members:
                        continue
                    avg = sum(spend.get(p, 0) for p in members) / len(members)
                    cat[team] = ("pistola" if r["num"] == 1 else
                                 "eco" if avg < ECO_MAX else "forcado" if avg < FORCE_MAX else "completo")
                for team, c in cat.items():
                    ECO[c]["rounds"] += 1
                    ECO[c]["wins"] += winner == team
                    opp = "T" if team == "CT" else "CT"
                    if opp in cat:
                        ECOVS[(c, cat[opp])]["rounds"] += 1
                        ECOVS[(c, cat[opp])]["wins"] += winner == team
                    for p, t in parts.items():
                        if t == team:
                            P[p]["eco_" + c] += 1
                            P[p]["eco_" + c + "_w"] += winner == team

            # --- duplas ---
            for team in ("CT", "T"):
                members = sorted(p for p, t in parts.items() if t == team)
                for a, b in combinations(members, 2):
                    DUO[(a, b)]["rounds"] += 1
                    DUO[(a, b)]["wins"] += winner == team
                    DUO[(a, b)]["kills"] += per_round.get(a, 0) + per_round.get(b, 0)

        self.P, self.PW, self.PM, self.PD, self.PS = P, PW, PM, PD, PS
        self.H2H, self.DUO, self.W, self.M, self.D = H2H, DUO, W, M, D
        self.ECO, self.ECOVS, self.ITEMS, self.PMATCH, self.SIDE = ECO, ECOVS, ITEMS, PMATCH, SIDE


# --------------------------------------------------------------------------
# Métricas derivadas
# --------------------------------------------------------------------------
def div(a, b):
    return a / b if b else None


def rating(p):
    """Nota no estilo HLTV 1.0: kills, sobrevivência e rodadas com multi-kill."""
    n = p["rounds"]
    if not n:
        return None
    kill_r = p["kills"] / n / 0.679
    surv_r = (n - p["deaths"]) / n / 0.317
    mk = (p["k1"] + 4 * p["k2"] + 9 * p["k3"] + 16 * p["k4"] + 25 * p["k5"]) / n / 1.277
    return (kill_r + 0.7 * surv_r + mk) / 2.7


def derive(p, flags):
    n = p["rounds"]
    return {
        "rounds": int(n),
        "kills": int(p["kills"]), "deaths": int(p["deaths"]),
        "kd": div(p["kills"], p["deaths"]) if p["deaths"] else (p["kills"] or None),
        "diff": int(p["kills"] - p["deaths"]),
        "kpr": div(p["kills"], n),
        "adr": div(p["dmg"], n) if flags["damage"] else None,
        "hs": div(p["hs"], p["kills"]) if flags["headshot"] else None,
        "hs_kills": int(p["hs"]),
        "surv": div(p["surv"], n),
        "win": div(p["wins"], n),
        "rating": rating(p),
        "op_win": int(p["op_win"]), "op_loss": int(p["op_loss"]),
        "op_pct": div(p["op_win"], p["op_win"] + p["op_loss"]),
        "op_conv": div(p["op_conv"], p["op_win"]),
        "trade_k": int(p["trade_k"]), "traded_d": int(p["traded_d"]),
        "trade_pr": div(p["trade_k"], n),
        "k2": int(p["k2"]), "k3": int(p["k3"]), "k4": int(p["k4"]), "k5": int(p["k5"]),
        "multi": int(p["k3"] + p["k4"] + p["k5"]),
        "clutch_att": int(p["clutch_att"]), "clutch_won": int(p["clutch_won"]),
        "clutch_pct": div(p["clutch_won"], p["clutch_att"]),
        "mvp": int(p["mvp"]) if flags["mvp"] else None,
        "plants": int(p["plants"]), "defuses": int(p["defuses"]),
        "teamkills": int(p["teamkills"]), "suicides": int(p["suicides"]),
        "sniper": int(p["sniper"]), "knife": int(p["knife"]), "grenade": int(p["grenade"]),
        "spend_avg": div(p["spend"], p["spend_rounds"]) if flags["buys"] else None,
    }


def players_table(d):
    out = []
    for pid, p in d.P.items():
        if not d.human(pid) or not p["rounds"]:
            continue
        row = derive(p, d.flags)
        row.update(id=pid, name=d.name(pid), bot=d.players.get(pid, {}).get("bot", False),
                   matches=len(d.PMATCH[pid]))
        for side in ("CT", "T"):
            s = d.PS.get((pid, side))
            row["win_" + side.lower()] = div(s["wins"], s["rounds"]) if s else None
        out.append(row)
    out.sort(key=lambda r: (r["rounds"] >= MIN_ROUNDS, r["rating"] or 0), reverse=True)
    return out


METRICS = [
    # chave, rótulo, formato, amostra mínima (função)
    ("rating", "Nota", "num2", None),
    ("kd", "K/D", "num2", None),
    ("adr", "Dano por rodada (ADR)", "num1", None),
    ("hs", "Headshots", "pct", lambda r: r["kills"] >= 20),
    ("surv", "Sobrevivência", "pct", None),
    ("kpr", "Kills por rodada", "num2", None),
    ("op_pct", "Duelos de abertura vencidos", "pct", lambda r: r["op_win"] + r["op_loss"] >= 8),
    ("trade_pr", "Trocas por rodada", "num2", None),
    ("clutch_pct", "Clutches vencidos", "pct", lambda r: r["clutch_att"] >= 5),
    ("win", "Rodadas vencidas", "pct", None),
]


def group_avgs(rows):
    elig = [r for r in rows if r["rounds"] >= MIN_ROUNDS]
    out = {}
    for key, _, _, ok in METRICS + [("multi_pr", "", "", None), ("spend_avg", "", "", None)]:
        vals = [r[key] for r in elig if r.get(key) is not None and (ok is None or ok(r))]
        out[key] = sum(vals) / len(vals) if vals else None
    return out


def awards(rows, d):
    elig = [r for r in rows if r["rounds"] >= max(MIN_ROUNDS, 0.25 * max((r["rounds"] for r in rows), default=0))]
    out = []

    def best(title, icon, key, fmt, desc, cond=lambda r: True, low=False, min_val=None):
        cands = [r for r in elig if r.get(key) is not None and cond(r)]
        if not cands:
            return
        w = (min if low else max)(cands, key=lambda r: r[key])
        if min_val is not None and w[key] < min_val:
            return
        out.append({"title": title, "icon": icon, "id": w["id"], "name": w["name"],
                    "value": w[key], "fmt": fmt, "desc": desc})

    best("Melhor nota", "star", "rating", "num2", "Nota geral no estilo HLTV 1.0")
    best("Matador", "skull", "kills", "int", "Mais kills no período")
    best("Cabeça de ouro", "target", "hs", "pct", "Maior % de headshot (mín. 20 kills)",
         cond=lambda r: r["kills"] >= 20)
    best("Abre-alas", "bolt", "op_win", "int", "Mais kills de abertura de rodada", min_val=1)
    best("Vingador", "swap", "trade_k", "int", "Mais trocas: vingou um companheiro em até 5 s", min_val=1)
    best("Sangue frio", "ice", "clutch_won", "int", "Mais clutches vencidos (último vivo)", min_val=1)
    best("Sobrevivente", "shield", "surv", "pct", "Termina vivo mais rodadas")
    best("Olho de águia", "scope", "sniper", "int", "Mais kills com AWP, Scout e autos", min_val=1)
    best("Açougueiro", "knife", "knife", "int", "Mais kills de faca", min_val=1)
    best("Granadeiro", "bomb", "grenade", "int", "Mais kills de HE", min_val=1)
    best("Rei do ace", "crown", "k5", "int", "Mais rodadas matando o time inteiro", min_val=1)
    best("Bombardeiro", "c4", "plants", "int", "Mais bombas plantadas", min_val=1)
    best("Desarmador", "wire", "defuses", "int", "Mais bombas desarmadas", min_val=1)
    if d.flags["mvp"]:
        best("MVP", "medal", "mvp", "int", "Mais vezes MVP da rodada", min_val=1)
    if d.flags["damage"]:
        best("Trator", "fire", "adr", "num1", "Maior dano médio por rodada")
    best("Ímã de bala", "magnet", "deaths", "int", "Mais mortes (alguém tem que ser)")
    best("Fogo amigo", "oops", "teamkills", "int", "Mais companheiros abatidos", min_val=1)
    return out


def side_summary(d):
    n = d.SIDE["all"]["rounds"]
    return {"rounds": int(n), "ct": div(d.SIDE["CT"]["wins"], n), "t": div(d.SIDE["T"]["wins"], n)}


def eco_summary(d):
    order = ["pistola", "eco", "forcado", "completo"]
    cats = [{"cat": c, "label": ECO_LABEL[c], "rounds": int(d.ECO[c]["rounds"]),
             "win": div(d.ECO[c]["wins"], d.ECO[c]["rounds"])} for c in order if d.ECO[c]["rounds"]]
    vs = [{"us": a, "them": b, "us_label": ECO_LABEL[a], "them_label": ECO_LABEL[b],
           "rounds": int(v["rounds"]), "win": div(v["wins"], v["rounds"])}
          for (a, b), v in d.ECOVS.items() if a != b and v["rounds"]]
    vs.sort(key=lambda x: (order.index(x["us"]), order.index(x["them"])))
    upsets = sum(v["wins"] for (a, b), v in d.ECOVS.items()
                 if order.index(a) < order.index(b) and a != "pistola")
    return {"cats": cats, "vs": vs, "upsets": int(upsets)}


def matches_list(d, limit=30):
    by = defaultdict(lambda: Counter())
    for r in d.rounds:
        for k in d.kills.get(r["id"], []):
            if k["killer"] and k["killer"] != k["victim"] and k["killer_team"] != k["victim_team"]:
                by[r["match_id"]][k["killer"]] += 1
    out = []
    for mid, m in sorted(d.matches.items(), key=lambda kv: -(kv[1]["started_at"] or 0))[:limit]:
        top = [(pid, n) for pid, n in by[mid].most_common() if d.human(pid)][:1]
        out.append({"id": mid, "map": m["map"], "started_at": m["started_at"], "ended_at": m["ended_at"],
                    "ct": m["score_ct"], "t": m["score_t"],
                    "top": {"id": top[0][0], "name": d.name(top[0][0]), "kills": top[0][1]} if top else None})
    return out


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------
def meta(conn):
    days = [r[0] for r in conn.execute(
        "SELECT DISTINCT date(started_at, 'unixepoch', 'localtime') FROM rounds ORDER BY 1 DESC")]
    maps = [r[0] for r in conn.execute(
        "SELECT m.map FROM matches m JOIN rounds r ON r.match_id = m.id GROUP BY m.map ORDER BY COUNT(*) DESC")]
    players = [{"id": r["id"], "name": r["name"], "bot": bool(r["is_bot"])} for r in conn.execute(
        "SELECT p.id, p.name, p.is_bot FROM players p WHERE EXISTS "
        "(SELECT 1 FROM round_players rp WHERE rp.player_id = p.id) ORDER BY lower(p.name)")]
    tot = conn.execute("SELECT (SELECT COUNT(*) FROM matches), (SELECT COUNT(*) FROM rounds), "
                       "(SELECT COUNT(*) FROM kills)").fetchone()
    return {"days": days, "maps": maps, "players": players,
            "totals": {"matches": tot[0], "rounds": tot[1], "kills": tot[2]}}


def summary(conn, f):
    d = Data(conn, f)
    rows = players_table(d)
    for r in rows:
        r["multi_pr"] = div(r["multi"], r["rounds"])
    humans = {r["id"] for r in rows}
    names = {r["id"]: r["name"] for r in rows}

    h2h = [{"a": a, "b": b, "n": n} for (a, b), n in d.H2H.items() if a in humans and b in humans]
    duos = []
    for (a, b), v in d.DUO.items():
        if a in humans and b in humans and v["rounds"] >= 5:
            duos.append({"a": a, "b": b, "a_name": names[a], "b_name": names[b], "rounds": int(v["rounds"]),
                         "win": div(v["wins"], v["rounds"]), "kpr": div(v["kills"], v["rounds"])})
    duos.sort(key=lambda x: (x["rounds"] >= 15, x["win"] or 0), reverse=True)

    # rivalidades: pares com mais kills somadas
    rivals = []
    seen = set()
    for (a, b), n in d.H2H.items():
        if (b, a) in seen or a not in humans or b not in humans:
            continue
        seen.add((a, b))
        m = d.H2H.get((b, a), 0)
        rivals.append({"a": a, "b": b, "a_name": names[a], "b_name": names[b], "ab": n, "ba": m})
    rivals.sort(key=lambda x: -(x["ab"] + x["ba"]))

    weapons = []
    tot_k = sum(w["kills"] for w in d.W.values()) or 1
    for wpn, w in d.W.items():
        users = sorted(((pid, v["kills"]) for (pid, ww), v in d.PW.items() if ww == wpn and pid in humans),
                       key=lambda x: -x[1])
        weapons.append({"weapon": wpn, "kills": int(w["kills"]), "share": w["kills"] / tot_k,
                        "hs": div(w["hs"], w["kills"]) if d.flags["headshot"] else None,
                        "top": [{"id": p, "name": names[p], "kills": int(k)} for p, k in users[:3]]})
    weapons.sort(key=lambda x: -x["kills"])

    maps = []
    for mp, m in d.M.items():
        best = None
        for (pid, mm), v in d.PM.items():
            if mm == mp and pid in humans and v["rounds"] >= 10:
                r = div(v["kills"], v["deaths"] or 1)
                if best is None or r > best[1]:
                    best = (pid, r)
        maps.append({"map": mp, "rounds": int(m["rounds"]),
                     "ct": div(m["win_CT"], m["rounds"]), "t": div(m["win_T"], m["rounds"]),
                     "kills": int(m["kills"]), "hs": div(m["hs"], m["kills"]) if d.flags["headshot"] else None,
                     "plants": int(m["plants"]), "defuses": int(m["defuses"]),
                     "op_conv": div(m["op_conv"], m["op_rounds"]),
                     "matches": sum(1 for x in d.matches.values() if x["map"] == mp),
                     "best": {"id": best[0], "name": names[best[0]], "kd": best[1]} if best else None})
    maps.sort(key=lambda x: -x["rounds"])

    days = [{"day": day, "rounds": int(v["rounds"]), "kills": int(v["kills"])}
            for day, v in sorted(d.D.items())]

    tot_kills = sum(r["kills"] for r in rows)
    tot_hs = sum(r["hs_kills"] for r in rows)
    return {
        "filters": f._asdict(), "flags": d.flags,
        "totals": {"matches": len(d.matches), "rounds": len(d.rounds), "kills": int(sum(w["kills"] for w in d.W.values())),
                   "players": len(rows), "days": len(d.D),
                   "hs": div(tot_hs, tot_kills) if d.flags["headshot"] else None,
                   "aces": sum(r["k5"] for r in rows),
                   "clutches": sum(r["clutch_won"] for r in rows)},
        "min_rounds": MIN_ROUNDS,
        "players": rows, "avg": group_avgs(rows), "awards": awards(rows, d),
        "h2h": h2h, "duos": duos[:40], "rivals": rivals[:12],
        "weapons": weapons, "maps": maps, "days": days,
        "sides": side_summary(d), "eco": eco_summary(d),
        "matches": matches_list(d),
    }


def fmt(v, kind):
    if v is None:
        return "—"
    if kind == "pct":
        return f"{v * 100:.0f}%".replace(".", ",")
    if kind == "num1":
        return f"{v:.1f}".replace(".", ",")
    if kind == "num2":
        return f"{v:.2f}".replace(".", ",")
    return str(int(v))


def insights(row, avg, d, pid, detail):
    strong, weak = [], []
    if row["rounds"] < MIN_ROUNDS_INSIGHT:
        return strong, weak, f"Precisa de pelo menos {MIN_ROUNDS_INSIGHT} rodadas para comparar (tem {row['rounds']})."
    for key, label, kind, ok in METRICS:
        v, a = row.get(key), avg.get(key)
        if v is None or not a or (ok and not ok(row)):
            continue
        rel = v / a
        txt = f"{label}: {fmt(v, kind)} (grupo {fmt(a, kind)})"
        item = {"key": key, "text": txt, "rel": rel}
        if rel >= 1.12:
            strong.append(item)
        elif rel <= 0.88:
            weak.append(item)
    # lado
    ct, t = row.get("win_ct"), row.get("win_t")
    sides = detail["sides"]
    if ct is not None and t is not None and min(s["rounds"] for s in sides) >= 10:
        if ct - t >= 0.12:
            strong.append({"key": "side", "text": f"Rende mais de CT: vence {fmt(ct, 'pct')} das rodadas (TR {fmt(t, 'pct')})", "rel": 1 + ct - t})
        elif t - ct >= 0.12:
            strong.append({"key": "side", "text": f"Rende mais de TR: vence {fmt(t, 'pct')} das rodadas (CT {fmt(ct, 'pct')})", "rel": 1 + t - ct})
    # mapas
    maps = [m for m in detail["maps"] if m["rounds"] >= 15 and m["kd"] is not None]
    if len(maps) >= 2:
        hi, lo = max(maps, key=lambda m: m["kd"]), min(maps, key=lambda m: m["kd"])
        if hi["kd"] - lo["kd"] >= 0.25:
            strong.append({"key": "map", "text": f"Melhor mapa: {hi['map']} (K/D {fmt(hi['kd'], 'num2')})", "rel": 1.1})
            weak.append({"key": "map", "text": f"Mapa mais difícil: {lo['map']} (K/D {fmt(lo['kd'], 'num2')})", "rel": 0.9})
    # morre sem troca
    if row["deaths"] >= 20:
        untraded = 1 - row["traded_d"] / row["deaths"]
        if untraded >= 0.85:
            weak.append({"key": "untraded", "text": f"{fmt(untraded, 'pct')} das mortes ficam sem troca: jogue mais perto do time", "rel": 0.85})
    if row["op_loss"] >= 10 and row["op_loss"] >= 1.5 * max(row["op_win"], 1):
        weak.append({"key": "opening", "text": f"Morre primeiro com frequência ({row['op_loss']} vezes, abriu {row['op_win']})", "rel": 0.8})
    strong.sort(key=lambda x: -x["rel"])
    weak.sort(key=lambda x: x["rel"])
    return strong[:5], weak[:5], None


def player_detail(conn, pid, f):
    d = Data(conn, f)
    if pid not in d.players:
        return None
    rows = players_table(d)
    for r in rows:
        r["multi_pr"] = div(r["multi"], r["rounds"])
    avg = group_avgs(rows)
    row = next((r for r in rows if r["id"] == pid), None)
    info = d.players[pid]
    if row is None:
        return {"id": pid, "name": info["name"], "empty": True, "filters": f._asdict(), "flags": d.flags}

    elig = [r for r in rows if r["rounds"] >= MIN_ROUNDS]
    rank = {}
    for key in ("rating", "kd", "adr", "hs", "surv", "kpr", "op_pct", "trade_pr", "win"):
        vals = sorted((r for r in elig if r.get(key) is not None), key=lambda r: -r[key])
        pos = next((i + 1 for i, r in enumerate(vals) if r["id"] == pid), None)
        rank[key] = {"pos": pos, "of": len(vals)}

    names = {r["id"]: r["name"] for r in rows}
    sides = []
    for side in ("CT", "T"):
        s = d.PS.get((pid, side), C())
        sides.append({"side": side, "rounds": int(s["rounds"]), "win": div(s["wins"], s["rounds"]),
                      "kills": int(s["kills"]), "deaths": int(s["deaths"]),
                      "kd": div(s["kills"], s["deaths"] or 1) if s["rounds"] else None,
                      "adr": div(s["dmg"], s["rounds"]) if d.flags["damage"] else None})

    maps = []
    for (p, mp), v in d.PM.items():
        if p == pid:
            maps.append({"map": mp, "rounds": int(v["rounds"]), "win": div(v["wins"], v["rounds"]),
                         "kills": int(v["kills"]), "deaths": int(v["deaths"]),
                         "kd": div(v["kills"], v["deaths"] or 1),
                         "adr": div(v["dmg"], v["rounds"]) if d.flags["damage"] else None})
    maps.sort(key=lambda x: -x["rounds"])

    # tendência por dia, com média do grupo
    days = []
    for day in sorted(d.D):
        v = d.PD.get((pid, day))
        if not v or not v["rounds"]:
            continue
        g = d.D[day]
        days.append({"day": day, "rounds": int(v["rounds"]), "kills": int(v["kills"]), "deaths": int(v["deaths"]),
                     "kd": div(v["kills"], v["deaths"] or 1), "group_kd": div(g["kills"], g["deaths"] or 1)})

    weapons = []
    for (p, w), v in d.PW.items():
        if p == pid and (v["kills"] or v["dmg"]):
            weapons.append({"weapon": w, "kills": int(v["kills"]),
                            "hs": div(v["hs"], v["kills"]) if d.flags["headshot"] else None,
                            "dmg": int(v["dmg"]) if d.flags["damage"] else None,
                            "share": div(v["kills"], row["kills"])})
    weapons.sort(key=lambda x: -x["kills"])

    opp = {}
    for (a, b), n in d.H2H.items():
        if a == pid and d.human(b):
            opp.setdefault(b, [0, 0])[0] += n
        elif b == pid and d.human(a):
            opp.setdefault(a, [0, 0])[1] += n
    rivals = [{"id": o, "name": d.name(o), "kills": k, "deaths": de, "net": k - de} for o, (k, de) in opp.items()]
    rivals.sort(key=lambda x: -(x["kills"] + x["deaths"]))

    mates = []
    for (a, b), v in d.DUO.items():
        if pid in (a, b):
            o = b if a == pid else a
            if d.human(o) and v["rounds"] >= 3:
                mates.append({"id": o, "name": d.name(o), "rounds": int(v["rounds"]),
                              "win": div(v["wins"], v["rounds"])})
    mates.sort(key=lambda x: -x["rounds"])

    buys = None
    if d.flags["buys"]:
        items = d.ITEMS.get(pid, Counter())
        P = d.P[pid]
        buys = {"items": [{"item": i, "n": n} for i, n in items.most_common(12)],
                "spend_avg": div(P["spend"], P["spend_rounds"]),
                "group_spend_avg": avg.get("spend_avg"),
                "eco": [{"cat": c, "label": ECO_LABEL[c], "rounds": int(P["eco_" + c]),
                         "win": div(P["eco_" + c + "_w"], P["eco_" + c])}
                        for c in ("pistola", "eco", "forcado", "completo") if P["eco_" + c]]}

    P = d.P[pid]
    clutches = [{"vs": n, "att": int(P[f"clutch_1v{n}_att"]), "won": int(P[f"clutch_1v{n}_won"])}
                for n in range(1, 6) if P[f"clutch_1v{n}_att"]]

    detail = {"sides": sides, "maps": maps}
    strong, weak, note = insights(row, avg, d, pid, detail)

    first_seen = min((r["started_at"] for r in d.rounds if pid in d.rp.get(r["id"], {})), default=None)
    last_seen = max((r["started_at"] for r in d.rounds if pid in d.rp.get(r["id"], {})), default=None)
    return {
        "id": pid, "name": info["name"], "bot": info["bot"], "filters": f._asdict(), "flags": d.flags,
        "stats": row, "avg": avg, "rank": rank, "strong": strong, "weak": weak, "insight_note": note,
        "sides": sides, "maps": maps, "days": days, "weapons": weapons,
        "rivals": rivals, "mates": mates, "buys": buys, "clutches": clutches,
        "first_seen": first_seen, "last_seen": last_seen, "min_rounds": MIN_ROUNDS,
        "group_size": len([r for r in rows if r["rounds"] >= MIN_ROUNDS]),
    }
