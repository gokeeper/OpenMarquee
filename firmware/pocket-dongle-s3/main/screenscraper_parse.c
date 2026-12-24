#include "screenscraper_parse.h"

#include <ctype.h>
#include <limits.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include "cJSON.h"
#include "mjson.h"

const char *const ss_media_names[SS_MEDIA_COUNT] = {"wheel(jp)", "wheel(us)", "wheel(wor)", "marquee"};
static const char *const regions[] = {"jp", "us", "wor"};

extern const char arcade_systems[] asm("_binary_screenscraper_arcade_systems_txt_start");

int ss_system_id(const char *system)
{
    if (strcmp(system, "arcade") == 0) return 75;
    if (strcmp(system, "nes") == 0) return 3;
    if (strcmp(system, "snes") == 0) return 4;
    return 0;
}

static bool system_matches(int expected, int actual)
{
    if (actual == expected) return true;
    if (expected != 75 || actual <= 0) return false;
    const char *p = arcade_systems;
    while (*p) {
        char *end;
        if (strtol(p, &end, 10) == actual) return true;
        if (p == end) break;
        p = end;
    }
    return false;
}

static bool set_tag(const char *tag)
{
    if (strncasecmp(tag, "set ", 4) != 0 || !isdigit((unsigned char)tag[4])) return false;
    const char *end = tag + 4 + strspn(tag + 4, "0123456789");
    if (isalpha((unsigned char)*end)) ++end;
    return *end == 0;
}

static bool rom_tag(const char *tag, bool arcade)
{
    static const char *const region_names[] = {
        "usa", "japan", "europe", "world", "asia", "korea", "australia", "canada", "brazil",
        "china", "taiwan", "hong kong", "france", "germany", "spain", "italy", "sweden", "uk",
    };
    if (!strcasecmp(tag, "nes") || !strcasecmp(tag, "snes")) return true;
    for (size_t i = 0; i < sizeof(region_names) / sizeof(*region_names); ++i) {
        size_t n = strlen(region_names[i]);
        if (strncasecmp(tag, region_names[i], n) != 0) continue;
        if (!tag[n]) return true;
        if (!arcade || tag[n] != ' ') continue;
        const char *date = tag + n + 1;
        if (strlen(date) != 6 || strspn(date, "0123456789") != 6) continue;
        int month = (date[2] - '0') * 10 + date[3] - '0';
        int day = (date[4] - '0') * 10 + date[5] - '0';
        if (month >= 1 && month <= 12 && day >= 1 && day <= 31) return true;
    }
    if (set_tag(tag)) return true;
    if (tolower((unsigned char)tag[0]) == 'v' && isdigit((unsigned char)tag[1])) {
        const char *p = tag + 1 + strspn(tag + 1, "0123456789");
        while (*p == '.' && isdigit((unsigned char)p[1])) p += 1 + strspn(p + 1, "0123456789");
        return !*p;
    }
    if (strncasecmp(tag, "rev ", 4) == 0 || strncasecmp(tag, "rev. ", 5) == 0) {
        const char *revision = tag + (tag[3] == '.' ? 5 : 4);
        if (!*revision) return false;
        for (; *revision; ++revision)
            if (!isalnum((unsigned char)*revision)) return false;
        return true;
    }
    return false;
}

static bool strip_suffix(char *suffix, bool arcade)
{
    char *part = suffix;
    const char *last = NULL;
    unsigned count = 0;
    bool all_tags = true;
    while (part) {
        char *comma = strchr(part, ',');
        if (comma) *comma = 0;
        while (isspace((unsigned char)*part)) ++part;
        size_t len = strlen(part);
        while (len && isspace((unsigned char)part[len - 1])) part[--len] = 0;
        if (!rom_tag(part, arcade)) all_tags = false;
        last = part;
        ++count;
        part = comma ? comma + 1 : NULL;
    }
    return all_tags || (arcade && count == 2 && *suffix && set_tag(last));
}

