"""The other names a school goes by, from the Research Organization Registry.

A bio says "MIT" or "UChicago" or "Universidad de Chicago" as often as it
says the name on the diploma, and a search for one spelling misses the rest.
ROR (https://ror.org) is the open registry of research institutions -- every
university among them -- and it lists each one's labels in other languages,
its aliases and its acronyms. Its data is public domain (CC0 1.0), so the
names can be used freely; its location fields come from GeoNames under
CC BY 4.0 and are not used here.

One request per school, ever: answers are cached, misses included, so a
school ROR does not know is not asked about again. A lookup accepts only a
record that already carries the school's name as one of its own -- the
nearest-sounding university is a guess, and a guessed alias is a wrong
connection waiting to be made.
"""

import json
import re
import urllib.parse
import urllib.request

from jobagent.core import storage

API = "https://api.ror.org/v2/organizations"
CACHE = storage.location("ror_names")


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


def parse(payload: dict, school: str) -> dict:
    """{ror, names, acronyms} for the record named `school`, or {} if none is.

    Pure: takes the API's JSON, so it can be tested without a network.
    """
    want = _norm(school)
    for item in (payload or {}).get("items") or []:
        names = item.get("names") or []
        if not any(_norm(n.get("value")) == want for n in names
                   if "acronym" not in (n.get("types") or [])):
            continue
        return {
            "ror": item.get("id", ""),
            "names": [n["value"] for n in names
                      if n.get("value") and "acronym" not in n.get("types", [])],
            "acronyms": [n["value"] for n in names
                         if n.get("value") and "acronym" in n.get("types", [])],
        }
    return {}


def _fetch(school: str, timeout: int = 10) -> dict:
    url = f"{API}?query={urllib.parse.quote(school)}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def names_for(school: str, fetch=None) -> dict:
    """The school's registry names, cached. {} when ROR has no such school.

    A network failure returns {} without caching it, so the next run asks
    again; a definite "no such school" is remembered.
    """
    key = _norm(school)
    if not key:
        return {}
    cache = storage.read(CACHE, {}) or {}
    if key in cache:
        return cache[key]
    try:
        found = parse((fetch or _fetch)(school), school)
    except Exception:
        return {}
    storage.merge(CACHE, {key: found}, indent=1, ensure_ascii=False)
    return found
