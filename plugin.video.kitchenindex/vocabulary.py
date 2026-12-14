"""Shareable food vocabulary, deliberately separate from episode links."""
import json
import re
import unicodedata
from pathlib import Path

FORMAT = "kitchen-index-vocabulary-v1"
PACK_FILENAME = "vocabulary-pack.json"
MAX_BYTES = 512 * 1024
MAX_TERMS = 12000
MAX_ALIASES = 24
MAX_NAME = 96
_PUNCT = frozenset(" -.,&'’()‐‑–")


def _key(text):
    # Use the same normalization as the actual episode matcher.
    from kitchen import words
    return words(text)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate vocabulary JSON key")
        result[key] = value
    return result


def validate_name(value):
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_NAME:
        raise ValueError("Invalid vocabulary name length")
    if any(not (c in _PUNCT or unicodedata.category(c)[0] in "LMN") for c in value):
        raise ValueError("Invalid characters in vocabulary name")
    value = " ".join(unicodedata.normalize("NFC", value).split())
    if (not _key(value) or not any(c.isalpha() for c in value)
            or re.fullmatch(r"tt[0-9]+", value, re.IGNORECASE)
            or re.search(r"\w\.[a-z]{2,}\b", value, re.IGNORECASE)):
        raise ValueError("Expected a food term or alias, not an ID or URL")
    return value


def parse_vocabulary(payload):
    """Validate UTF-8 JSON bytes; return {canonical name: [alias, ...]}."""
    if not isinstance(payload, bytes) or not 1 <= len(payload) <= MAX_BYTES:
        raise ValueError("Vocabulary pack is empty or exceeds the byte limit")
    try:
        raw = json.loads(payload.decode("utf-8"), object_pairs_hook=_pairs)
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("Invalid vocabulary JSON") from exc
    if not isinstance(raw, dict) or set(raw) != {"format", "terms"} or raw["format"] != FORMAT:
        raise ValueError("Unsupported vocabulary pack format")
    terms = raw["terms"]
    if not isinstance(terms, dict) or len(terms) > MAX_TERMS:
        raise ValueError("Invalid vocabulary term count")
    result, owners, validated = {}, {}, []
    for label, aliases in terms.items():
        label = validate_name(label)
        key = _key(label)
        if not isinstance(aliases, list) or len(aliases) > MAX_ALIASES:
            raise ValueError("Invalid vocabulary alias list")
        owner = owners.setdefault(key, label)
        result.setdefault(owner, [])
        validated.append((owner, aliases))
    for owner, aliases in validated:
        for alias in aliases:
            alias = validate_name(alias)
            key = _key(alias)
            if key not in owners:
                if len(result[owner]) >= MAX_ALIASES:
                    raise ValueError("Vocabulary aliases exceed the per-term limit")
                owners[key] = owner
                result[owner].append(alias)
            elif owners[key] != owner:
                raise ValueError("Vocabulary alias maps to multiple terms")
    return result


def read_vocabulary(profile, filename=PACK_FILENAME):
    """Read a profile vocabulary file, or return {} when absent."""
    try:
        with (Path(profile) / filename).open("rb") as handle:
            return parse_vocabulary(handle.read(MAX_BYTES + 1))
    except FileNotFoundError:
        return {}


def merge_vocabulary(base, additions):
    """Built-in ownership wins; imports cannot add cross-term ambiguity.

    A canonical case variant can augment the built-in term, but an imported
    canonical that collides with a built-in alias is skipped, not reparented.
    """
    result = {label: list(aliases) for label, aliases in base.items()}
    owners = {}
    for label, aliases in result.items():
        for phrase in (label, *aliases):
            owners.setdefault(_key(phrase), set()).add(label)
    selected = []
    for label, aliases in additions.items():
        key = _key(label)
        if key in owners:
            candidates = owners[key]
            if len(candidates) != 1:
                continue
            existing = next(iter(candidates))
            if _key(existing) != key:
                continue
            label = existing
        else:
            result[label] = []
            owners[key] = {label}
        selected.append((label, aliases))
    for label, aliases in selected:
        for alias in aliases:
            key = _key(alias)
            if key not in owners:
                result[label].append(alias)
                owners[key] = {label}
    return result


def apply_local_terms(base, local):
    """Retain local phrase ownership when a later pack or release overlaps."""
    if not local:
        return base
    claims = {_key(phrase): label for label, aliases in local.items() for phrase in (label, *aliases)}
    result = {label: list(aliases) for label, aliases in local.items()}
    for label, aliases in base.items():
        key = _key(label)
        owner = claims.get(key)
        if owner is None or _key(owner) == key:
            result.setdefault(owner or label, []).extend(alias for alias in aliases if _key(alias) not in claims)
    return result


def merge_shared(base, previous, local, incoming):
    """Add shared phrases after checking the owners of every new claim."""
    merged = {name: list(aliases) for name, aliases in previous.items()}
    saved_names = {_key(name): name for name in previous}
    base_names = {_key(name): name for name in base}
    owners = {}
    for terms in (base, previous, local):
        for name, aliases in terms.items():
            for phrase in (name, *aliases):
                owners.setdefault(_key(phrase), set()).add(name)
    local_keys = {_key(phrase) for name, aliases in local.items() for phrase in (name, *aliases)}

    for name, aliases in incoming.items():
        key = _key(name)
        saved = saved_names.get(key)
        known = {_key(alias) for alias in previous.get(saved, ())}
        additions = [alias for alias in aliases if _key(alias) not in known]
        if saved is not None and not additions:
            continue
        name = saved or base_names.get(key, name)
        destination = merged.setdefault(name, [])
        for phrase in (name, *additions):
            token = _key(phrase)
            claims = owners.get(token, set())
            if token in local_keys or any(_key(owner) != key for owner in claims):
                owner = ", ".join(sorted(claims, key=str.casefold))
                raise ValueError(f'“{phrase}” is already used by “{owner}”.')
            if phrase == name:
                owners.setdefault(token, {name})
            elif not claims:
                destination.append(phrase)
                owners[token] = {name}
        # A built-in canonical alone or an existing built-in alias is a no-op.
        if saved is None and key in base_names and not destination:
            del merged[name]
    return merged


def vocabulary_bytes(terms):
    payload = json.dumps({"format": FORMAT, "terms": terms}, ensure_ascii=False,
                         separators=(",", ":"), sort_keys=True).encode()
    parse_vocabulary(payload)
    return payload
