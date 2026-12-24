#include "screenscraper.h"
#include "screenscraper_parse.h"
#include "config.h"
#include "http.h"
#include "esp_timer.h"
#include "esp_heap_caps.h"

#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

#define API_ROOT "https://api.screenscraper.fr/api2/"
#define SECOND_US INT64_C(1000000)

enum { REQUEST_BUDGET = 30, MAX_METADATA = 6 * 1024 * 1024, MAX_MEDIA = 1024 * 1024 };
static int64_t requests[REQUEST_BUDGET];
static unsigned request_count, request_head;
static int64_t blocked_until;
static int per_minute = REQUEST_BUDGET;
static int daily_remaining = -1, misses_remaining = -1;
// Only publish fixed messages. API URLs and response bodies can contain credentials.
static _Atomic(const char *) last_status = "no lookup yet";

const char *screenscraper_status(void)
{
    return last_status;
}

static bool reserve(int64_t now, bool metadata)
{
    if (now < blocked_until) return false;
    while (request_count && requests[request_head] <= now - 60 * SECOND_US) {
        request_head = (request_head + 1) % REQUEST_BUDGET;
        --request_count;
    }
    if ((int)request_count >= per_minute) return false;
    if (daily_remaining == 0 || (metadata && misses_remaining == 0)) {
        blocked_until = now + 86400 * SECOND_US;
        daily_remaining = misses_remaining = -1;
        return false;
    }
    requests[(request_head + request_count++) % REQUEST_BUDGET] = now;
    if (daily_remaining > 0) --daily_remaining;
    return true;
}

static char *encode(char *out, const char *input)
{
    static const char hex[] = "0123456789ABCDEF";
    for (const unsigned char *p = (const unsigned char *)input; *p; ++p) {
        unsigned char c = *p;
        if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') ||
            c == '-' || c == '_' || c == '.' || c == '~') {
            *out++ = c;
        } else {
            *out++ = '%';
            *out++ = hex[c >> 4];
            *out++ = hex[c & 15];
        }
    }
    *out = 0;
    return out;
}

static http_result_t request(const char *endpoint, int system, const char *key, const char *value,
                             int media_game)
{
    bool metadata = media_game == 0;
    bool rom = !strcmp(key, "romnom");
    int64_t start = esp_timer_get_time();
    if (!reserve(start, metadata)) return (http_result_t){0};
    last_status = rom ? "checking arcade set" : metadata ? "searching" : "downloading artwork";
    const char *const names[] = {"devid", "devpassword", "ssid", "sspassword", key};
    const char *const values[] = {device_config->ss_devid, device_config->ss_devpassword,
                                  device_config->ss_user, device_config->ss_password, value};
    size_t capacity = 180;
    for (size_t i = 0; i < sizeof(names) / sizeof(*names); ++i)
        capacity += strlen(names[i]) + 2 + 3 * strlen(values[i]);
    char *url = malloc(capacity);
    if (!url) {
        last_status = "out of memory";
        return (http_result_t){0};
    }
    char *end = url + sprintf(url, API_ROOT "%s?softname=OpenMarquee&systemeid=%d", endpoint, system);
    if (rom) end += sprintf(end, "&output=json&romtype=rom");
    else if (metadata) end += sprintf(end, "&output=json");
    else end += sprintf(end, "&jeuid=%d&maxwidth=512&maxheight=256&outputformat=png", media_game);
    for (size_t i = 0; i < sizeof(names) / sizeof(*names); ++i) {
        if (!*values[i]) continue;
        end += sprintf(end, "&%s=", names[i]);
        end = encode(end, values[i]);
    }

    // The image budget includes DNS, TLS and the entire PNG over shared Wi-Fi/BLE.
    http_result_t response = http_get(url, metadata ? MAX_METADATA : MAX_MEDIA, true,
                                     rom ? 35000 : metadata ? 18000 : 30000);
    free(url);

    int64_t now = esp_timer_get_time();
    printf("ScreenScraper %s HTTP %d, %zu bytes in %ld ms\n", rom ? "set" : metadata ? "search" : "image",
           response.status, response.length, (long)((now - start) / 1000));
    switch (response.status) {
    case 200:
        if (!response.data) {
            last_status = response.error ? response.error : "incomplete response";
            blocked_until = now + 60 * SECOND_US;
        } else if (strncasecmp((const char *)response.data, "Erreur de login", 15) == 0) {
            last_status = "login rejected";
            blocked_until = INT64_MAX;
            free(response.data);
            response.data = NULL;
        }
        break;
    case 404:
        last_status = metadata ? "game not found" : "image not found";
        if (metadata && misses_remaining > 0) --misses_remaining;
        break;
    case 403:
    case 426:
        last_status = "access rejected";
        blocked_until = INT64_MAX;
        break;
    case 429:
        last_status = "rate limited";
        blocked_until = now + (response.retry_after ? response.retry_after : 60) * SECOND_US;
        break;
    case 430:
    case 431:
        last_status = "daily quota reached";
        blocked_until = now + 86400 * SECOND_US;
        daily_remaining = misses_remaining = -1;
        break;
    default:
        last_status = response.error ? response.error : "HTTP error";
        blocked_until = now + 60 * SECOND_US;
        break;
    }
    return response;
}

