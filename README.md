# Kitchen Index for Kodi

Find cooking episodes in your Kodi library by ingredient or recipe name. Select
**Lemon · 12**, for example, to see the 12 matching episodes in Kodi's native
episode list.

**Status:** Private 0.0.1 prototype, verified in disposable Kodi 21.3. Not published to any Kodi repository.

## How it should work

1. Scan existing TV episodes from shows in the **Food** genre, using metadata
   Kodi already has, such as episode titles and plots. Read the show genre
   when Kodi does not report an episode genre.
2. Match a broad dictionary of ingredients and recipe names. Keep aliases
   together (for example, *garbanzo bean* and *chickpea*) and count each
   episode only once per term. Prefer whole terms and phrases over a loose
   substring, so *ham* does not match *hamburger*.
3. Show only terms that match the library, with their episode counts. The
   alphabet strip skips letters with no results and should be easy to use
   with a remote. Back from the episode list returns to the selected term.
4. Open matches as a native Kodi episode listing. Keep normal episode
   artwork, information, and playback behavior where Kodi supports it.
   Selecting a term browses the list; it does not start playback.

## First testable build

Use a small synthetic Food library and a starter dictionary to prove the
complete path: scan, browse, select, and return. Include titles and plots
with aliases, punctuation, ambiguous terms, duplicate hits, missing metadata,
and a non-Food show that should not appear. Verify on disposable Kodi on
MS-A2 before growing the dictionary or qualifying additional Kodi versions.

Use Kodi's documented library queries rather than reading or writing its
database directly. Store the index in the add-on's own data directory.
A refresh updates that index, not Kodi's episode metadata, watched status,
or media files. Plan a manual refresh first; add incremental background
updates only after measuring scan time against a larger library.

## Dictionary

Keep the dictionary separate from the matching code. Start with original
test terms. Before bundling a large dataset, choose a maintainable source
or build one, record its provenance and license, and test it for false
matches. The add-on indexes names and terms; it does not need to bundle
recipe instructions or send library metadata to an external service.

## Manual matches and empty terms

On a **Food** show in Kodi's TV-show library, open its context menu and select
**Edit Kitchen Index matches**. Choose an episode, then add a known or custom
term, remove a match, replace or clear its automatic matches, or restore
automatic matching. The edits persist across index refreshes, in Kitchen
Index's own profile. The add-on rechecks the episode identity and show genre
before saving; it does not edit Kodi library metadata or watched state.

**Show terms without matches**, near the top of the index, includes
dictionary terms with a count of 0 and adds their letters to the alphabet
strip. The default is off. Turning it back off returns to a result-only index.

The bundled vocabulary contains **583 curated terms and 206 aliases**. It
contains no recipe instructions or automatically scraped text. The original
additions are in `data/curated-expansion.txt`; run
`python3 tools/update_dictionary.py` after adding terms. Generated test
labels are never added to the bundled dictionary.

[MS-A2 performance results and benchmark scope](docs/performance/README.md).

## Prototype checks

Run the pure Python suite from the project root:

```sh
PYTHONPATH=plugin.video.kitchenindex python3 -B -m unittest discover -s tests -v
```

A network-isolated Kodi 21.3 profile on MS-A2 used two synthetic Food shows
and one Travel show (eight episodes). The scan counted three Lemon episodes
and one Chickpea episode despite repeated aliases. The Travel episode stayed
out, and hamburger did not match Ham. Remote navigation moved through the
horizontal strip to L, then opened three results in Kodi's native episode
view. Back restored focus to Lemon. Readback showed the same episode metadata
and watched state before and after browsing.

The native test verified a custom match survived refresh, the empty-terms
toggle was off by default and could show zero-count terms, and plot and
watched state stayed unchanged. A much broader sourced vocabulary,
incremental refresh, Shield and other Kodi versions remain unqualified.

## Optional personal episode links

The private 0.0.2 test build can import a separate `kitchen-index-personal-v1`
JSON pack via **Import personal episode links**. Keep personal packs out of
the Git repository and add-on ZIP. The add-on never connects to Plex or sends
metadata to a model. The import reads the current Kodi library, validates
episode identities, and writes only the Kitchen Index profile.

The pack uses IMDb, TVDB or TMDB episode IDs where available. The fallback
requires a matching external *series* ID, season and episode numbers, and
the same normalized episode title. Conflicting or duplicate bindings are
rejected; Plex rating keys and Kodi database IDs are not portable identifiers.
Manual exclusions or replacements continue to override imported matches.

Verified in disposable Kodi 21.3 with synthetic IDs: IMDb episode match,
TVDB series/season/episode fallback, rejection of an altered title, and no
library metadata change. This does not establish match coverage on Shield.
