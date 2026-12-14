"""Offline scale check for matching and shelf ranking; no Kodi or network."""
import argparse
import json
from pathlib import Path
import resource
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin.video.kitchenindex"))
from explore import DEFAULT_SHELVES, discover, preview_shelves  # noqa: E402
from kitchen import Dictionary  # noqa: E402
from profile_index import INDEX, ProfileIndex  # noqa: E402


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
                key, rows = "tvshows", [{"tvshowid": 1, "genre": ["Food"], "title": "Synthetic series",
                                        "episode": args.episodes}]
            else:
                assert method == "VideoLibrary.GetEpisodes" and params["tvshowid"] == 1
                key = "episodes"
                rows = [{"tvshowid": 1, "episodeid": i+1,
                         "title": f"Test title {i}", "playcount": i % 2, "firstaired": "2025-01-01",
                         "dateadded": "2025-01-02",
                         "plot": f"Synthetic ingredient {i%args.terms:05}. " +
                                 "A representative generated programme description. " * 6}
                        for i in range(start, end)]
            return {key: rows, "limits": {"start": start, "end": end, "total": total}}

        start = time.perf_counter()
        cpu = time.process_time()
        dictionary = Dictionary(path)
        trie_ms = round((time.perf_counter() - start) * 1000)
        store = ProfileIndex(d, path, call, dictionary)
        scan_start = time.perf_counter()
        _, _, result = store.refresh(lambda: False, mode="missing")
        index_path = Path(d) / INDEX
        scan_ms = round((time.perf_counter() - scan_start) * 1000)
        warm_start = time.perf_counter()
        _, _, warm = store.snapshot()
        warm_ms = round((time.perf_counter() - warm_start) * 1000)
        assert warm == result
        check_start = time.perf_counter()
        assert store.refresh(lambda: False, mode="check") is None
        check_ms = round((time.perf_counter() - check_start) * 1000)
        search_start = time.perf_counter()
        hits, read = discover(call, "search", "synthetic ingredient 00000", index=warm,
                              watch="new", period="2025", sort="aired")
        search_ms = round((time.perf_counter() - search_start) * 1000)
        assert hits == [i + 1 for i in range(0, args.episodes, args.terms) if i % 2 == 0]
        assert read == args.episodes
        assert sum(map(len, result.values())) == args.episodes
        home_start = time.perf_counter()
        home = preview_shelves(call, DEFAULT_SHELVES, 6, lambda: False)
        home_ms = round((time.perf_counter() - home_start) * 1000)
        assert home["aired"] == home["added"] == list(range(1, min(args.episodes, 6) + 1))
        assert home["unwatched"] == list(range(1, min(args.episodes, 11) + 1, 2))
        print(json.dumps({
            "synthetic_terms": args.terms, "synthetic_episodes": args.episodes,
            "trie_load_ms": trie_ms,
            "scan_and_save_ms": scan_ms,
            "warm_index_read_ms": warm_ms,
            "warm_freshness_check_ms": check_ms,
            "hybrid_filtered_search_ms": search_ms,
            "hybrid_filtered_results": len(hits),
            "three_shelf_preview_ranking_ms": home_ms,
            "total_cpu_ms": round((time.process_time()-cpu)*1000),
            "peak_process_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "index_bytes": index_path.stat().st_size,
        }, indent=2))


if __name__ == "__main__":
    main()
