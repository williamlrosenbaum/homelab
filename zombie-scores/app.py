"""Zombie Defense scores: the shared leaderboard, and a record of who played.

The game calls these from the visitor's browser (nginx passes /zombie-defense/api/ here):
  GET  /scores  the best runs on each map: ?season=2
  POST /play    a run started: {"map": 0, "player": "<random browser id>", "name": "BOB", "season": 2}
  POST /score   it ended: {"run": "<from /play>", "xp": 0, "time": 0, "kills": 0, "level": 1}
  POST /name    put a name on it afterwards: {"run": "...", "name": "BOB"}

The co-op server (zombie-coop) sends in the games of two players:
  POST /coop    {"map": 0, "names": ["BOB", "PLAYER 2"], "players": ["<id>", "<id>"], "season": 2,
                 "xp": 0, "time": 0, "kills": 0, "level": 1}
nginx doesn't pass that one on, so only our own containers can reach it.

Each season has its own leaderboard. The game names its season (SEASON in web_scores.py).

A score needs a run that was started here, has to fit in the time since then, and has to be
one the game could give. That stops made-up numbers, not somebody determined to cheat.
See who played with: docker compose exec zombie-scores python admin.py
"""
import hashlib
import os
import re
import secrets
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field

import store

# ---- Settings: override any of these in docker-compose.yml under environment ----
RATE_LIMIT = int(os.getenv("RATE_LIMIT", 120))      # requests that save something, per visitor...
RATE_WINDOW = int(os.getenv("RATE_WINDOW", 3600))   # ...per this many seconds
KEEP = 5                                            # places on each map's board
MAPS = 4
NAME_TIME = 1800                                    # seconds after a run to put a name on it

app = FastAPI(title="Zombie Defense scores", docs_url=None, redoc_url=None, openapi_url=None)
api = APIRouter(prefix="/zombie-defense/api")
hits: dict[str, deque] = defaultdict(deque)
store.setup()


# ---------------------------------------------------------------- names
def blocked_words():
    lines = (Path(__file__).parent / "blocked-names.txt").read_text(encoding="utf-8").split("\n")
    words = [w.strip().upper() for w in lines if w.strip() and not w.startswith("#")]
    return ([w for w in words if not w.startswith("=")], {w[1:] for w in words if w.startswith("=")})


ANYWHERE, WHOLE = blocked_words()
LOOKALIKES = str.maketrans("0134578", "OIEASTB")


def clean_name(name):
    """The name as the game's own name box would allow it, or "" if it can't be shown."""
    name = " ".join(name.upper().split())[:10].strip()
    if not re.fullmatch(r"[A-Z0-9 -]*[A-Z0-9][A-Z0-9 -]*", name):
        return ""
    for text in (name, name.translate(LOOKALIKES)):
        joined = re.sub(r"[^A-Z0-9]", "", text)
        if joined in WHOLE or any(w in WHOLE for w in re.split(r"[ -]+", text)):
            return ""
        once = re.sub(r"(.)\1+", r"\1", joined)     # doubled letters don't get around it
        if any(w in joined or w in once for w in ANYWHERE):
            return ""
    return name


# ---------------------------------------------------------------- limits
def limit(request: Request):
    """Counted per hashed address, kept in memory only. Cloudflare sends the real one along."""
    ip = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "")
    now, visitor = time.time(), hashlib.sha256(ip.encode()).hexdigest()[:12]
    if len(hits) > 5000:
        for key in [k for k, q in hits.items() if not q or now - q[-1] > RATE_WINDOW]:
            del hits[key]
    q = hits[visitor]
    while q and now - q[0] > RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        raise HTTPException(429, "Too many runs. Try again later.")
    q.append(now)


def believable(score, seconds_since_start):
    """Generous limits that every real run stays well inside (see web_waves.py in the game)."""
    minutes = score.time / 60
    return (score.time <= seconds_since_start + 10
            and score.level <= 3 + 8 * minutes
            and score.kills <= 60 + 240 * minutes
            and score.xp <= (200 * score.kills + 1500 * score.level) * (1 + 0.1 * score.level))


# ---------------------------------------------------------------- what the game calls
class Play(BaseModel):
    map: int = Field(ge=0, lt=MAPS)
    player: str = Field(pattern=r"^[0-9a-f]{32}$")
    name: str = Field("", max_length=40)
    season: int = Field(1, ge=1, le=1000)


class Score(BaseModel):
    run: str = Field(max_length=64)
    xp: int = Field(ge=0, le=10**9)
    time: int = Field(ge=0, le=86400)
    kills: int = Field(ge=0, le=10**6)
    level: int = Field(ge=1, le=10**4)