static void observe_quota(ss_match_t match)
{
    if (match.per_minute > 0 && match.per_minute < REQUEST_BUDGET) per_minute = match.per_minute;
    if (match.daily_remaining >= 0) daily_remaining = match.daily_remaining;
    if (match.misses_remaining >= 0) misses_remaining = match.misses_remaining;
}

ss_status_t screenscraper_lookup(const game_t *game, frame_t *frame, artwork_info_t *info,
                                bool (*current)(void *), void *context)
{
    *info = (artwork_info_t){0};
    int system = ss_system_id(game->system);
    if (!system || !*device_config->ss_devid || !*device_config->ss_devpassword) {
        last_status = system ? "credentials missing" : "unsupported system";
        return SS_UNAVAILABLE;
    }

    bool arcade = system == 75;
    ss_match_t match = {0};
    if (arcade && *game->arcade_rom) {
        http_result_t rom = request("jeuInfos.php", system, "romnom", game->arcade_rom, 0);
        if (rom.data) {
            match = ss_rom_metadata((const char *)rom.data, rom.length, game->arcade_rom);
            free(rom.data);
            observe_quota(match);
        } else if (rom.status != 404) {
            return SS_UNAVAILABLE;
        }
        if (!current(context)) return SS_UNAVAILABLE;
        if (!match.game_id) puts("ScreenScraper set unmatched, trying title");
    }
    if (!match.game_id) {
        char query[sizeof(game->title) + 2];
        ss_search_title(game->title, system, query, sizeof(query));
        ss_prepare_search(query, sizeof(query), system);
        http_result_t search = request("jeuRecherche.php", system, "recherche", query, 0);
        if (!search.data) return search.status == 404 ? SS_MISS : SS_UNAVAILABLE;
        // Always rank against the complete cleaned title, never a search prefix.
        ss_search_title(game->title, system, query, sizeof(query));
        match = ss_metadata((const char *)search.data, search.length, game->title, query, system);
        free(search.data);
        observe_quota(match);
    }
    if (match.game_id <= 0) {
        last_status = match.game_id == 0 ? "no unique match" : "invalid metadata";
        return match.game_id == 0 ? SS_MISS : SS_UNAVAILABLE;
    }
    static const unsigned arcade_order[SS_MEDIA_COUNT] = {
        SS_MARQUEE, SS_WHEEL_JP, SS_WHEEL_US, SS_WHEEL_WOR,
    };
    http_result_t response;
    bool invalid = false;
    for (size_t pos = 0; pos < SS_MEDIA_COUNT; ++pos) {
        unsigned i = arcade ? arcade_order[pos] : pos;
        if (!(match.media & (1u << i))) continue;
        if (!current(context)) return SS_UNAVAILABLE;
        const char *media = ss_media_names[i];
        response = request("mediaJeu.php", match.system_id, "media", media, match.game_id);
        if (response.status == 404) continue;
        if (!response.data) {
            if (info->media) break;
            return SS_UNAVAILABLE;
        }
        if (response.length == 7 && memcmp(response.data, "NOMEDIA", 7) == 0) {
            free(response.data);
            continue;
        }

        // ScreenScraper omits visible dimensions. Keep the first regional logo
        // in the output frame while trying other wheels, one at a time.
        frame_t *candidate = info->media ? heap_caps_malloc(sizeof(*frame), MALLOC_CAP_SPIRAM) : frame;
        render_result_t result = candidate ? artwork_render(candidate, response.data, response.length)
                                           : RENDER_FAILED;
        free(response.data);
        if (!candidate) break;
        if (candidate != frame) {
            if (result == RENDER_WIDE) {
                frame->length = candidate->length;
                memcpy(frame->png, candidate->png, frame->length);
            }
            free(candidate);
            if (result != RENDER_WIDE) continue;
        }
        if (result == RENDER_FAILED) {
            invalid = true;
            if (!arcade) break;
            continue;
        }
        *info = (artwork_info_t){match.game_id, media};
        if (!arcade || i == SS_MARQUEE || result == RENDER_WIDE) break;
    }
    if (info->media) {
        printf("ScreenScraper selected %s for game %d\n", info->media, info->game_id);
        last_status = "artwork rendered";
        return SS_FOUND;
    }
    last_status = invalid ? "image decode failed" : "no matching artwork";
    return SS_MISS;
}