void ss_prepare_search(char *term, size_t capacity, int system)
{
    // A colon separating an arcade sequel and its subtitle may be missing
    // from the MRA filename. Use at least two words plus the sequel number.
    if (system != 75) return;
    static const char *const sequels[] = {"II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"};
    char *word = term;
    for (unsigned index = 0; *word; ++index) {
        char *end = strchr(word, ' ');
        if (!end) break;
        if (index >= 2 && isalnum((unsigned char)end[1])) {
            char *number_end = end;
            if (number_end > word && number_end[-1] == ':') --number_end;
            bool prime = number_end > word && number_end[-1] == '\'';
            if (prime) --number_end;
            size_t n = number_end - word;
            for (size_t i = 0; i < sizeof(sequels) / sizeof(*sequels); ++i) {
                if (strlen(sequels[i]) != n || strncasecmp(word, sequels[i], n)) continue;
                if (prime) {
                    // A bare "Street Fighter II" returns several MiB of unrelated
                    // editions. Restore the catalog separator and keep the subtitle.
                    char *after_prime = number_end + 1;
                    size_t remaining = strlen(end) + 1;
                    if ((size_t)(after_prime - term) + 2 + remaining > capacity) return;
                    memmove(after_prime + 2, end, remaining);
                    memcpy(after_prime, " :", 2);
                } else if (number_end == end) {
                    *end = 0;
                }
                return;
            }
        }
        word = end + 1;
    }
}

void ss_search_title(const char *title, int system, char *query, size_t capacity)
{
    size_t len = strlen(title);
    if (len >= capacity) len = capacity - 1;
    memcpy(query, title, len);
    query[len] = 0;
    while (len > 2 && query[len - 1] == ')') {
        char *open = strrchr(query, '(');
        if (!open || open == query || !isspace((unsigned char)open[-1])) break;
        size_t tag_len = query + len - open - 2;
        char tag[128];
        if (tag_len >= sizeof(tag)) break;
        memcpy(tag, open + 1, tag_len);
        tag[tag_len] = 0;
        if (strchr(tag, ')') || !strip_suffix(tag, system == 75)) break;
        len = open - query;
        while (len && isspace((unsigned char)query[len - 1])) --len;
        query[len] = 0;
    }
}

static const cJSON *field(const cJSON *object, const char *name)
{
    return cJSON_GetObjectItemCaseSensitive(object, name);
}

