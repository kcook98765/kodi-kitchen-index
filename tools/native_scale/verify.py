"""Measure Kodi RSS and CPU for normal plugin entry points, no live data."""
import json
import os
from pathlib import Path
import socket
from threading import Event, Thread
import time

ROOT=Path("/test")
BASE="plugin://plugin.video.kitchenindex/"
READY=ROOT/"home/.kodi/userdata/addon_data/plugin.video.kitchenindex/index.json"

def rpc(method, **params):
    request={"jsonrpc":"2.0","id":1,"method":method,"params":params}
    with socket.create_connection(("127.0.0.1",9090),50) as conn:
        conn.sendall(json.dumps(request).encode())
        raw=b""
        while True:
            data=conn.recv(65536)
            if not data: raise OSError("Empty RPC response")
            raw+=data
            try: result=json.loads(raw); break
            except ValueError: pass
    if "error" in result: raise AssertionError((method,result["error"]))
    return result["result"]

def wait(fn, n=30):
    stop=time.monotonic()+n
    while time.monotonic()<stop:
        try:
            if v:=fn(): return v
        except OSError: pass
        time.sleep(.1)
    raise AssertionError("Timed out")

def kodi_proc():
    for p in Path("/proc").iterdir():
        try:
            if p.name.isdecimal() and (p/"comm").read_text().strip()=="kodi.bin":return p
        except OSError:pass

def proc_metrics():
    stat=(pid/"stat").read_text().rsplit(")",1)[1].split()
    cpu=(int(stat[11])+int(stat[12]))/os.sysconf("SC_CLK_TCK")
    rss=next(int(line.split()[1]) for line in (pid/"status").read_text().splitlines()
             if line.startswith("VmRSS:"))
    return cpu,rss

def folder(params):
    return rpc("Files.GetDirectory",directory=BASE+params,media="video",properties=["title"])

def measure(call):
    c0,r0=proc_metrics()
    peak=[r0]
    done=Event()
    def sample():
        while not done.is_set():
            peak[0]=max(peak[0],proc_metrics()[1])
            done.wait(.025)
    worker=Thread(target=sample,daemon=True)
    t0=time.perf_counter()
    worker.start()
    try: result=call()
    finally:
        elapsed=time.perf_counter()-t0
        done.set()
        worker.join()
    c1,r1=proc_metrics()
    return result,{"wall_ms":round(elapsed*1000),"cpu_ms":round((c1-c0)*1000),
                   "rss_before_kib":r0,"rss_after_kib":r1,"peak_rss_kib":max(peak[0],r1)}

print("runtime",wait(lambda:rpc("Application.GetProperties",properties=["version"])),flush=True)
assert rpc("Addons.SetAddonEnabled",addonid="plugin.video.kitchenindex",enabled=True)=="OK"
pid=wait(kodi_proc)
count=rpc("VideoLibrary.GetEpisodes",limits={"start":0,"end":1})["limits"]["total"]
assert not READY.exists()
_,scan=measure(lambda:folder("?view=scan"))
index=json.loads(READY.read_text())["index"]
assert "Lemon" in index and "Ham" not in index
_,warm=measure(lambda:folder("?view=index"))
listing,first=measure(lambda:folder("?view=term&value=Lemon&page=0"))
rows=listing["files"]
assert len(rows)==81 and any(row["label"]=="More episodes" for row in rows),len(rows)
rec={"episodes_total":count,"episodes_food":int((ROOT/"food-count").read_text()),
     "matching_terms":len(index),"lemon_matches":len(index["Lemon"]),"index_bytes":READY.stat().st_size,
     "cold_scan":scan,"warm_index":warm,"first_80_results":first}
print(json.dumps(rec,indent=2),flush=True)
(ROOT/"metrics.json").write_text(json.dumps(rec,indent=2)+"\n")
