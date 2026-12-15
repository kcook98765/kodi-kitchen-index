# Kitchen Index for Kodi

**0.1.3 Alpha** adds customizable poster shelves to Kitchen Home, makes
Back and Food packs easier to reach, and gives the Index a full-window
illustration with translucent shading. It targets **19.5 Matrix,
20.5 Nexus, 21.3 Omega and 22 Piers RC2**. See the release notes for the
platforms and workflows tested.

Kitchen Index is a cookbook-style index for the cooking shows already in
your Kodi library. Pick an ingredient or dish, such as **Lemon** or
**Chicken pot pie**, to find episodes that mention or feature it. The index
takes you to the matching episodes in your library; it does not add videos
or recipes. Kodi shows must have the **Food** or **Cooking** genre.

**No built-in telemetry.** Scanning and matching happen on your device,
and you can use the index without contacting GitHub. Series packs are
optional and under your control: browse when you want, confirm the packs
you want to import, and opt in separately if you want installed packs
updated automatically.

## Three ways to build your index

1. **Start with the built-in scan.** Open Kitchen Index and it scans episode
   titles and plots on your device using its built-in list of 843 ingredients
   and dishes, plus 298 aliases. No setup, download, or seed pack is
   required. The results depend on the metadata in your library.
2. **Add optional series seed packs.** A seed pack links specific episodes
   to ingredients and dishes, so it can find matches even when Kodi’s plot
   leaves them out. Open **More → Food packs** to browse [hosted series packs](https://github.com/kcook98765/kodi-kitchen-index-packs)
   that match TVDB series IDs in your Kodi library. Choose one, several, or
   **Download all matching packs**. Nothing downloads at startup by default;
   automatic updates for installed packs are opt-in. To use a JSON pack
   you already have, choose **More → Import and export → Import Food seed**.
3. **Edit your own matches and share a pack.** Use **More → Add index term**
   to add an ingredient or dish and optional synonyms. Open **Edit Kitchen
   Index matches** from a Food or Cooking show’s context menu to add, remove,
   replace, or lock tags for an episode. Use **More → Import and export →
   Export Food seed** to select a show, episodes, and the tags you want to
   share. Others can import the JSON file against their own libraries. It
   uses public episode or series identifiers, not local Kodi IDs, file
   paths, or viewing history. The add-on saves the file locally; you choose
   whether and where to share it.

Use any combination of the three. Imports add matches without removing
earlier ones or changing locked episodes. See the
[pack guide](docs/shareable-packs.md) for matching requirements, offline
imports, and what gets exported.

## Screenshots

Captured on Kodi 19.5 for Windows using a real Food and Cooking library.

![Kitchen Home showing the Browse Index button and shelves with cooking episodes](docs/screenshots/kitchen-home-real.png)

![With L selected, the term list shows 30 terms and 202 matches for Lamb; the selected episode and its plot are visible on the right](docs/screenshots/episode-pane-real.png)

## Walkthrough

[Watch the 94-second Kitchen Index walkthrough on YouTube](https://youtu.be/6j_-_7Hbg24).
See how to pick a letter and an ingredient, scroll the matching episodes and
read their plots, and browse optional series packs without installing one.

## Install

- **Kodi repository.** With `kcook-lab-repo` installed, open **Add-ons → Install from repository** in Kodi, select that repository,
  and install **Kitchen Index** under **Video add-ons**. Check the
  [catalog page](https://kcook98765.github.io/kcook-lab-repo/) for availability.
- **Direct ZIP.** From the [GitHub prerelease](https://github.com/kcook98765/kodi-kitchen-index/releases),
  download the attached `plugin.video.kitchenindex-<version>.zip` and compare its SHA-256 to the
  accompanying checksum. For a local evaluation, build the same ZIP using the
  commands below. In Kodi, open **Add-ons → Install from zip file** and select
  the ZIP. Kodi may ask you to enable **Unknown sources** for ZIP installation.

Launch Kitchen Index from Kodi’s **Video add-ons**. If the index is empty,
check that the episodes are in Kodi’s TV library and their shows have the
**Food** or **Cooking** genre.

## Browse and customize

- Kitchen Home starts with **Recently aired**, **Recently added**, and
  **Unwatched**. Press Down to bring a lower shelf into view. Cards show the
  portrait artwork Kodi has for the episode, season or series, plus the series,
  episode title and episode number when available. Select a card to play it,
  or select **View all** to open the full shelf in Kodi. Use **More → Customize
  shelves** to choose and reorder up to three shelves.
- **Browse Index** opens with matching terms and episode counts. Pause on a
  letter for one second to preview its terms, or press Select to enter the
  letter immediately. Press Right to preview episodes in place or OK to open
  the full Kodi results. Back from the preview restores focus to the term.
  The plot highlights the selected term and configured
  variants. **Show empty terms** also exposes terms with zero matches.
- **More → Search options** supports filters for fields, watched status,
  air dates, and season or episode number. Try `S00` for specials or `S02E05`
  for a specific episode.

Kitchen Index uses native Kodi list controls and artwork loading. Home loads
up to five episode cards per shelf in the background. On standard local Kodi
libraries, a short-lived cache of the ranked episode IDs avoids scanning the
same library on immediate reopen. Episode details are read from Kodi, not
stored in this cache. With a custom database setup, previews are loaded from
Kodi without reusing the local ranking cache.

Kitchen Index opens a saved index while it checks for library changes. Use
**Refresh Food index** after changing titles or plots when the episode count
has stayed the same.

## Privacy

Kitchen Index reads Kodi’s local library through Kodi’s JSON-RPC interface and
saves its index, settings, packs and edits in its own add-on profile. Browsing,
indexing, and imports leave library metadata unchanged. Kodi records watched
state as usual when you play an episode.

Browsing the hosted catalog contacts GitHub, and downloading a pack
requests its public file. Your library is matched on your device and is
not uploaded. Keep legacy personal episode-link files private.

## Build and test

From the source root, use Python 3.8 or later. The build and tests use the
standard library.

```sh
python3 -B tools/update_dictionary.py --check
PYTHONPATH=plugin.video.kitchenindex python3 -B -m unittest discover -s tests -v
python3 -B tools/package.py
python3 -B tools/package.py --verify dist/plugin.video.kitchenindex-0.1.3.zip
```

`tools/package.py` writes the install ZIP and its SHA-256 sidecar into `dist/`.
The same allowlisted file bytes produce the same ZIP. To edit the dictionary,
update the [curated sources](docs/public-vocabulary-review.md) and run
`python3 -B tools/update_dictionary.py`. See the [artwork notes](plugin.video.kitchenindex/resources/skins/default/ARTWORK.md)
for the icon source and image provenance.

## License

The add-on code is [MIT licensed](LICENSE). Separate seed packs and personal
library data are not included or covered by that code license.
