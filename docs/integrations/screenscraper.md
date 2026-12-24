# ScreenScraper artwork

OpenMarquee uses ScreenScraper Web API v2 over HTTPS. Developer credentials are obtained from ScreenScraper for the application. The provider is disabled by default. User account credentials are optional and can affect access and quotas. Supply credentials through the environment rather than YAML. [ScreenScraper developer terms and API](https://www.screenscraper.fr/webapi2.php)

| Environment variable | Purpose |
| --- | --- |
| `OPENMARQUEE_SS_DEV_ID` | Approved developer ID |
| `OPENMARQUEE_SS_DEV_PASSWORD` | Standard developer password for normal API requests |
| `OPENMARQUEE_SS_USER` | Optional ScreenScraper username |
| `OPENMARQUEE_SS_PASSWORD` | Optional ScreenScraper user password, paired with the username |

```yaml
artwork:
  media_priority: [wheel, marquee]
  # Arcade games automatically prefer marquees. To override that order, set
  # arcade_media_priority: [wheel, marquee]
  screenscraper:
    enabled: true
    region_preferences: [jp, us, wor]
    # Use a filename or normalized title to bypass a slow or ambiguous search.
    # game_ids:
    #   "arcade/example.mra": 1234
    #   "nes/super mario bros.": 1245
```

Arcade games prefer cabinet marquees. If a marquee is missing or cannot be decoded, OpenMarquee tries regional logos in preference order. It uses the first logo at least three times as wide as it is tall after trimming transparency. If none qualify, it uses the first usable logo. NES and SNES keep their configured media and region order.

On Linux, `media_priority` determines which media types are enabled. Arcade games move `marquee` to the front when it is enabled. Set `arcade_media_priority` to choose a separate list and order for arcade games. With the default settings, old arcade logos are still available offline while the next online lookup checks for a better match. Local overrides always win.

On an arcade cache miss, OpenMarquee uses the MAME set name from the running MiSTer when available. For example, `sf2ceec` becomes `sf2ceec.zip`. Manual Linux events can supply `rom_name` with the ZIP extension. An explicit ScreenScraper game ID on Linux takes precedence. Local files and the positive cache still use the MRA filename for MiSTer variants.

The set lookup sends `romnom`, `romtype=rom` and `systemeid=75` to `jeuInfos.php`. It accepts a match only when the selected `jeu.rom.romfilename` matches the requested basename case-insensitively, the system belongs to the arcade catalog, and usable media are advertised. The list of related ROMs can include many other sets. A missing set, mismatched record or lack of supported media leads to title search. Authentication errors, service failures and rate limits stop the lookup. No ROM data or file paths are uploaded.

The [ScreenScraper Web API documentation](https://www.screenscraper.fr/webapi2.php) describes a checksum and file size requirement unless an exception applies. Filename-only requests worked with the developer credentials used for testing. Check that your developer account permits filename-only lookup before deployment.

Arcade searches use ScreenScraper’s MAME catalog (75), including its Arcade subsystems. A matched record’s own system ID is used to download media. NES and SNES searches require the matching console ID. The Arcade system list comes from the ScreenScraper system catalog and excludes its non-game system.

On Linux and the Pocket-Dongle-S3, arcade titles can include a regional release date such as `(Japan 921031)`. OpenMarquee removes that suffix before matching. An MRA filename can also omit the colon before a subtitle. For example, the `wofj` set searches for `Tenchi wo Kurau II` and requires the full subtitle `Sekiheki no Tatakai` to match the Japanese name on the [Warriors of Fate record](https://www.screenscraper.fr/gameinfos.php?gameid=44111). A different subtitle or a tie between records leaves the title fallback in place.

For an arcade sequel marked with an apostrophe, OpenMarquee restores the catalog separator and keeps the edition in the search. For example, `Street Fighter II' Champion Edition (World 920513)` searches for `Street Fighter II' : Champion Edition`. The match still requires the complete edition name, so Hyper Fighting and The World Warrior cannot substitute for [Champion Edition](https://www.screenscraper.fr/gameinfos.php?gameid=37377).

Title searches strip recognized trailing region, revision, and arcade set tags from the search term. A full catalog title match takes precedence, followed by an exact match to the cleaned title and a whole-word match that ignores punctuation. Ties fall back to the title. A configured game ID uses `jeuInfos.php` to request one record and can bypass a slow or ambiguous search. Filename-specific keys use the same syntax as local artwork overrides. A cleaned title key such as `nes/super mario bros.` also works across ROM filename variants. With `show` or manual events, the ID can be supplied as `external_id: screenscraper:1234`. [Systems](https://www.screenscraper.fr/systemesinfos.php), [Web API v2](https://www.screenscraper.fr/webapi2.php)

The adapter uses the advertised logo or marquee types and asks `mediaJeu.php` for a PNG within 512×256. It validates PNG and JPEG responses, then fits the artwork to the configured display while preserving its aspect ratio. Downloads carry source and attribution metadata. Keep downloaded artwork in the local cache and follow the provider’s stated terms for any reuse. [ScreenScraper terms and media credits](https://www.screenscraper.fr/webapi2.php)

Each worker sends one request at a time, observes reported limits, and respects `Retry-After`. A quota or credential error leaves the local artwork, cache and text fallback available. Confirmed misses expire after ten minutes by default. Local overrides take priority over cached data. Original artwork, lookup misses and rendered RGB frames have separate cache scopes. The default budget is 512 MiB and the default asset and frame age limit is 30 days.

Live title searches resolved the NES title Little Samson and the MiSTer title Galaga (Midway, Set 1). A direct lookup of Super Mario Bros. used ID 1245 after the title search timed out. A fresh Linux process recreated the same 128×32 PNGs from cached artwork with network access blocked. Simulated tests also cover oversized search responses and ambiguous or wrong-system matches. [Super Mario Bros. catalog entry](https://www.screenscraper.fr/gameinfos.php?gameid=1245&plateforme=3)
