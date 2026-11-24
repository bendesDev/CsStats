#!/usr/bin/env python3
"""Gera partidas falsas de CS:S no formato real do log (mp_logdetail 3 + SuperLogs).

    python3 demo.py                          # 15 dias de jogatina em demo_logs/
    python3 demo.py --dias 30 --seed 7
    python3 demo.py --udp 127.0.0.1:27500 --velocidade 20   # uma partida "ao vivo"
"""
import argparse
import random
import socket
import time
from datetime import datetime, timedelta
from pathlib import Path

# nome, habilidade, chance de headshot, gosta de AWP
ELENCO = [
    ("Viper", 1.15, 0.42, False), ("Moose", 0.85, 0.30, False), ("Raptor", 1.25, 0.38, True),
    ("Nova", 1.05, 0.50, False), ("Pixel", 0.75, 0.25, False), ("Ghost", 1.00, 0.35, True),
    ("Blaze", 1.10, 0.45, False), ("Echo", 0.90, 0.33, False), ("Frost", 0.95, 0.40, False),
    ("Tank", 0.80, 0.28, False),
]
MAPS = ["de_dust2", "de_inferno", "de_nuke", "cs_office", "de_train", "de_aztec"]

POWER = {"knife": 0.2, "glock": 0.55, "usp": 0.6, "p228": 0.65, "deagle": 0.8, "fiveseven": 0.65,
         "mp5navy": 0.8, "p90": 0.85, "ump45": 0.8, "galil": 0.9, "famas": 0.9, "ak47": 1.0,
         "m4a1": 1.0, "sg552": 1.0, "aug": 1.0, "scout": 0.9, "awp": 1.2, "m3": 0.75, "xm1014": 0.85}
BASE_DMG = {"glock": 25, "usp": 34, "p228": 40, "deagle": 54, "fiveseven": 25, "mp5navy": 26,
            "p90": 26, "ump45": 30, "galil": 30, "famas": 30, "ak47": 36, "m4a1": 33, "sg552": 33,
            "aug": 32, "scout": 75, "awp": 115, "m3": 60, "xm1014": 50, "knife": 55, "hegrenade": 72}
PRICE = {"ak47": 2500, "m4a1": 3100, "awp": 4750, "famas": 2250, "galil": 2000, "mp5navy": 1500,
         "deagle": 650, "p90": 2350, "vesthelm": 1000, "vest": 650, "hegrenade": 300,
         "flashbang": 200, "smokegrenade": 300, "defuser": 200, "scout": 2750}


class Player:
    def __init__(self, uid, name, skill, hs, awp):
        self.uid, self.name, self.skill, self.hs, self.awp = uid, name, skill, hs, awp
        self.sid = f"STEAM_0:{uid % 2}:{1000 + uid * 7919}"
        self.team = None
        self.reset_match()

    def reset_match(self):
        self.money, self.weapon, self.armor = 800, None, 0

    def tag(self):
        return f'"{self.name}<{self.uid}><{self.sid}><{"CT" if self.team == "CT" else "TERRORIST"}>"'


