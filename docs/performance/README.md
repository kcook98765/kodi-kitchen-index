# Kitchen Index performance: first MS-A2 scale check

Disposable Kodi 21.3, Linux software-rendered GUI, network disabled, two CPU
cores of container quota and a 2 GiB limit. Only generated TV shows, episode
titles and plots were used. No media was played. Each native lane reports one
run with the same seeded metadata before and after the optimization, not a
percentile or a claim about Shield performance.

Wall time includes the local Kodi JSON-RPC call and the plugin work; it is not
time to visually render pixels. RSS is the whole Kodi process, sampled every
25 ms; the scan delta is sampled peak minus RSS just before that call. CPU
time can exceed wall time because Kodi uses multiple threads. The cached
index stores IDs, not artwork, media paths, or episode plot text.

| Total / Food episodes | Full scan | Scan CPU | Peak Kodi RSS (scan increase) | Warm index | First 80, before → after | Index |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2,500 / 2,000 | 0.83 s | 1.56 s | 266 MiB (+27 MiB) | 167 ms | 7.58 s → 0.22 s | 27 KiB |
| 25,000 / 20,000 | 1.77 s | 2.36 s | 304 MiB (+42 MiB) | 130 ms | 6.96 s → 0.23 s | 326 KiB |
| 60,000 / 50,000 | 3.44 s | 4.00 s | 329 MiB (+38 MiB) | 146 ms | 7.90 s → 0.24 s | 863 KiB |

The baseline paid a large delay to open the first page even in the small
library. Batched, read-only Kodi detail lookups and offscreen ListItems removed
most of that delay without reducing the page size. The 60,000-episode run
still blocked the caller for about 3.4 s during a manual cold scan. The cache
keeps ordinary reopen fast, but background refresh and Shield qualification
are open. The native fixture hit 33 of the 583 bundled terms, so this is not
a worst-case index density.

The separate offline `tools/benchmark_matcher.py` check used invented terms
and 50,000 episodes. At 25,000 generated terms it peaked at roughly 52 MiB
RSS for the standalone Python process; at 50,000 terms it reached roughly
84 MiB. Those are not Kodi RSS figures. These artificial labels never enter
the bundled dictionary or a user's index.

The native runner scripts live in `tools/native_scale`. They require a
disposable Kodi 21.3 database containing the small eight-episode synthetic
fixture as a seed; the generator refuses other starting counts and a
non-temporary output location. They are not commands for a user library.
Raw results are in `ms-a2-synthetic-results.json`.

## What to watch on the next run

Use the same workload and report wall time, CPU, process RSS and saved index
size each time. On this MS-A2 fixture, investigate if the 50,000-Food-episode
scan exceeds 5 s, warm reopen exceeds 300 ms, the first result page exceeds
500 ms, or the scan increases Kodi RSS by more than 75 MiB. These are
regression flags for this host, not promises for lower-power devices. The
fixture only covers automatic matching and no playback, and the Kodi RPC
time does not measure on-screen frame pacing.

The 60,000-episode repeat with manual matches and the empty-terms toggle installed (no manual edits, toggle off) took 3.50 s to scan, 185 ms to reopen and 278 ms for the first page. Kodi's sampled RSS increased by about 40 MiB during the scan; the index was unchanged at 883,242 bytes. The native feature check separately saved a custom match, confirmed it survived a scan, restored the automatic matches and verified the library did not change.
