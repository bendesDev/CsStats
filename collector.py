#!/usr/bin/env python3
"""Fragboard: coletor de logs do Counter-Strike: Source + servidor do painel.

Recebe o log do servidor por UDP (logaddress_add), importa arquivos .log,
grava tudo num SQLite (WAL) e serve o painel web. Só biblioteca padrão.

    python3 collector.py                      # UDP :27500 + painel :8080
    python3 collector.py --import logs/*.log  # importa arquivos e sai
    python3 collector.py --raw raw.log        # também grava as linhas cruas
"""
import argparse
import hashlib
import json
import mimetypes
import os
import re
import socket
import sqlite3
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import stats

HERE = Path(__file__).resolve().parent
MAX_UPLOAD = 100 * 2**20  # 100 MB por arquivo
WEB = HERE / "web"

# --------------------------------------------------------------------------
# Banco
# --------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, is_bot INTEGER NOT NULL DEFAULT 0,
    first_seen REAL, last_seen REAL);
CREATE TABLE IF NOT EXISTS matches (
    id INTEGER PRIMARY KEY, map TEXT NOT NULL, source TEXT,
    started_at REAL, ended_at REAL, score_ct INTEGER DEFAULT 0, score_t INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS rounds (
    id INTEGER PRIMARY KEY, match_id INTEGER NOT NULL REFERENCES matches(id),
    num INTEGER NOT NULL, started_at REAL, ended_at REAL, winner TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS round_players (
    round_id INTEGER NOT NULL, player_id TEXT NOT NULL, team TEXT NOT NULL,
    PRIMARY KEY (round_id, player_id));
CREATE TABLE IF NOT EXISTS kills (
    id INTEGER PRIMARY KEY, round_id INTEGER NOT NULL, ts REAL NOT NULL,
    killer TEXT, victim TEXT NOT NULL, killer_team TEXT, victim_team TEXT,
    weapon TEXT, headshot INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS damage (
    id INTEGER PRIMARY KEY, round_id INTEGER NOT NULL, ts REAL NOT NULL,
    attacker TEXT NOT NULL, victim TEXT NOT NULL, attacker_team TEXT, victim_team TEXT,
    weapon TEXT, dmg INTEGER NOT NULL, hitgroup TEXT);
CREATE TABLE IF NOT EXISTS bomb (
    round_id INTEGER NOT NULL, ts REAL NOT NULL, player TEXT, event TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS purchases (
    round_id INTEGER NOT NULL, ts REAL NOT NULL, player TEXT NOT NULL, team TEXT, item TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mvps (
    round_id INTEGER NOT NULL, player TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS seen (hash BLOB PRIMARY KEY) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_rounds_match ON rounds(match_id);
CREATE INDEX IF NOT EXISTS ix_kills_round ON kills(round_id);
CREATE INDEX IF NOT EXISTS ix_damage_round ON damage(round_id);
CREATE INDEX IF NOT EXISTS ix_rp_player ON round_players(player_id);
"""


def connect(path, readonly=False):
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    else:
        conn = sqlite3.connect(path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.executescript(SCHEMA)
    conn.row_factory = sqlite3.Row
    return conn


# --------------------------------------------------------------------------
# Parser de linhas do log (formato HL/Source)
# --------------------------------------------------------------------------
LINE_RE = re.compile(r"^L (\d\d)/(\d\d)/(\d{4}) - (\d\d):(\d\d):(\d\d): (.*?)\s*$")
P = r'"(?P<{0}name>.*?)<(?P<{0}uid>-?\d+)><(?P<{0}sid>[^>]*)><(?P<{0}team>[^>]*)>"'
PA, PB = P.format("a"), P.format("b")
POS = r'(?: \[[^\]]*\])?'  # posições que alguns plugins inserem

RX = {
    "kill": re.compile(rf'^{PA}{POS} killed {PB}{POS} with "(?P<weapon>[^"]*)"(?P<rest>.*)$'),
    "attack": re.compile(rf'^{PA}{POS} attacked {PB}{POS} with "(?P<weapon>[^"]*)"(?P<rest>.*)$'),
    "suicide": re.compile(rf'^{PA} committed suicide with "(?P<weapon>[^"]*)"'),
    "ptrig": re.compile(rf'^{PA} triggered "(?P<ev>[^"]+)"(?P<rest>.*)$'),
    "ttrig": re.compile(r'^Team "(?P<team>[^"]+)" triggered "(?P<ev>[^"]+)"(?P<rest>.*)$'),
    "wtrig": re.compile(r'^World triggered "(?P<ev>[^"]+)"(?P<rest>.*)$'),
    "join": re.compile(rf'^{PA} joined team "(?P<team>[^"]+)"'),
    "enter": re.compile(rf'^{PA} entered the game'),
    "disc": re.compile(rf'^{PA} disconnected'),
    "rename": re.compile(rf'^{PA} changed name to "(?P<new>.*)"'),
    "buy": re.compile(rf'^{PA} purchased "(?P<item>[^"]+)"'),
    "map": re.compile(r'^(?:Loading|Started) map "(?P<map>[^"]+)"'),
}
PROP = re.compile(r'\((\w+)(?: "([^"]*)")?\)')

TEAM = {"CT": "CT", "TERRORIST": "T", "T": "T"}
IGNORED = re.compile(r'^(Log file |server_cvar|"[^"]*" = |Team "[^"]+" scored|.*" connected, address|.*" STEAM USERID validated|.*" say(_team)? "|rcon from|Server cvars|Started map|Loading map)')
HS_WINDOW = 1.0  # s entre a linha de kill e a de headshot (SuperLogs)


def props(rest):
    return {k: v for k, v in PROP.findall(rest or "")}


def parse_ts(m):
    mo, d, y, hh, mi, ss = (int(x) for x in m.groups()[:6])
    return datetime(y, mo, d, hh, mi, ss).timestamp()


def player_id(name, sid):
    if sid == "BOT":
        return "BOT:" + name, True
    if sid.startswith("STEAM_") and sid[6:7].isdigit() or sid.startswith("[U:"):
        return sid, False
    return "nome:" + name, False  # sv_lan 1 / STEAM_ID_PENDING: usa o nome


class SourceState:
    """Estado de uma fonte (um servidor via UDP ou um arquivo)."""

    def __init__(self, name):
        self.name = name
        self.match_id = None
        self.map = None
        self.round_id = None
        self.round_num = 0
        self.round_winner = None
        self.round_reason = None
        self.round_has_events = False
        self.participants = {}   # pid -> team (rodada atual)
        self.teams = {}          # pid -> team (conectados)
        self.hp = {}             # pid -> hp na rodada
        self.pending_hs = {}     # pid -> ts de "triggered headshot" sem kill
        self.last_kill = {}      # pid -> (kill_id, ts, headshot)
        self.dup = {}            # (ts, texto) -> ocorrências, p/ hash de dedup
        self.dup_ts = None
        self.last_ts = 0


class Ingestor:
    """Interpreta linhas de log e grava no banco. Usado pelo UDP e pelo --import."""

    def __init__(self, conn, raw_path=None):
        self.conn = conn
        self.lock = threading.RLock()  # UDP e uploads gravam pela mesma conexão
        self.sources = {}
        self.raw = open(raw_path, "a", encoding="utf-8") if raw_path else None
        self.version = 0  # muda a cada commit -> invalida cache do painel
        self.last_event = 0
        self.unknown = {}
        self.lines = self.dupes = 0

    # ---- API ----
    def feed(self, source, line, commit=True):
        with self.lock:
            if self.raw:
                self.raw.write(line.rstrip("\n") + "\n")
                self.raw.flush()
            m = LINE_RE.match(line.strip("\x00\r\n "))
            if not m:
                return
            st = self.sources.get(source) or self.sources.setdefault(source, SourceState(source))
            ts = parse_ts(m)
            msg = m.group(7)
            if not self._fresh(st, ts, msg):
                self.dupes += 1
                return
            self.lines += 1
            self._handle(st, ts, msg)
            st.last_ts = ts
            self.last_event = max(self.last_event, ts)
            if commit:
                self.commit()

    def commit(self):
        with self.lock:
            self.conn.commit()
            self.version += 1

    def close_source(self, source):
        with self.lock:
            st = self.sources.pop(source, None)
            if st:
                self._end_round(st, st.last_ts)
                self._end_match(st, st.last_ts)
            self.commit()

    def import_lines(self, src, lines):
        """Importa um log inteiro (arquivo ou upload). Devolve (novas, duplicadas, partidas novas)."""
        before = (self.lines, self.dupes, self._count_matches())
        for i, line in enumerate(lines):
            self.feed(src, line, commit=False)
            if i % 5000 == 0:
                self.commit()
        self.close_source(src)
        return self.lines - before[0], self.dupes - before[1], self._count_matches() - before[2]

    def _count_matches(self):
        with self.lock:
            return self.conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0]

    def import_file(self, path):
        with open(path, encoding="utf-8", errors="replace") as fh:
            return self.import_lines("arquivo:" + os.path.abspath(path), fh)[:2]

    def import_upload(self, name, data):
        text = data.decode("utf-8", errors="replace")
        digest = hashlib.blake2b(data, digest_size=8).hexdigest()
        return self.import_lines(f"upload:{name}:{digest}", text.splitlines())

    # ---- dedup: mesma linha no mesmo segundo conta pela ordem de ocorrência ----
    def _fresh(self, st, ts, msg):
        if ts != st.dup_ts:
            st.dup, st.dup_ts = {}, ts
        n = st.dup.get(msg, 0)
        st.dup[msg] = n + 1
        h = hashlib.blake2b(f"{ts}|{n}|{msg}".encode(), digest_size=16).digest()
        try:
            self.conn.execute("INSERT INTO seen(hash) VALUES (?)", (h,))
            return True
        except sqlite3.IntegrityError:
            return False

    # ---- jogadores ----
    def _player(self, m, p, ts):
        name, sid, team = m.group(p + "name"), m.group(p + "sid"), m.group(p + "team")
        pid, bot = player_id(name, sid)
        self.conn.execute(
            "INSERT INTO players(id,name,is_bot,first_seen,last_seen) VALUES (?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, last_seen=excluded.last_seen",
            (pid, name, int(bot), ts, ts))
        return pid, TEAM.get(team)

    def _touch(self, st, pid, team):
        if team:
            st.teams[pid] = team
            if st.round_id:
                st.participants.setdefault(pid, team)

    # ---- partidas e rodadas ----
    def _start_match(self, st, ts, mapname):
        self._end_round(st, ts)
        self._end_match(st, ts)
        st.map = mapname
        cur = self.conn.execute(
            "INSERT INTO matches(map,source,started_at,ended_at) VALUES (?,?,?,?)",
            (mapname, st.name, ts, ts))
        st.match_id = cur.lastrowid
        st.round_num = 0

    def _end_match(self, st, ts):
        if not st.match_id:
            return
        mid = st.match_id
        n = self.conn.execute("SELECT COUNT(*) FROM rounds WHERE match_id=?", (mid,)).fetchone()[0]
        if n == 0:
            self.conn.execute("DELETE FROM matches WHERE id=?", (mid,))
        else:
            self.conn.execute(
                "UPDATE matches SET ended_at=?, "
                "score_ct=(SELECT COUNT(*) FROM rounds WHERE match_id=? AND winner='CT'), "
                "score_t=(SELECT COUNT(*) FROM rounds WHERE match_id=? AND winner='T') WHERE id=?",
                (ts, mid, mid, mid))
        st.match_id = None

    def _start_round(self, st, ts):
        self._end_round(st, ts)
        if not st.match_id:
            self._start_match(st, ts, st.map or "desconhecido")
        st.round_num += 1
        cur = self.conn.execute(
            "INSERT INTO rounds(match_id,num,started_at) VALUES (?,?,?)",
            (st.match_id, st.round_num, ts))
        st.round_id = cur.lastrowid
        st.round_winner = st.round_reason = None
        st.round_has_events = False
        st.participants = {p: t for p, t in st.teams.items() if t}
        st.hp = {}
        st.pending_hs, st.last_kill = {}, {}

    def _end_round(self, st, ts):
        rid = st.round_id
        if not rid:
            return
        st.round_id = None
        if not st.round_winner and not st.round_has_events:
            # rodada vazia (restart, aquecimento): descarta
            for t in ("kills", "damage", "bomb", "purchases", "mvps"):
                self.conn.execute(f"DELETE FROM {t} WHERE round_id=?", (rid,))
            self.conn.execute("DELETE FROM rounds WHERE id=?", (rid,))
            st.round_num -= 1
            return
        self.conn.execute("UPDATE rounds SET ended_at=?, winner=?, reason=? WHERE id=?",
                          (ts, st.round_winner, st.round_reason, rid))
        self.conn.executemany(
            "INSERT OR IGNORE INTO round_players(round_id,player_id,team) VALUES (?,?,?)",
            [(rid, p, t) for p, t in st.participants.items()])
        self.conn.execute(
            "UPDATE matches SET ended_at=?, "
            "score_ct=(SELECT COUNT(*) FROM rounds WHERE match_id=? AND winner='CT'), "
            "score_t=(SELECT COUNT(*) FROM rounds WHERE match_id=? AND winner='T') WHERE id=?",
            (ts, st.match_id, st.match_id, st.match_id))

    # ---- despacho ----
    def _handle(self, st, ts, msg):
        c = self.conn
        if m := RX["kill"].match(msg):
            a, at = self._player(m, "a", ts)
            v, vt = self._player(m, "b", ts)
            self._touch(st, a, at)
            self._touch(st, v, vt)
            if not st.round_id:
                return
            pr = props(m.group("rest"))
            hs = "headshot" in pr
            if not hs and a in st.pending_hs and ts - st.pending_hs[a] <= HS_WINDOW:
                hs = True
                del st.pending_hs[a]
            cur = c.execute(
                "INSERT INTO kills(round_id,ts,killer,victim,killer_team,victim_team,weapon,headshot) "
                "VALUES (?,?,?,?,?,?,?,?)", (st.round_id, ts, a, v, at, vt, m.group("weapon"), int(hs)))
            st.last_kill[a] = (cur.lastrowid, ts, hs)
            st.round_has_events = True
        elif m := RX["attack"].match(msg):
            a, at = self._player(m, "a", ts)
            v, vt = self._player(m, "b", ts)
            self._touch(st, a, at)
            self._touch(st, v, vt)
            if not st.round_id:
                return
            pr = props(m.group("rest"))
            dmg = int(pr.get("damage", 0) or 0)
            before = st.hp.get(v, 100)
            health = pr.get("health")
            after = max(0, int(health)) if health not in (None, "") else max(0, before - dmg)
            real = min(dmg, before) if health is None else max(0, before - after)
            st.hp[v] = after
            c.execute(
                "INSERT INTO damage(round_id,ts,attacker,victim,attacker_team,victim_team,weapon,dmg,hitgroup) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (st.round_id, ts, a, v, at, vt, m.group("weapon"), real, pr.get("hitgroup")))
            st.round_has_events = True
        elif m := RX["suicide"].match(msg):
            v, vt = self._player(m, "a", ts)
            self._touch(st, v, vt)
            if st.round_id:
                c.execute("INSERT INTO kills(round_id,ts,killer,victim,victim_team,weapon) VALUES (?,?,?,?,?,?)",
                          (st.round_id, ts, None, v, vt, m.group("weapon")))
                st.round_has_events = True
        elif m := RX["ptrig"].match(msg):
            p, t = self._player(m, "a", ts)
            self._touch(st, p, t)
            ev = m.group("ev")
            evl = ev.lower()
            if not st.round_id:
                return
            if evl == "headshot":
                lk = st.last_kill.get(p)
                if lk and not lk[2] and ts - lk[1] <= HS_WINDOW:
                    c.execute("UPDATE kills SET headshot=1 WHERE id=?", (lk[0],))
                    st.last_kill[p] = (lk[0], lk[1], True)
                else:
                    st.pending_hs[p] = ts
            elif evl in ("round_mvp", "mvp"):
                c.execute("INSERT INTO mvps(round_id,player) VALUES (?,?)", (st.round_id, p))
            elif ev in ("Planted_The_Bomb", "Defused_The_Bomb", "Begin_Bomb_Defuse_With_Kit",
                        "Begin_Bomb_Defuse_Without_Kit", "Got_The_Bomb", "Dropped_The_Bomb",
                        "Rescued_A_Hostage", "Touched_A_Hostage", "Killed_A_Hostage"):
                c.execute("INSERT INTO bomb(round_id,ts,player,event) VALUES (?,?,?,?)",
                          (st.round_id, ts, p, ev))
                if ev in ("Planted_The_Bomb", "Defused_The_Bomb", "Rescued_A_Hostage"):
                    st.round_has_events = True
        elif m := RX["ttrig"].match(msg):
            team = TEAM.get(m.group("team"))
            if st.round_id and team:
                st.round_winner, st.round_reason = team, m.group("ev")
        elif m := RX["wtrig"].match(msg):
            ev = m.group("ev")
            if ev == "Round_Start":
                self._start_round(st, ts)
            elif ev == "Round_End":
                self._end_round(st, ts)
            elif ev == "Round_Draw":
                if st.round_id:
                    st.round_winner, st.round_reason = None, "Round_Draw"
                    st.round_has_events = True
            elif ev in ("Game_Commencing",) or ev.startswith("Restart_Round"):
                # reinício: rodadas até aqui eram aquecimento
                self._end_round(st, ts)
                if st.match_id:
                    mapname = st.map
                    self._discard_match(st)
                    self._start_match(st, ts, mapname)
        elif m := RX["buy"].match(msg):
            p, t = self._player(m, "a", ts)
            self._touch(st, p, t)
            if st.round_id:
                c.execute("INSERT INTO purchases(round_id,ts,player,team,item) VALUES (?,?,?,?,?)",
                          (st.round_id, ts, p, t, m.group("item")))
        elif m := RX["join"].match(msg):
            p, _ = self._player(m, "a", ts)
            t = TEAM.get(m.group("team"))
            if t:
                st.teams[p] = t
                if st.round_id:
                    st.participants.setdefault(p, t)
            else:
                st.teams.pop(p, None)
        elif m := RX["enter"].match(msg):
            p, t = self._player(m, "a", ts)
            self._touch(st, p, t)
        elif m := RX["disc"].match(msg):
            p, _ = self._player(m, "a", ts)
            st.teams.pop(p, None)
        elif m := RX["rename"].match(msg):
            pid, _ = self._player(m, "a", ts)
            if not pid.startswith("nome:"):
                c.execute("UPDATE players SET name=? WHERE id=?", (m.group("new"), pid))
        elif m := RX["map"].match(msg):
            if msg.startswith("Loading") or m.group("map") != st.map:
                self._start_match(st, ts, m.group("map"))
        elif not IGNORED.match(msg):
            key = re.sub(r'"[^"]*"', '"…"', msg)[:80]
            self.unknown[key] = self.unknown.get(key, 0) + 1

    def _discard_match(self, st):
        mid = st.match_id
        rids = [r[0] for r in self.conn.execute("SELECT id FROM rounds WHERE match_id=?", (mid,))]
        for rid in rids:
            for t in ("kills", "damage", "bomb", "purchases", "mvps", "round_players"):
                self.conn.execute(f"DELETE FROM {t} WHERE round_id=?", (rid,))
        self.conn.execute("DELETE FROM rounds WHERE match_id=?", (mid,))
        self.conn.execute("DELETE FROM matches WHERE id=?", (mid,))
        st.match_id = None


# --------------------------------------------------------------------------
# UDP
# --------------------------------------------------------------------------
def udp_loop(ing, host, port, secret=None):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((host, port))
    print(f"[udp] ouvindo logs em {host}:{port}", flush=True)
    while True:
        data, addr = sock.recvfrom(65535)
        if data.startswith(b"\xff\xff\xff\xff"):
            data = data[4:]
        if data[:1] == b"S":  # sv_logsecret
            if secret is None:
                continue
            data = data[1:]
            if not data.startswith(secret.encode()):
                continue
            data = data[len(secret):]
        elif data[:1] == b"R":
            data = data[1:]
        text = data.decode("utf-8", errors="replace")
        src = f"udp:{addr[0]}:{addr[1]}"
        for line in text.split("\n"):
            if line.strip("\x00 "):
                try:
                    ing.feed(src, line)
                except Exception as e:  # nunca derruba o listener
                    print(f"[udp] erro em {line[:120]!r}: {e}", file=sys.stderr, flush=True)


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
class Api:
    def __init__(self, db_path, ing):
        self.db_path = db_path
        self.ing = ing
        self.local = threading.local()
        self.cache = {}
        self.cache_lock = threading.Lock()

    def conn(self):
        c = getattr(self.local, "c", None)
        if c is None:
            c = self.local.c = connect(self.db_path, readonly=True)
        return c

    def cached(self, key, fn):
        ver = self.ing.version if self.ing else 0
        with self.cache_lock:
            hit = self.cache.get(key)
            if hit and hit[0] == ver:
                return hit[1]
        val = fn()
        with self.cache_lock:
            if len(self.cache) > 200:
                self.cache.clear()
            self.cache[key] = (ver, val)
        return val


def make_handler(api):
    pages = {"/": "dashboard.html", "/jogador": "jogador.html"}

    class H(BaseHTTPRequestHandler):
        server_version = "Fragboard/1.0"

        def log_message(self, fmt, *args):
            pass

        def send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)

        def json(self, obj, code=200):
            self.send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def do_POST(self):
            u = urlparse(self.path)
            if u.path != "/api/upload":
                return self.json({"erro": "não encontrado"}, 404)
            if not getattr(api, "upload", False) or not api.ing:
                return self.json({"erro": "envio de log desativado neste servidor (--sem-upload)"}, 403)
            size = int(self.headers.get("Content-Length") or 0)
            if size <= 0:
                return self.json({"erro": "arquivo vazio"}, 400)
            if size > MAX_UPLOAD:
                return self.json({"erro": f"arquivo maior que {MAX_UPLOAD // 2**20} MB"}, 413)
            data = self.rfile.read(size)
            name = os.path.basename(unquote(self.headers.get("X-Filename") or "log"))[:120]
            if b"\x00" in data[:4096] and not data.startswith(b"\xff\xff\xff\xff"):
                return self.json({"erro": f"{name} não parece um arquivo de texto"}, 400)
            try:
                new, dup, matches = api.ing.import_upload(name, data)
            except Exception as e:
                import traceback
                traceback.print_exc()
                return self.json({"erro": str(e)}, 500)
            print(f"[upload] {name}: {new} linhas novas, {dup} repetidas, {matches} partidas", flush=True)
            return self.json({"arquivo": name, "novas": new, "duplicadas": dup, "partidas": matches})

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            f = stats.Filters(q.get("period", "all"), q.get("map", ""), q.get("bots", "0") == "1")
            try:
                if u.path == "/api/meta":
                    data = api.cached(("meta",), lambda: stats.meta(api.conn()))
                    data = dict(data, title=getattr(api, "title", "Fragboard"),
                                upload=bool(getattr(api, "upload", False)),
                                version=api.ing.version if api.ing else 0,
                                last_event=api.ing.last_event if api.ing else None)
                    return self.json(data)
                if u.path == "/api/summary":
                    return self.json(api.cached(("sum", f), lambda: stats.summary(api.conn(), f)))
                if u.path == "/api/player":
                    pid = q.get("id", "")
                    data = api.cached(("pl", pid, f), lambda: stats.player_detail(api.conn(), pid, f))
                    return self.json(data) if data else self.json({"erro": "jogador não encontrado"}, 404)
                if u.path == "/api/debug" and api.ing:
                    top = sorted(api.ing.unknown.items(), key=lambda kv: -kv[1])[:40]
                    return self.json({"linhas": api.ing.lines, "duplicadas": api.ing.dupes,
                                      "nao_reconhecidas": top})
            except Exception as e:  # erro de cálculo não derruba o servidor
                import traceback
                traceback.print_exc()
                return self.json({"erro": str(e)}, 500)
            name = pages.get(u.path) or u.path.lstrip("/")
            path = (WEB / name).resolve()
            if WEB in path.parents and path.is_file():
                ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype.endswith("javascript"):
                    ctype += "; charset=utf-8"
                return self.send(200, path.read_bytes(), ctype)
            self.send(404, "não encontrado".encode(), "text/plain; charset=utf-8")

    return H


def main():
    ap = argparse.ArgumentParser(description="Fragboard — estatísticas de CS:Source a partir do log do servidor")
    ap.add_argument("--db", default=str(HERE / "fragboard.db"))
    ap.add_argument("--titulo", default="Fragboard", help="nome exibido no topo do painel")
    ap.add_argument("--min-rodadas", type=int, default=stats.MIN_ROUNDS,
                    help="rodadas mínimas para entrar em rankings e médias")
    ap.add_argument("--udp", default="0.0.0.0:27500", help="host:porta do log UDP")
    ap.add_argument("--http", default="0.0.0.0:8080", help="host:porta do painel")
    ap.add_argument("--import", dest="imports", nargs="+", metavar="LOG", help="importa arquivos e sai")
    ap.add_argument("--raw", help="anexa cada linha recebida neste arquivo")
    ap.add_argument("--secret", help="sv_logsecret do servidor, se usar")
    ap.add_argument("--no-udp", action="store_true", help="não escuta UDP (só importação/envio de log)")
    ap.add_argument("--sem-upload", action="store_true", help="desativa o envio de log pelo painel")
    a = ap.parse_args()

    stats.MIN_ROUNDS = a.min_rodadas
    conn = connect(a.db)
    ing = Ingestor(conn, a.raw)

    if a.imports:
        for path in a.imports:
            new, dup = ing.import_file(path)
            print(f"{path}: {new} linhas novas, {dup} já importadas")
        if ing.unknown:
            print("linhas não reconhecidas (amostra):")
            for k, n in sorted(ing.unknown.items(), key=lambda kv: -kv[1])[:10]:
                print(f"  {n:5d}  {k}")
        return

    if not a.no_udp:
        h, p = a.udp.rsplit(":", 1)
        threading.Thread(target=udp_loop, args=(ing, h, int(p), a.secret), daemon=True).start()

    # fecha rodadas de fontes UDP que ficaram mudas (servidor caiu, mapa trocou sem log)
    def reaper():
        while True:
            time.sleep(60)
            now = time.time()
            for src, st in list(ing.sources.items()):
                if src.startswith("udp:") and st.last_ts and now - st.last_ts > 1800:
                    ing.close_source(src)
    threading.Thread(target=reaper, daemon=True).start()

    h, p = a.http.rsplit(":", 1)
    api = Api(a.db, ing)
    api.title = a.titulo
    api.upload = not a.sem_upload
    srv = ThreadingHTTPServer((h, int(p)), make_handler(api))
    print(f"[http] painel em http://{'localhost' if h == '0.0.0.0' else h}:{p}/", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for src in list(ing.sources):
            ing.close_source(src)
        conn.commit()


if __name__ == "__main__":
    main()
