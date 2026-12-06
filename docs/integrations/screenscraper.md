# ScreenScraper artwork

OpenMarquee uses ScreenScraper Web API v2 over HTTPS. Developer credentials are obtained from ScreenScraper for the application. The provider is disabled by default. User account credentials are optional and can affect access and quotas. Supply credentials through the environment rather than YAML. [ScreenScraper developer terms and API](https://www.screenscraper.fr/webapi2.php)

| Environment variable | Purpose |
| --- | --- |
| `OPENMARQUEE_SS_DEV_ID` | Approved developer ID |
| `OPENMARQUEE_SS_DEV_PASSWORD` | Approved developer password |
| `OPENMARQUEE_SS_USER` | Optional ScreenScraper username |
| `OPENMARQUEE_SS_PASSWORD` | Optional ScreenScraper user password, paired with the username |

```yaml
artwork:
  media_priority: [wheel, marquee]
  screenscraper:
    enabled: true
    region_preferences: [jp, us, wor]
    # Map an artwork key to the intended ScreenScraper game ID if needed.
    # game_ids:
    #   "arcade/example.mra": 1234
```

Matches are restricted to supported systems. Arcade maps to MAME (75), NES to 3, and SNES to 4. A configured game ID uses `jeuInfos.php`. Otherwise, `jeuRecherche.php` searches one system and accepts a single exact title match. If the MiSTer filename contains a region or revision suffix absent from the catalog title, the per-game ID mapping can resolve it. Use the same keys as local artwork overrides. With `show` or manual events, the explicit ID can also be supplied as `external_id: screenscraper:1234`. [Systems](https://www.screenscraper.fr/systemesinfos.php), [Web API v2](https://www.screenscraper.fr/webapi2.php)

The adapter uses the advertised logo or marquee types and retrieves them with `mediaJeu.php` on the documented API host. It validates PNG and JPEG media before storing it. Downloads carry source and attribution metadata. Keep downloaded artwork in the local cache and follow the provider’s stated terms for any reuse. [ScreenScraper terms and media credits](https://www.screenscraper.fr/webapi2.php)

Each worker sends one request at a time, observes reported limits, and respects `Retry-After`. A quota or credential error leaves the local artwork, cache and text fallback available. Confirmed misses expire after ten minutes by default. Local overrides take priority over cached data. Original artwork, lookup misses and rendered RGB frames have separate cache scopes. The default budget is 512 MiB and the default asset and frame age limit is 30 days.

The API contract is covered by simulated responses. Live API verification remains pending approved credentials. A one-game `show` with the source enabled is enough to check live artwork resolution. Repeat with remote lookup disabled to check offline reuse.
