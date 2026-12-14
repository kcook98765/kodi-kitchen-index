"""Generate the bundled dictionary from reviewed, local vocabulary sources."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
VOCAB = ROOT / "plugin.video.kitchenindex" / "resources" / "terms.json"
BASE = ROOT / "data" / "base-terms.json"
EXPANSION = ROOT / "data" / "curated-expansion.txt"
PUBLIC_TERMS = ROOT / "data" / "public-vocabulary-v1.7.txt"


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


def generate():
    sys.path.insert(0, str(VOCAB.parents[1]))
    from kitchen import words
    from vocabulary import validate_name

    terms = expand(json.loads(BASE.read_text(encoding="utf-8")), EXPANSION.read_text(encoding="utf-8").splitlines())
    owners = {words(phrase): label for label, aliases in terms.items() for phrase in (label, *aliases)}
    reviewed = PUBLIC_TERMS.read_text(encoding="utf-8").splitlines()
    for row in reviewed:
        if not row.strip() or row.startswith("#"):
            continue
        label, *aliases = [validate_name(phrase) for phrase in row.split("|")]
        key = words(label)
        if key in owners and owners[key] != label:
            raise ValueError(f"Use the existing label {owners[key]} instead of {label}")
        owners[key] = label
        for alias in aliases:
            key = words(alias)
            if key in owners:
                raise ValueError(f"{alias} is already represented by {owners[key]}")
            owners[key] = label
    return expand(terms, reviewed)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check the tracked JSON without modifying it")
    args = parser.parse_args()
    expanded = generate()
    payload = json.dumps(expanded, ensure_ascii=False, indent=2) + "\n"
    if args.check:
        if VOCAB.read_bytes() != payload.encode("utf-8"):
            raise SystemExit("Bundled dictionary differs from the curated sources.")
    else:
        VOCAB.write_bytes(payload.encode("utf-8"))
    print(f"{len(expanded)} canonical terms, {sum(map(len, expanded.values()))} aliases")