static cJSON *json_field(const char *json, int length, const char *path)
{
    const char *value;
    int size;
    if (mjson_find(json, length, path, &value, &size) == MJSON_TOK_INVALID ||
        size > 128 * 1024) return NULL;
    return cJSON_ParseWithLength(value, size);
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

// Exact titles collapse whitespace. Normalized titles compare complete words.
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

static bool word_char(unsigned char c)
{
    return c >= 128 || isalnum(c);
}

static bool same_words(const char *a, const char *b)
{
    bool have_word = false;
    for (;;) {
        while (*a && !word_char(*a)) ++a;
        while (*b && !word_char(*b)) ++b;
        if (!*a || !*b) return !*a && !*b && have_word;
        while (word_char(*a) && word_char(*b)) {
            if (tolower((unsigned char)*a++) != tolower((unsigned char)*b++)) return false;
        }
        if (word_char(*a) || word_char(*b)) return false;
        have_word = true;
    }
}

static int title_rank(const char *name, const char *title, const char *query)
{
    if (title_equal(title, name)) return 3;
    if (title_equal(query, name)) return 2;
    return same_words(query, name) ? 1 : 0;
}

static int name_rank(const char *json, int length, const char *title, const char *query)
{
    int rank = 0;
    cJSON *names = json_field(json, length, "$.noms");
    const cJSON *entry;
    cJSON_ArrayForEach(entry, names) {
        const cJSON *name = cJSON_IsArray(names) ? field(entry, "text") : entry;
        int next = title_rank(string(name), title, query);
        if (next > rank) rank = next;
    }
    if (!names) {
        names = json_field(json, length, "$.nom");
        rank = title_rank(string(names), title, query);
    }
    cJSON_Delete(names);
    return rank;
}

static unsigned media_mask(const cJSON *medias)
{
    unsigned mask = 0;
    if (cJSON_IsArray(medias)) {
        const cJSON *entry;
        cJSON_ArrayForEach(entry, medias) {
            const char *type = string(field(entry, "type"));
            if (strcmp(type, "marquee") == 0) mask |= 1u << SS_MARQUEE;
            if (strcmp(type, "wheel") != 0) continue;
            const char *region = string(field(entry, "region"));
            for (size_t i = 0; i < sizeof(regions) / sizeof(*regions); ++i)
                if (strcmp(region, regions[i]) == 0) mask |= 1u << i;
        }
    } else if (cJSON_IsObject(medias)) {
        if (*string(field(medias, "media_marquee"))) mask |= 1u << SS_MARQUEE;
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

typedef struct {
    ss_match_t *match;
    const char *title, *query;
    int system, depth, start, best_rank;
    bool ambiguous, invalid;
} search_t;

static void consider_game(search_t *search, const char *data, int length)
{
    cJSON *field_value = json_field(data, length, "$.systeme.id");
    int system = nonnegative(field_value);
    cJSON_Delete(field_value);
    if (!system_matches(search->system, system)) return;
    int rank = name_rank(data, length, search->title, search->query);
    if (!rank || rank < search->best_rank) return;
    field_value = json_field(data, length, "$.id");
    int game_id = nonnegative(field_value);
    cJSON_Delete(field_value);
    if (game_id <= 0) {
        search->invalid = true;
        return;
    }
    if (rank == search->best_rank && search->match->game_id != game_id) {
        search->ambiguous = true;
        return;
    }
    if (rank > search->best_rank) {
        search->ambiguous = false;
        search->best_rank = rank;
    }
    field_value = json_field(data, length, "$.medias");
    search->match->game_id = game_id;
    search->match->system_id = system;
    search->match->media = media_mask(field_value);
    cJSON_Delete(field_value);
}

static int game_token(int token, const char *json, int offset, int length, void *context)
{
    search_t *search = context;
    if (token == '[' || token == '{') {
        if (search->depth == 1) {
            if (token != '{') search->invalid = true;
            search->start = offset;
        }
        ++search->depth;
    } else if (token == ']' || token == '}') {
        --search->depth;
        if (search->depth == 1 && token == '}' && !search->invalid)
            consider_game(search, json + search->start, offset + length - search->start);
    } else if (search->depth == 1 && token != ',') {
        search->invalid = true;
    }
    return search->invalid;
}

static bool response_info(const char *json, size_t length, ss_match_t *match)
{
    *match = (ss_match_t){.game_id = -1, .per_minute = -1, .daily_remaining = -1, .misses_remaining = -1};
    int parsed = mjson(json, length, NULL, NULL);
    if (parsed <= 0 || (size_t)parsed + strspn(json + parsed, " \t\r\n") != length) return false;
    if (mjson_find(json, length, "$.response", NULL, NULL) != '{') return false;

    // Search responses can contain megabytes of unrelated fields. Decode only the
    // handful of fields used by matching and media selection.
    cJSON *user = json_field(json, length, "$.response.ssuser");
    match->per_minute = nonnegative(field(user, "maxrequestsperdmin"));
    match->daily_remaining = remaining(user, "maxrequestsperday", "requeststoday");
    match->misses_remaining = remaining(user, "maxrequestskoperday", "requestskotoday");
    cJSON_Delete(user);
    return true;
}

ss_match_t ss_rom_metadata(const char *json, size_t length, const char *filename)
{
    ss_match_t match;
    if (!response_info(json, length, &match)) return match;
    match.game_id = 0;
    // Inspect only the selected ROM. The sibling roms array lists other sets
    // and can be much larger than the ESP32's available internal heap.
    cJSON *value = json_field(json, length, "$.response.jeu.rom.romfilename");
    bool exact = *filename && !strcasecmp(string(value), filename);
    cJSON_Delete(value);
    if (!exact) return match;
    value = json_field(json, length, "$.response.jeu.systeme.id");
    int system = nonnegative(value);
    cJSON_Delete(value);
    if (!system_matches(75, system)) return match;
    value = json_field(json, length, "$.response.jeu.id");
    int game_id = nonnegative(value);
    cJSON_Delete(value);
    if (game_id <= 0) return match;
    value = json_field(json, length, "$.response.jeu.medias");
    match.media = media_mask(value);
    cJSON_Delete(value);
    if (match.media) {
        match.game_id = game_id;
        match.system_id = system;
    }
    return match;
}

ss_match_t ss_metadata(const char *json, size_t length, const char *title, const char *query, int system)
{
    ss_match_t match;
    if (!response_info(json, length, &match)) return match;
    const char *games;
    int size;
    if (mjson_find(json, length, "$.response.jeux", &games, &size) != '[') return match;

    search_t search = {.match = &match, .title = title, .query = query, .system = system};
    int consumed = mjson(games, size, game_token, &search);
    if (search.invalid || consumed != size) match.game_id = -1;
    else if (search.ambiguous || !search.best_rank) match.game_id = 0;
    return match;
}
