#include "screenscraper_parse.h"

#include <ctype.h>
#include <limits.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"

const char *const ss_media_names[SS_MEDIA_COUNT] = {"wheel(jp)", "wheel(us)", "wheel(wor)", "marquee"};
static const char *const regions[] = {"jp", "us", "wor"};

int ss_system_id(const char *system)
{
    if (strcmp(system, "arcade") == 0) return 75;
    if (strcmp(system, "nes") == 0) return 3;
    if (strcmp(system, "snes") == 0) return 4;
    return 0;
}

static const cJSON *field(const cJSON *object, const char *name)
{
    return cJSON_GetObjectItemCaseSensitive(object, name);
}

static int nonnegative(const cJSON *value)
{
    if (cJSON_IsNumber(value) && value->valuedouble == value->valueint && value->valueint >= 0)
        return value->valueint;
    if (!cJSON_IsString(value) || !*value->valuestring) return -1;
    int number = 0;
    for (const char *p = value->valuestring; *p; ++p) {
        int digit = *p - '0';
        if (digit < 0 || digit > 9 || number > (INT_MAX - digit) / 10) return -1;
        number = number * 10 + digit;
    }
    return number;
}

static const char *string(const cJSON *value)
{
    return cJSON_IsString(value) ? value->valuestring : "";
}

// MiSTer titles already collapse whitespace. Normalize API whitespace and ASCII case.
static bool title_equal(const char *a, const char *b)
{
    while (isspace((unsigned char)*b)) ++b;
    while (*a) {
        if (*a == ' ' && isspace((unsigned char)*b)) {
            do { ++b; } while (isspace((unsigned char)*b));
            ++a;
        } else if (tolower((unsigned char)*a++) != tolower((unsigned char)*b++)) {
            return false;
        }
    }
    while (isspace((unsigned char)*b)) ++b;
    return !*b;
}

static bool matching_names(const cJSON *names, const char *title)
{
    if (!cJSON_IsArray(names) && !cJSON_IsObject(names)) return false;
    const cJSON *entry;
    cJSON_ArrayForEach(entry, names) {
        const cJSON *name = cJSON_IsArray(names) ? field(entry, "text") : entry;
        if (cJSON_IsString(name) && title_equal(title, name->valuestring)) return true;
    }
    return false;
}

static unsigned media_mask(const cJSON *medias)
{
    unsigned mask = 0;
    if (cJSON_IsArray(medias)) {
        const cJSON *entry;
        cJSON_ArrayForEach(entry, medias) {
            const char *type = string(field(entry, "type"));
            if (strcmp(type, "marquee") == 0) mask |= 1u << 3;
            if (strcmp(type, "wheel") != 0) continue;
            const char *region = string(field(entry, "region"));
            for (size_t i = 0; i < sizeof(regions) / sizeof(*regions); ++i)
                if (strcmp(region, regions[i]) == 0) mask |= 1u << i;
        }
    } else if (cJSON_IsObject(medias)) {
        if (*string(field(medias, "media_marquee"))) mask |= 1u << 3;
        const cJSON *wheels = field(medias, "media_wheels");
        const char *keys[] = {"media_wheel_jp", "media_wheel_us", "media_wheel_wor"};
        for (size_t i = 0; i < sizeof(keys) / sizeof(*keys); ++i)
            if (*string(field(wheels, keys[i]))) mask |= 1u << i;
    }
    return mask;
}

static int remaining(const cJSON *user, const char *max_name, const char *used_name)
{
    int max = nonnegative(field(user, max_name)), used = nonnegative(field(user, used_name));
    if (max <= 0 || used < 0) return -1;
    return used < max ? max - used : 0;
}

ss_match_t ss_metadata(const char *json, size_t length, const char *title, int system)
{
    ss_match_t match = {.game_id = -1, .per_minute = -1, .daily_remaining = -1, .misses_remaining = -1};
    cJSON *root = cJSON_ParseWithLengthOpts(json, length + 1, NULL, true);
    const cJSON *response = field(root, "response");
    const cJSON *games = field(response, "jeux");
    const cJSON *user = field(response, "ssuser");
    match.per_minute = nonnegative(field(user, "maxrequestsperdmin"));
    match.daily_remaining = remaining(user, "maxrequestsperday", "requeststoday");
    match.misses_remaining = remaining(user, "maxrequestskoperday", "requestskotoday");
    if (cJSON_IsArray(games)) {
        match.game_id = 0;
        const cJSON *candidate;
        cJSON_ArrayForEach(candidate, games) {
            if (nonnegative(field(field(candidate, "systeme"), "id")) != system ||
                !matching_names(field(candidate, "noms"), title)) continue;
            int id = nonnegative(field(candidate, "id"));
            if (id <= 0 || (match.game_id && match.game_id != id)) {
                match.game_id = id <= 0 ? -1 : 0;
                match.media = 0;
                break;
            }
            match.game_id = id;
            match.media |= media_mask(field(candidate, "medias"));
        }
    }
    cJSON_Delete(root);
    return match;
}
