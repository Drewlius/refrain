"""DJ preferences shared by the player and MCP server."""

DJ_SETTINGS = (
    ("playlist_size", "Tracks per DJ playlist", 12, 1, 100),
    ("announcement_interval", "Announce every N tracks (0 = off)", 1, 0, 100),
    ("voice_volume", "DJ voice volume", 90, 0, 100),
    ("duck_volume", "Music volume limit during announcements", 25, 0, 100),
)


def dj_preferences(settings):
    return {
        key: max(low, min(high, settings.value(f"dj/{key}", default, type=int)))
        for key, _, default, low, high in DJ_SETTINGS
    }
