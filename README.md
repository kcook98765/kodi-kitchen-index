# Kitchen Index for Kodi

**0.1.0 Alpha** is the first alpha of the `plugin.video.kitchenindex` video
add-on. The exact install ZIP passed isolated Linux Kodi checks on **19.5
Matrix, 20.5 Nexus, 21.3 Omega and 22 Piers RC2**, including library browsing,
playback and a large test library. Earlier automated Omega runs hit an
intermittent crash or a playback-focus timeout; the full rerun, playback
retest and ordinary remote-paced restart check passed. This does not cover
every platform or skin.

Kitchen Index helps you find cooking episodes in your Kodi library by
ingredient or dish. It builds a local index from the titles and plots of TV
shows tagged **Food** or **Cooking**. Open **Browse Index**, choose a letter,
and focus an episode to read its plot. Use **Search** to find episodes by
title, series, plot, or index term.

![Kitchen Home with the recently aired, recently added, and unwatched shelves](plugin.video.kitchenindex/resources/screenshots/kitchen-home.png)

![Lemon matches with the focused episode's plot visible below the list](plugin.video.kitchenindex/resources/screenshots/episode-pane.png)

The screenshots show synthetic libraries.

## Install

- **Kodi repository.** After the add-on is available in `kcook-lab-repo`,
  open **Add-ons → Install from repository** in Kodi, select that repository,
  and install **Kitchen Index** under **Video add-ons**. Check the
  [catalog page](https://kcook98765.github.io/kcook-lab-repo/) for availability.
- **Direct ZIP.** From the [GitHub prerelease](https://github.com/kcook98765/kodi-kitchen-index/releases/tag/v0.1.0),
  download the attached `plugin.video.kitchenindex-0.1.0.zip` and compare its SHA-256 to the
  accompanying checksum. For a local evaluation, build the same ZIP using the
  commands below. In Kodi, open **Add-ons → Install from zip file** and select
  the ZIP. Kodi may ask you to enable **Unknown sources** for ZIP installation.

Launch Kitchen Index from Kodi’s **Video add-ons**. If the index is empty,
check that the episodes are in Kodi’s TV library and their shows have the
**Food** or **Cooking** genre.

## Browse and customize

- Kitchen Home starts with **Recently aired**, **Recently added**, and
  **Unwatched**. Select a card to play it, or select **View all** to open the
  full shelf in Kodi. Use **More → Customize shelves** to choose and reorder
  up to three shelves.
- **Browse Index** shows matching terms and episode counts. Move from a letter
  to a term, then right to the episode pane. Back returns focus to the term.
  **Show empty terms** also exposes terms with zero matches.
- **More → Search options** supports filters for fields, watched status,
  air dates, and season or episode number. Try `S00` for specials or `S02E05`
  for a specific episode.
- **More → Add index term** saves a local term and optional synonyms. From a
  Food or Cooking show’s context menu, **Edit Kitchen Index matches** lets you
  adjust or lock tags for individual episodes.

Kitchen Index opens a saved index while it checks for library changes. Use
**Refresh Food index** after changing titles or plots when the episode count
has stayed the same.

## Privacy and optional imports

Kitchen Index reads Kodi’s local library through Kodi’s JSON-RPC interface and
saves its index, settings, packs and edits in its own add-on profile. Browsing,
indexing, and imports leave library metadata unchanged. Kodi records watched
state as usual when you play an episode.

The built-in vocabulary contains 843 terms and 298 aliases. No seed is
required or included. **More → Index files and packs** offers separate,
explicit imports for local Food seed files, shareable vocabulary and personal
episode links. Keep personal link files private. Hosted Food pack downloads
are disabled in this alpha. See the [pack guide](docs/shareable-packs.md).

## Build and test

From the source root, use Python 3.8 or later. The build and tests use the
standard library.

```sh
python3 -B tools/update_dictionary.py --check
PYTHONPATH=plugin.video.kitchenindex python3 -B -m unittest discover -s tests -v
python3 -B tools/package.py
python3 -B tools/package.py --verify dist/plugin.video.kitchenindex-0.1.0.zip
```

`tools/package.py` writes the install ZIP and its SHA-256 sidecar into `dist/`.
The same allowlisted file bytes produce the same ZIP. To edit the dictionary,
update the [curated sources](docs/public-vocabulary-review.md) and run
`python3 -B tools/update_dictionary.py`. See the [artwork notes](plugin.video.kitchenindex/resources/skins/default/ARTWORK.md)
for the icon source and image provenance.

## License

The add-on code is [MIT licensed](LICENSE). Separate seed packs and personal
library data are not included or covered by that code license.
