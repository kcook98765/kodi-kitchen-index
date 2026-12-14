"""Synthetic disposable-profile scale fixture; never target an existing library."""
from pathlib import Path
import sqlite3
import sys
import random

test = Path(sys.argv[1]).resolve()
assert test.parent.name.startswith("kitchen-scale.") and test.parent.parent == Path("/tmp")
food, other = (int(x) for x in sys.argv[2:4])
db = test / "home/.kodi/userdata/Database/MyVideos131.db"
assert db.is_file()
titles = ["Lemon chicken", "Chana masala", "Apple pie", "Ropa vieja", "Miso soup",
          "Gingerbread cookies", "Grilled salmon", "Pecan pie", "Risotto", "Chicken pot pie",
          "Black bean soup", "Sea bass", "Beef Wellington", "Coconut curry",
          "A plain market report", "Hamburger trends"]
extras = ["lemon and garbanzo beans", "bay leaves and black pepper", "fennel and orange zest",
          "red onion and cilantro", "ginger, sesame oil and mirin", "asparagus and tarragon"]
with sqlite3.connect(db) as con:
    assert con.execute("select count(*) from episode").fetchone()[0] == 8
    for table in ("episode","tvshow","seasons","files","tvshowlinkpath","genre_link"):
        con.execute("delete from " + table)
    rng = random.Random(942)
    def add(count, genre):
        gid = con.execute("select genre_id from genre where name=?", (genre,)).fetchone()[0]
        for offset in range(0, count, 125):
            name = f"Fixture {genre} series {offset//125:03}"
            path = f"/test/media/{genre.lower()}{offset//125:03}/"
            pid = con.execute("insert into path (strPath) values (?)", (path,)).lastrowid
            sid = con.execute("insert into tvshow (c00,c01,c05,c08) values (?,?,?,?)",
                              (name,"Generated performance sample","2025-01-01",genre)).lastrowid
            con.execute("insert into tvshowlinkpath values (?,?)",(sid,pid))
            con.execute("insert into genre_link values (?,?,'tvshow')",(gid,sid))
            season = con.execute("insert into seasons (idShow,season,name) values (?,1,?)",
                                 (sid, "Season 1")).lastrowid
            for j in range(1, min(125,count-offset)+1):
                t = rng.choice(titles)
                detail = rng.choice(extras)
                filler = "Hosts visit a local market before returning to the studio and sharing practical tips. The programme includes a guest interview and highlights from earlier episodes. "
                plot = f"{filler}This week features {t} with {detail}. {filler}" if j%4 else filler
                # The files are intentionally not opened by this metadata benchmark.
                file = f"e{j:03}.mp4"
                fid = con.execute("insert into files (idPath,strFilename) values (?,?)",(pid,file)).lastrowid
                con.execute("insert into episode (idFile,c00,c01,c05,c12,c13,c18,idShow,idSeason) values (?,?,?,?,?,?,?,?,?)",
                            (fid,t,plot,"2025-01-01",1,j,path+file,sid,season))
    add(food, "Food")
    add(other, "Travel")
    assert con.execute("select count(*) from episode_view").fetchone()[0] == food+other
