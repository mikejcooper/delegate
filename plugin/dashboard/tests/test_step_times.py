"""A step's time comes from its captures when the notes' own time can't be right (memory_build.true_time). No paid calls."""
import datetime as dt
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ["DAY_RECORDER_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mac"))
import memory_build as M  # noqa: E402
import review as R  # noqa: E402

n = 0


def ok(c, what):
    global n
    n += 1
    print(("ok   " if c else "FAIL ") + what)
    if not c:
        sys.exit(1)


def at(h, m, s=0):
    return dt.datetime(2026, 12, 22, h, m, s).timestamp()


ok(M.true_time("15:22:26–22:57", at(15, 22, 26), at(15, 22, 57)) == "15:22:26–15:22:57", "an end in minutes and seconds isn't an evening hour")
ok(M.true_time("13:59–00:27", at(13, 59, 42), at(14, 0, 27)) == "13:59:42–14:00:27", "nor midnight, over the turn of the hour")
ok(M.true_time("13:08–14:13", at(14, 13, 8), at(14, 14, 6)) == "14:13:08–14:14:06", "both ends without their hour")
ok(M.true_time("22:12", at(15, 22, 12), at(15, 22, 12)) == "15:22:12", "one time, from something on the screen")
for t, a, z in (("15:22:10–15:22:40", at(15, 22, 10), at(15, 22, 40)), ("15:20–15:24", at(15, 21), at(15, 23)),
                ("19:49:00–49:10", at(19, 49), at(19, 49, 10)), ("", at(9, 0), at(9, 1))):
    ok(M.true_time(t, a, z) == t, f"kept as written: {t or '(none)'}")

ok(M.true_time("13:33–13:43", at(13, 33, 50), at(13, 33, 50), at(13, 44)) == "13:33–13:43", "a page read with nothing changing lasts until the next capture")
ok(M.true_time("22:26–22:57", at(15, 22, 26), at(15, 22, 57), at(23, 30)) == "15:22:26–15:22:57", "but not a misread time, however long until the next one")

con = sqlite3.connect(":memory:")
con.row_factory = sqlite3.Row
con.execute("create table events (id integer primary key, ts real, kind text, url text, title text, app text, layout text)")
con.execute("create table steps (id integer primary key, first_id int, last_id int, log text)")
con.executemany("insert into events values (?,?,'capture','','','Mail','x')", [(1, at(15, 22, 26)), (2, at(15, 22, 57)), (3, at(15, 23, 5))])
con.execute("insert into steps values (1,1,3,?)", ("#steps v3\n15:22:26–22:57 | Mail | read an email | an order | - | #1-#2\n"
                                                 "15:23:05 | Mail | closed it | - | - | #3\n",))
M.audio_as_steps = lambda *a: []
steps = M.canonical_steps(con, [1, 2, 3])
ok([s[0] for s in steps] == ["15:22:26–15:22:57", "15:23:05"], "the day's steps carry the right times")
b = R._fill({"title": "Email", "steps": steps[:1]})
ok((b["start"], b["end"]) == ("15:22", "15:22"), "and so does the block made from them")
print(f"{n} checks passed")
