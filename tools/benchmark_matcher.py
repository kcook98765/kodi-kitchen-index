"""Offline scale check for matching only; no Kodi, private metadata or network."""
import argparse
import json
from pathlib import Path
import resource
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin.video.kitchenindex"))
from kitchen import Dictionary, scan, save_index  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terms", type=int, default=25000)
    parser.add_argument("--episodes", type=int, default=50000)
    args = parser.parse_args()
    if not 1 <= args.terms <= 50000 or not 1 <= args.episodes <= 60000:
        parser.error("Use 1 to 50,000 terms and 1 to 60,000 episodes.")
    labels = {f"Synthetic ingredient {i:05}": [] for i in range(args.terms)}
    with tempfile.TemporaryDirectory(prefix="kitchen-bench-") as d:
        path = Path(d) / "terms.json"
        path.write_text(json.dumps(labels), encoding="utf-8")

        def call(method, limits, **params):
            is_show = method == "VideoLibrary.GetTVShows"
            total = 1 if is_show else args.episodes
            start, end = limits["start"], min(total, limits["end"])
            if is_show:
                key, rows = "tvshows", [{"tvshowid": 1, "genre": ["Food"]}]
            else:
                assert method == "VideoLibrary.GetEpisodes" and params["tvshowid"] == 1
                key = "episodes"
                rows = [{"tvshowid": 1, "episodeid": i+1,
                         "title": f"Test title {i}",
                         "plot": f"Synthetic ingredient {i%args.terms:05}. " +
                                 "A representative generated programme description. " * 6}
                        for i in range(start, end)]
            return {key: rows, "limits": {"start": start, "end": end, "total": total}}

        start = time.perf_counter()
        cpu = time.process_time()
        dictionary = Dictionary(path)
        trie_ms = round((time.perf_counter() - start) * 1000)
        scan_start = time.perf_counter()
        result = scan(call, dictionary)
        save_index(Path(d)/"index.json", dictionary, result)
        assert sum(map(len, result.values())) == args.episodes
        print(json.dumps({
            "synthetic_terms": args.terms, "synthetic_episodes": args.episodes,
            "trie_load_ms": trie_ms,
            "scan_and_save_ms": round((time.perf_counter()-scan_start)*1000),
            "total_cpu_ms": round((time.process_time()-cpu)*1000),
            "peak_process_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "index_bytes": (Path(d)/"index.json").stat().st_size,
        }, indent=2))


if __name__ == "__main__":
    main()