class Name(BaseModel):
    run: str = Field(max_length=64)
    name: str = Field(max_length=40)


class Coop(BaseModel):
    map: int = Field(ge=0, lt=MAPS)
    season: int = Field(1, ge=1, le=1000)
    names: list[str] = Field(min_length=2, max_length=2)
    players: list[str] = Field(min_length=2, max_length=2)
    xp: int = Field(ge=0)
    time: int = Field(ge=0)
    kills: int = Field(ge=0)
    level: int = Field(ge=1)


def board(db, map_index, season):
    """The best run of each player, so one person can't fill the board."""
    return db.execute("""
        SELECT id, name, xp, kills, level, seconds FROM (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY player, name ORDER BY xp DESC, id) AS nth
            FROM runs WHERE map = ? AND season = ? AND xp > 0)
        WHERE nth = 1 ORDER BY xp DESC, id LIMIT ?""", (map_index, season, KEEP)).fetchall()


def coop_board(db, map_index, season):
    """The best game of each pair, whichever of the two opened the room."""
    rows = db.execute("""
        SELECT * FROM (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY MIN(player1, player2), MAX(player1, player2)
                                         ORDER BY xp DESC, id) AS nth
            FROM coop WHERE map = ? AND season = ? AND xp > 0)
        WHERE nth = 1 ORDER BY xp DESC, id LIMIT ?""", (map_index, season, KEEP))
    return [{"names": [r["name1"], r["name2"]], "xp": r["xp"], "kills": r["kills"], "level": r["level"],
             "time": r["seconds"]} for r in rows]


def answer(db, season, run=None):
    """Every map's board, and where `run` is on its own (None if it isn't)."""
    boards = [board(db, i, season) for i in range(MAPS)]
    out = {"maps": [[{"name": r["name"], "xp": r["xp"], "kills": r["kills"], "level": r["level"],
                      "time": r["seconds"]} for r in rows] for rows in boards],
           "coop": [coop_board(db, i, season) for i in range(MAPS)]}
    if run:
        ids = [r["id"] for r in boards[run["map"]]]
        out["place"] = ids.index(run["id"]) + 1 if run["id"] in ids else None
    return out


def find(db, token):
    run = db.execute("SELECT * FROM runs WHERE token = ?", (token,)).fetchone()
    if run is None:
        raise HTTPException(404, "No such run.")
    return run


@api.get("/health")
def health():
    return {"ok": True}


@api.get("/scores")
def scores(response: Response, season: int = 1):
    response.headers["Cache-Control"] = "no-store"
    with store.connect() as db:
        return answer(db, season)


@api.post("/play")
def play(body: Play, request: Request):
    limit(request)
    token, name = secrets.token_urlsafe(18), clean_name(body.name)
    with store.connect() as db:
        db.execute("""INSERT INTO runs (token, player, name, map, started, season)
                      VALUES (?, ?, ?, ?, ?, ?)""",
                   (token, body.player, name, body.map, time.time(), body.season))
    return {"run": token, "name": name}


@api.post("/score")
def score(body: Score, request: Request):
    limit(request)
    now = time.time()
    with store.connect() as db:
        run = find(db, body.run)
        if not believable(body, now - run["started"]):
            raise HTTPException(400, "That score doesn't add up.")
        done = db.execute("""UPDATE runs SET ended = ?, xp = ?, seconds = ?, kills = ?, level = ?
                             WHERE id = ? AND ended IS NULL""",
                          (now, body.xp, body.time, body.kills, body.level, run["id"]))
        if not done.rowcount:
            raise HTTPException(409, "That run already has a score.")
        return answer(db, run["season"], run)


@api.post("/name")
def rename(body: Name, request: Request):
    limit(request)
    with store.connect() as db:
        run = find(db, body.run)
        if run["ended"] and time.time() - run["ended"] > NAME_TIME:
            raise HTTPException(409, "That run is over.")
        new = clean_name(body.name)
        db.execute("UPDATE runs SET name = ? WHERE id = ?", (new, run["id"]))
        return {**answer(db, run["season"], run), "name": new}


@app.post("/coop")                      # not on `api`: see the top of this file
def coop(body: Coop):
    names = [clean_name(name) or "PLAYER %d" % (i + 1) for i, name in enumerate(body.names)]
    with store.connect() as db:
        db.execute("""INSERT INTO coop (map, season, ended, name1, name2, player1, player2,
                                        xp, seconds, kills, level)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                   (body.map, body.season, time.time(), *names, *body.players,
                    body.xp, body.time, body.kills, body.level))
    return {"ok": True}


app.include_router(api)
