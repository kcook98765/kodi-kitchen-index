# Food seeds, shareable vocabulary and personal links

Kitchen Index automatically scans local Food and Cooking shows and matches
episode titles and plots. Local packs are optional and selected in Kodi's
file picker. Each home list and search scopes results to local Food and
Cooking shows.

## Import or export a Food seed

From **More → Index files and packs**, choose **Import Food seed** and select a
`kitchen-index-seed-v1` JSON file. Kitchen Index checks its fields and binds
each entry against the receiver's Food library. An import with conflicting
or duplicate bindings leaves the current seed and index in place. A partial
import keeps earlier records and adds tags to an existing episode when its
public identity agrees. Reimporting identical records makes no profile changes.
An episode pack must contribute at least one newly added or extended record
that binds to the local Food library.

**Export Food seed** lets you choose one Food show, up to 80 episodes and the
tags to share on each episode. Review the chosen tags before exporting. Kodi's
file picker lets you choose a local folder, and Kitchen Index asks for a new
filename. The add-on reports episodes without portable IDs and checks the
remaining episode bindings for conflicts before writing. An existing filename
is kept. Export stays on the selected filesystem.

Food seeds carry selected tags and supported IMDb, TVDB, or TMDB episode IDs.
When a library already has a supported public series ID, the seed can also
carry that series ID, season and episode numbers, and a fingerprint of the
normalized episode title. That fallback tolerates changes in case or
punctuation while rejecting a different title. The add-on verifies bindings
against Kodi's stored provider IDs offline. Export omits Kodi
and Plex IDs, paths, plaintext episode titles, viewing history and locks.

## Hosted Food packs

**More → Index files and packs → Food pack downloads and updates** lets you
browse one pack per matching series. Select one or several, or choose
**Download all matching packs**. Only unique TVDB series matches in local
Food and Cooking shows are offered. A TVDB series match does not mean your
library has every episode in the pack. The count shown describes the pack,
not the number of episodes matched locally.

Browsing fetches only the public catalog from the
[Kitchen Index packs repository](https://github.com/kcook98765/kodi-kitchen-index-packs).
Nothing downloads until you confirm. Matching occurs locally; requests do not
send your library or Kodi IDs. GitHub receives the request for each file you
choose to download. Existing pack revisions are displayed under **Installed
pack revisions**. Use **Check installed packs for updates** to look for newer
revisions. Automatic updates of installed packs are available as a separate
opt-in and are off by default. The local file picker still works offline.

A first download must match an episode in your library. An update to an
installed pack can also add tags for episodes you do not yet have, as long
as that series still has a matching episode. Later scans can pick up those
tags as you add episodes. Revisions do not remove earlier tags.
Bad checksums, conflicting
identities, and rollbacks leave the installed copy intact. A canceled batch
keeps any packs that finished before cancellation.

## Local matches and locks

Open **Edit Kitchen Index matches** from a Food show's context menu and pick
an episode. **Lock matches** preserves the current tags exactly, including
zero tags. The editor marks a locked episode in its heading and shows
**Unlock matches**. Imports, seed changes and rescans leave locked tags in
place. You can still add, remove, replace or clear tags in the editor.
Unlocking applies automatic matches again with the local corrections you
made before or during the lock. These corrections and the lock are stored
in the Kodi add-on profile.

## Local dictionary

Use **More → Add index term** for a term you want Kitchen Index to find across
Food titles and plots. Choose **Done** after entering the term and up to eight
comma-separated synonyms. You can leave synonyms blank. The term may contain
up to 64 characters and each synonym up to 96. Kitchen Index matches case,
accents and punctuation through its usual normalization and rejects duplicate
phrases, including built-in and imported aliases.

The profile's `local-dictionary.json` holds up to 256 entries. It stays in
place across restarts, imports and updates. The earliest successful local
addition keeps ownership of its phrases if a later vocabulary release or
pack overlaps. Imports that claim a saved local term or synonym are rejected.
Episode locks still determine the
visible matches for those episodes. Use **Show empty terms** in the Index to
see local terms with zero matches.

## Shareable vocabulary

A vocabulary pack contains ingredient or dish labels and aliases, not episodes,
providers, media paths, or private library information. Anyone can import it
from **More → Index files and packs → Import shareable vocabulary**. Kitchen
Index keeps previous shared terms and aliases, adds new phrases, and rescans
local Food metadata. An alias can extend a built-in canonical term. Moving a
phrase to another term or claiming a saved local term rejects the whole import
and shows the conflicting phrase. A repeated import leaves the cache intact.

```json
{
  "format": "kitchen-index-vocabulary-v1",
  "terms": {
    "Golden milk": ["turmeric latte", "haldi doodh"],
    "Kabocha": ["Japanese pumpkin"]
  }
}
```

Use independently authored or otherwise licensed terms. The import works
offline.

## Legacy personal episode links

The episode-link format is portable when the receiving library has matching
external IDs. It only adds links for exact IMDb/TVDB/TMDB episode IDs, or a
verified external show ID plus season, episode number, and episode title.
Unmatched or ambiguous local bindings are skipped, including a single link
that resolves to more than one local episode. Partial legacy imports also
keep earlier records and merge tags for matching public identities. These
files can contain personal tags and episode details, so keep them private.

Manual edits remain local and take precedence on the episode they are bound
to. Pack imports and searches do not change Kodi's library database, watched
state, or media files.

## Local import entry point

`ProfileIndex.import_bytes(kind, payload, cancelled)` is the entry used by
the picker. It accepts bytes for `seed`, `personal` or `vocabulary`. It
validates the incoming data and the merged pack, builds the candidate index
through the supplied Kodi read callback, then commits the profile pack.
It returns the active dictionary, episode packs and index after commit, or
`None` for a repeat. Pack selection, transport and version tracking are
outside this entry point.
