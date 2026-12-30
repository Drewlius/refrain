"""Tag filters for the library search box."""

import re

SEARCH_FIELDS = {
    "title": "title",
    "artist": "artist",
    "album": "album",
    "albumartist": "album_artist",
    "album_artist": "album_artist",
    "albumcredit": "album_credit",
    "genre": "genre",
    "date": "year",
    "year": "year",
    "track": "track",
}
_TAG_FILTER = re.compile(
    r"(?<!\S)(" + "|".join(SEARCH_FIELDS) + r'):(=?)(?:"((?:\\.|[^"\\])*)"?|(\S*))',
    re.IGNORECASE,
)
_FREE_FIELDS = ("title", "artist", "album", "album_artist", "genre", "year", "track")


def track_filter(text):
    filters = []
    free_text = []
    end = 0
    for match in _TAG_FILTER.finditer(text):
        free_text.append(text[end : match.start()].strip())
        key, exact, quoted, bare = match.groups()
        value = re.sub(r'\\(["\\])', r"\1", quoted) if quoted is not None else bare
        if value or (exact and quoted is not None):
            filters.append((SEARCH_FIELDS[key.lower()], value.casefold(), bool(exact)))
        end = match.end()
    free_text.append(text[end:].strip())
    words = [phrase.casefold() for phrase in free_text if phrase]

    def matches(track):
        for field, value, exact in filters:
            tagged = (
                (track.album_artist or track.artist)
                if field == "album_credit"
                else getattr(track, field)
            )
            tagged = tagged.casefold()
            if not (tagged == value if exact else value in tagged):
                return False
        return all(
            any(word in getattr(track, field).casefold() for field in _FREE_FIELDS)
            for word in words
        )

    return matches


def tag_query(field, value, *, exact=False):
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    qualifier = ":=" if exact else ":"
    return f'{field}{qualifier}"{escaped}"'
