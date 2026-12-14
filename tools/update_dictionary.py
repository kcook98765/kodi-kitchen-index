"""Apply authored term additions to the bundled dictionary, without network access."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VOCAB = ROOT / "plugin.video.kitchenindex" / "resources" / "terms.json"
EXPANSION = ROOT / "data" / "curated-expansion.txt"


def expand(existing, rows):
    for row in rows:
        if row.startswith("#") or not row.strip():
            continue
        for entry in row.split(";"):
            name, *aliases = [x.strip() for x in entry.split("|")]
            if not name or any(not alias for alias in aliases):
                raise ValueError("Blank name or alias")
            prior = existing.setdefault(name, [])
            for alias in aliases:
                if alias not in prior:
                    prior.append(alias)
    return dict(sorted(existing.items(), key=lambda x: x[0].casefold()))


if __name__ == "__main__":
    prior = json.loads(VOCAB.read_text(encoding="utf-8"))
    expanded = expand(prior, EXPANSION.read_text(encoding="utf-8").splitlines())
    VOCAB.write_text(json.dumps(expanded, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(expanded)} canonical terms; {sum(map(len, expanded.values()))} aliases")