class Sim:
    def __init__(self, rng):
        self.rng = rng
        self.lines = []
        self.t = None

    def emit(self, msg, dt=0.0):
        self.t += timedelta(seconds=dt)
        self.lines.append(f"L {self.t:%m/%d/%Y - %H:%M:%S}: {msg}")

    def match(self, start, mapname, players, maxrounds=15):
        rng = self.rng
        self.t = start
        self.emit(f'Log file started (file "logs/L{start:%m%d}000.log") (game "/srv/css/cstrike") (version "7882378")')
        self.emit(f'Loading map "{mapname}"')
        self.emit(f'Started map "{mapname}" (CRC "-{rng.randrange(10**8, 10**9)}")', 1)
        self.emit('server_cvar: "mp_logdetail" "3"')
        for p in players:
            p.reset_match()
            self.emit(f'"{p.name}<{p.uid}><{p.sid}><>" connected, address "192.168.0.{20 + p.uid}:27005"', rng.uniform(0, 3))
            self.emit(f'"{p.name}<{p.uid}><{p.sid}><>" entered the game', rng.uniform(1, 4))
        # times equilibrados: escolha em serpentina por habilidade, com um pouco de bagunça
        ps = sorted(players, key=lambda p: -p.skill * rng.uniform(0.85, 1.15))
        ct = [p for i, p in enumerate(ps) if i % 4 in (0, 3)]
        tr = [p for i, p in enumerate(ps) if i % 4 in (1, 2)]
        if rng.random() < 0.5:
            ct, tr = tr, ct
        for p in ct:
            p.team = "CT"
            self.emit(f'"{p.name}<{p.uid}><{p.sid}><Unassigned>" joined team "CT"', rng.uniform(0, 2))
        for p in tr:
            p.team = "T"
            self.emit(f'"{p.name}<{p.uid}><{p.sid}><Unassigned>" joined team "TERRORIST"', rng.uniform(0, 2))
        # aquecimento: um round que será descartado
        self.emit('World triggered "Round_Start"', 5)
        a, b = rng.choice(ct), rng.choice(tr)
        self.emit(f'{a.tag()} killed {b.tag()} with "usp"', 6)
        self.emit('World triggered "Game_Commencing"', 3)

        score = {"CT": 0, "T": 0}
        streak = {"CT": 0, "T": 0}
        survived = set()
        for num in range(1, maxrounds + 1):
            win = self.round(num, players, score, streak, survived)
            score[win] += 1
            if max(score.values()) > maxrounds // 2:
                break
        self.emit(f'Team "CT" scored "{score["CT"]}" with "{len(ct)}" players', 0)
        self.emit(f'Team "TERRORIST" scored "{score["T"]}" with "{len(tr)}" players', 0)
        self.emit('Log file closed', 8)
        return self.t

    def buy(self, p, num, streak, survived):
        rng, opts = self.rng, []
        if p.uid not in survived or num == 1:
            p.weapon, p.armor = None, 0
        if num == 1:
            if rng.random() < 0.5:
                opts.append("vest")
            elif rng.random() < 0.5:
                opts.append("deagle")
        elif p.weapon is None:
            lost = streak["CT" if p.team == "T" else "T"] >= 2
            rifle = "ak47" if p.team == "T" else ("m4a1" if rng.random() < 0.8 else "famas")
            if p.awp and p.money >= 5900:
                opts += ["awp", "vesthelm"]
            elif p.money >= 3600:
                opts += [rifle, "vesthelm"]
            elif p.money >= 2600 and (lost or rng.random() < 0.3):
                opts += [rng.choice(["galil" if p.team == "T" else "famas", "mp5navy", "p90"]), "vest"]
            elif p.money >= 1300 and rng.random() < 0.3:
                opts += ["deagle", "vest"]
        if p.money - sum(PRICE[o] for o in opts) >= 600:
            opts += rng.sample(["hegrenade", "flashbang", "smokegrenade"], k=rng.randint(1, 2))
        if p.team == "CT" and num > 1 and p.money - sum(PRICE[o] for o in opts) >= 400 and rng.random() < 0.5:
            opts.append("defuser")
        for o in opts:
            if p.money < PRICE[o]:
                continue
            p.money -= PRICE[o]
            if o in POWER:
                p.weapon = o
            if o in ("vest", "vesthelm"):
                p.armor = 100
            self.emit(f'{p.tag()} purchased "{o}"', rng.uniform(0.2, 1.2))

    def gun(self, p):
        return p.weapon or ("usp" if p.team == "CT" else "glock")

    def hit(self, a, b, hp, weapon, rng, kill_shot):
        head = rng.random() < a.hs * (0.6 if weapon in ("awp", "scout") else 1.0)
        dmg = BASE_DMG.get(weapon, 30) * rng.uniform(0.8, 1.1)
        if head:
            dmg *= 4 if not b.armor else 3.2
        elif b.armor:
            dmg *= 0.8
        dmg = int(dmg)
        if kill_shot:
            dmg = max(dmg, hp)
        elif dmg >= hp:
            dmg = max(1, hp - rng.randint(1, max(1, min(hp - 1, 25))))
        armor_dmg = rng.randint(0, 8) if b.armor else 0
        b.armor = max(0, b.armor - armor_dmg)
        return max(dmg, 1), armor_dmg, head

    def round(self, num, players, score, streak, survived):
        rng = self.rng
        self.emit('World triggered "Round_Start"', rng.uniform(4, 7))
        for p in players:
            self.buy(p, num, streak, survived)
        alive = {p.uid: p for p in players}
        hp = {p.uid: 100 for p in players}
        kills_round = {p.uid: 0 for p in players}
        clock, planted_at, bomb_carrier = 0.0, None, None
        last = None
        winner = reason = None

        def team(t):
            return [p for p in alive.values() if p.team == t]

        while True:
            cts, ts_ = team("CT"), team("T")
            if not ts_ and planted_at is None:
                winner, reason = "CT", "CTs_Win"
                break
            if not cts:
                winner, reason = "T", "Terrorists_Win"
                break
            if planted_at is not None and clock - planted_at >= 35:
                winner, reason = "T", "Target_Bombed"
                break
            if planted_at is not None and not ts_:
                d = rng.choice(cts)
                self.emit(f'{d.tag()} triggered "Begin_Bomb_Defuse_With_Kit"', rng.uniform(2, 5))
                self.emit(f'{d.tag()} triggered "Defused_The_Bomb"', 5)
                winner, reason = "CT", "Bomb_Defused"
                break
            if planted_at is None and clock >= 115:
                winner, reason = "CT", "Target_Saved"
                break
            # plantar
            if planted_at is None and ts_ and clock > 35 and rng.random() < 0.18:
                bomb_carrier = rng.choice(ts_)
                self.emit(f'{bomb_carrier.tag()} triggered "Planted_The_Bomb"', rng.uniform(2, 6))
                bomb_carrier.money += 300
                planted_at = clock
                continue
            # duelo (com chance de troca imediata)
            if last and rng.random() < 0.45 and last[0].uid in alive:
                killer = last[0]
                mates = [p for p in alive.values() if p.team == last[1] and p.uid != killer.uid]
                if not mates:
                    last = None
                    continue
                a, b = rng.choice(mates), killer
                dt = rng.uniform(0.5, 4)
            else:
                a, b = rng.choice(cts), rng.choice(ts_)
                if rng.random() < 0.5:
                    a, b = b, a
                dt = rng.uniform(2, 12) if clock > 10 else rng.uniform(12, 25)
            clock += dt
            wa, wb = self.gun(a), self.gun(b)
            pa = a.skill * POWER.get(wa, 0.7) * (1.1 if a.armor else 1)
            pb = b.skill * POWER.get(wb, 0.7) * (1.1 if b.armor else 1)
            win, lose = (a, b) if rng.random() < pa / (pa + pb) else (b, a)
            self.t += timedelta(seconds=dt)
            # o perdedor às vezes acerta antes
            if rng.random() < 0.5 and hp[win.uid] > 30:
                w = self.gun(lose)
                d, ad, head = self.hit(lose, win, hp[win.uid], w, rng, False)
                hp[win.uid] -= d
                self.emit(f'{lose.tag()} attacked {win.tag()} with "{w}" (damage "{d}") (damage_armor "{ad}") '
                          f'(health "{hp[win.uid]}") (armor "{win.armor}") (hitgroup "{"head" if head else "chest"}")')
            if rng.random() < 0.15 and hp[lose.uid] > 10:  # troca de tiro sem morte
                w = self.gun(win)
                d, ad, head = self.hit(win, lose, hp[lose.uid], w, rng, False)
                hp[lose.uid] -= d
                self.emit(f'{win.tag()} attacked {lose.tag()} with "{w}" (damage "{d}") (damage_armor "{ad}") '
                          f'(health "{hp[lose.uid]}") (armor "{lose.armor}") (hitgroup "stomach")')
                last = None
                continue
            w = self.gun(win)
            r = rng.random()
            if r < 0.015:
                w = "knife"
            elif r < 0.035:
                w = "hegrenade"
            head = False
            while hp[lose.uid] > 0:
                final = rng.random() < 0.45 or hp[lose.uid] <= BASE_DMG.get(w, 30) * 0.7
                d, ad, head = self.hit(win, lose, hp[lose.uid], w, rng, final)
                if w == "hegrenade":
                    head = False
                hp[lose.uid] -= d
                self.emit(f'{win.tag()} attacked {lose.tag()} with "{w}" (damage "{d}") (damage_armor "{ad}") '
                          f'(health "{max(0, hp[lose.uid])}") (armor "{lose.armor}") '
                          f'(hitgroup "{"head" if head else rng.choice(["chest", "stomach", "left arm", "right leg"])}")',
                          rng.uniform(0, 0.4))
            # kill (ocasionalmente fogo amigo)
            victim = lose
            if rng.random() < 0.006:
                friends = [p for p in alive.values() if p.team == win.team and p.uid != win.uid]
                if friends:
                    victim, head = rng.choice(friends), False
            kl = f'{win.tag()} killed {victim.tag()} with "{w}"'
            hs_line = f'{win.tag()} triggered "headshot"'
            if head and rng.random() < 0.5:
                self.emit(hs_line)
                self.emit(kl)
            else:
                self.emit(kl)
                if head:
                    self.emit(hs_line)
            del alive[victim.uid]
            survived.discard(victim.uid)
            if victim.team != win.team:
                kills_round[win.uid] += 1
                win.money = min(16000, win.money + 300)
                last = (win, victim.team)
            else:
                last = None
        # fim
        lose_t = "T" if winner == "CT" else "CT"
        score_after = dict(score)
        score_after[winner] += 1
        self.emit(f'Team "{"CT" if winner == "CT" else "TERRORIST"}" triggered "{reason}" '
                  f'(CT "{score_after["CT"]}") (T "{score_after["T"]}")', rng.uniform(0.5, 2))
        mvp_cands = [p for p in players if p.team == winner]
        mvp = max(mvp_cands, key=lambda p: (kills_round[p.uid], rng.random()))
        self.emit(f'{mvp.tag()} triggered "round_mvp"')
        self.emit('World triggered "Round_End"')
        streak[winner], streak[lose_t] = 0, streak[lose_t] + 1
        for p in players:
            if p.team == winner:
                p.money = min(16000, p.money + 3250)
            else:
                p.money = min(16000, p.money + min(3400, 1400 + 500 * (streak[lose_t] - 1)))
        survived.clear()
        survived.update(alive)
        return winner


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias", type=int, default=15, help="dias com partidas a gerar")
    ap.add_argument("--out", default="demo_logs")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--udp", help="host:porta: manda uma partida ao vivo para o coletor")
    ap.add_argument("--velocidade", type=float, default=10, help="multiplicador de tempo no modo --udp")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    elenco = [Player(i + 2, *g) for i, g in enumerate(ELENCO)]

    if a.udp:
        host, port = a.udp.rsplit(":", 1)
        sim = Sim(rng)
        players = rng.sample(elenco, rng.randint(8, 10))
        sim.match(datetime.now().replace(microsecond=0), rng.choice(MAPS), players)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        prev = None
        for line in sim.lines:
            ts = datetime.strptime(line[2:23], "%m/%d/%Y - %H:%M:%S")
            if prev:
                time.sleep(max(0, (ts - prev).total_seconds()) / a.velocidade)
            prev = ts
            sock.sendto(b"\xff\xff\xff\xffR" + line.encode() + b"\n\x00", (host, int(port)))
        print(f"{len(sim.lines)} linhas enviadas para {a.udp}")
        return

    out = Path(a.out)
    out.mkdir(exist_ok=True)
    day = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    days = []
    while len(days) < a.dias:
        if rng.random() < 0.6:  # nem todo dia tem jogo
            days.append(day)
        day -= timedelta(days=1)
    n = 0
    for d in reversed(days):
        t = d.replace(hour=rng.choice([12, 19, 20, 21]), minute=rng.randint(0, 50))
        players = rng.sample(elenco, rng.choice([8, 9, 10, 10]))
        for i in range(rng.choice([2, 2, 3])):
            sim = Sim(rng)
            end = sim.match(t, rng.choice(MAPS), players)
            (out / f"L{d:%Y%m%d}{i:02d}.log").write_text("\n".join(sim.lines) + "\n", encoding="utf-8")
            t = end + timedelta(minutes=2)
            n += 1
    print(f"{n} partidas em {a.dias} dias geradas em {out}/")


if __name__ == "__main__":
    main()
