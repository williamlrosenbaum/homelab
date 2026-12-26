"""Who played Zombie Defense, and tidying the leaderboard. From the homelab folder:

  docker compose exec zombie-scores python admin.py                 totals, players, last runs
  docker compose exec zombie-scores python admin.py unname 12       take the name off run 12
  docker compose exec zombie-scores python admin.py remove 12       delete run 12 for good
  docker compose exec zombie-scores python admin.py unname-coop 3   take both names off co-op game 3
  docker compose exec zombie-scores python admin.py remove-coop 3   delete co-op game 3 for good
"""
import sys
import time

import store

MAPS = ["Meadow", "Forest", "Wasteland", "Frozen Pass"]


CHANGES = {
    "unname": "UPDATE runs SET name = ''",
    "remove": "DELETE FROM runs",
    "unname-coop": "UPDATE coop SET name1 = 'PLAYER 1', name2 = 'PLAYER 2'",
    "remove-coop": "DELETE FROM coop",
}


def when(stamp):
    return time.strftime("%b %d %H:%M", time.localtime(stamp))


def show(db):
    day = 86400
    print("%-14s %8s %8s %9s" % ("", "players", "runs", "finished"))
    for label, since in (("Last 24 hours", time.time() - day), ("Last 7 days", time.time() - 7 * day),
                         ("All time", 0)):
        print("%-14s %8d %8d %9d" % (label, *db.execute(
            "SELECT COUNT(DISTINCT player), COUNT(*), COUNT(ended) FROM runs WHERE started >= ?",
            (since,)).fetchone()))
    unnamed = db.execute("""SELECT COUNT(*) FROM (SELECT player FROM runs GROUP BY player
                            HAVING MAX(name) = '')""").fetchone()[0]
    print("\nA player is one browser. %d of them never gave a name.\n" % unnamed)

    print("%-11s %5s %9s  %s" % ("NAME", "RUNS", "BEST XP", "LAST PLAYED"))
    for r in db.execute("""SELECT name, COUNT(*) AS runs, MAX(xp) AS best, MAX(started) AS last
                           FROM runs WHERE name != '' GROUP BY name ORDER BY last DESC LIMIT 50"""):
        print("%-11s %5d %9s  %s" % (r["name"], r["runs"], r["best"] or "-", when(r["last"])))

    print("\n%5s  %-12s  %-11s %-11s %8s" % ("RUN", "STARTED", "NAME", "MAP", "XP"))
    for r in db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 25"):
        print("%5d  %-12s  %-11s %-11s %8s" % (
            r["id"], when(r["started"]), r["name"] or "---", MAPS[r["map"]],
            "left" if r["ended"] is None else r["xp"]))

    print("\n%5s  %-12s  %-23s %-11s %8s" % ("CO-OP", "ENDED", "NAMES", "MAP", "XP"))
    for r in db.execute("SELECT * FROM coop ORDER BY id DESC LIMIT 25"):
        print("%5d  %-12s  %-23s %-11s %8d" % (
            r["id"], when(r["ended"]), r["name1"] + " + " + r["name2"], MAPS[r["map"]], r["xp"]))


def main(args):
    with store.connect() as db:
        if not args:
            show(db)
        elif len(args) == 2 and args[0] in CHANGES and args[1].isdigit():
            done = db.execute(CHANGES[args[0]] + " WHERE id = ?", (int(args[1]),)).rowcount
            print("Done." if done else "There is no run %s." % args[1])
        else:
            sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
