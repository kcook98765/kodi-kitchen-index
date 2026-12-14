"""Profile-local terms entered through Kitchen Index's Add index term action."""
from pathlib import Path

from edits import MAX_TERM_LENGTH
from kitchen import Dictionary, words, write_local
from vocabulary import MAX_BYTES, MAX_NAME, read_vocabulary, validate_name, vocabulary_bytes

LOCAL_FILE = "local-dictionary.json"
MAX_LOCAL_TERMS = 256
MAX_SYNONYMS = 8


def read_local_terms(profile):
    terms = read_vocabulary(profile, LOCAL_FILE)
    if len(terms) > MAX_LOCAL_TERMS or any(len(label) > MAX_TERM_LENGTH or len(aliases) > MAX_SYNONYMS
                                          for label, aliases in terms.items()):
        raise ValueError("Local dictionary exceeds its limits.")
    return terms


def plan_local_term(source, shared, local, name, synonyms):
    name = validate_name(name)
    if len(name) > MAX_TERM_LENGTH:
        raise ValueError(f"Enter an index term of up to {MAX_TERM_LENGTH} characters.")
    if not isinstance(synonyms, str) or len(synonyms) > MAX_SYNONYMS * (MAX_NAME + 1):
        raise ValueError("Enter up to eight short synonyms.")
    aliases = synonyms.split(",") if synonyms.strip(" ") else []
    if len(aliases) > MAX_SYNONYMS:
        raise ValueError("Enter up to eight synonyms.")
    aliases = [validate_name(alias) for alias in aliases]
    phrases = [name, *aliases]
    if len({words(phrase) for phrase in phrases}) != len(phrases):
        raise ValueError("Enter each term or synonym once. Accents and case are matched automatically.")

    dictionary = Dictionary(source, shared, local)
    for phrase in phrases:
        owners = dictionary.phrase_labels(phrase)
        if len(owners) == 1:
            raise ValueError(f'“{phrase}” is already used by “{next(iter(owners))}”.')
        if owners:
            raise ValueError(f'“{phrase}” already matches multiple index terms.')
    if len(local) >= MAX_LOCAL_TERMS:
        raise ValueError("The local dictionary has reached 256 terms.")
    return name, {**local, name: aliases}


def add_local_term(profile, source, name, synonyms):
    name, local = plan_local_term(source, read_vocabulary(profile), read_local_terms(profile), name, synonyms)
    write_local(Path(profile) / LOCAL_FILE, vocabulary_bytes(local), MAX_BYTES)
    return name
