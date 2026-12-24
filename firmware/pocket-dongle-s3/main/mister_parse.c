#include "mister_parse.h"

#include <ctype.h>
#include <errno.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include "cJSON.h"

#define SECOND_NS INT64_C(1000000000)

static char *trim(char *text)
{
    while (isspace((unsigned char)*text)) ++text;
    size_t end = strlen(text);
    while (end && isspace((unsigned char)text[end - 1])) text[--end] = 0;
    return text;
}

static void system_key(const char *value, char key[65])
{
    static const struct { const char *name, *key; } aliases[] = {
        {"gameboy", "gb"}, {"game boy", "gb"}, {"nintendo game boy", "gb"},
        {"gameboy color", "gbc"}, {"game boy color", "gbc"}, {"nintendo game boy color", "gbc"},
        {"megadrive", "genesis"}, {"mega drive", "genesis"}, {"sega genesis/mega drive", "genesis"},
        {"nintendo nes/famicom", "nes"}, {"nintendo entertainment system", "nes"},
        {"super nintendo/super famicom", "snes"}, {"super nintendo entertainment system", "snes"},
    };
    for (size_t i = 0; i < sizeof(aliases) / sizeof(*aliases); ++i) {
        if (strcasecmp(value, aliases[i].name) == 0) {
            strcpy(key, aliases[i].key);
            return;
        }
    }
    size_t n = 0;
    bool separator = false;
    for (; *value && n < 64; ++value) {
        unsigned char c = (unsigned char)*value;
        if (c >= 128 || !isalnum(c)) {
            separator = n != 0;
            continue;
        }
        if (separator && n < 63) key[n++] = '-';
        key[n++] = tolower(c);
        separator = false;
    }
    key[n] = 0;
}

typedef struct { const char *text; size_t size; } filename_t;

static filename_t basename_of(const char *path)
{
    // Ignore trailing slashes and "." components like PurePosixPath.
    const char *end = path + strlen(path);
    while (end > path) {
        while (end > path && end[-1] == '/') --end;
        const char *start = end;
        while (start > path && start[-1] != '/') --start;
        if (end - start != 1 || *start != '.') return (filename_t){start, end - start};
        end = start;
    }
    return (filename_t){path, 0};
}

static size_t suffix_length(filename_t name)
{
    for (size_t i = name.size; i > 1; --i) {
        if (name.text[i - 1] == '.' && i != name.size) {
            for (size_t j = 0; j < i - 1; ++j)
                if (name.text[j] != '.') return name.size - i + 1;
            return 0;
        }
    }
    return 0;
}

static bool has_suffix(filename_t name, const char *suffix)
{
    size_t size = suffix_length(name);
    return size == strlen(suffix) && strncasecmp(name.text + name.size - size, suffix, size) == 0;
}

static bool copy_title(char *dest, size_t capacity, const char *text, size_t length, bool collapse)
{
    size_t n = 0, characters = 0;
    bool space = false;
    for (size_t i = 0; i < length; ++i) {
        unsigned char c = (unsigned char)text[i];
        if (collapse && isspace(c)) {
            space = n != 0;
            continue;
        }
        if (c < 32 || c == 127 || n + space + 1 >= capacity) return false;
        if (space) {
            dest[n++] = ' ';
            ++characters;
        }
        dest[n++] = c;
        if ((c & 0xc0) != 0x80) ++characters;
        space = false;
    }
    dest[n] = 0;
    return n > 0 && characters <= 256;
}

static bool game_set(game_t *game, const char *system, filename_t title, filename_t name)
{
    if (!*system || !copy_title(game->title, sizeof(game->title), title.text, title.size, true) ||
        (name.size && !copy_title(game->filename, sizeof(game->filename), name.text, name.size, false)))
        return false;
    strcpy(game->system, system);
    game->state = GAME_PLAYING;
    return true;
}

static void set_arcade_rom(game_t *game, const char *name)
{
    size_t length = strlen(name);
    if (!length || length + sizeof(".zip") > sizeof(game->arcade_rom) ||
        !strcasecmp(name, "menu") || !strcasecmp(name, "arcade") || !strcasecmp(name, "unknown"))
        return;
    for (size_t i = 0; i < length; ++i) {
        unsigned char c = name[i];
        if (c >= 128 || (!isalnum(c) && !(i && (c == '_' || c == '-')))) return;
    }
    for (size_t i = 0; i < length; ++i) game->arcade_rom[i] = tolower((unsigned char)name[i]);
    memcpy(game->arcade_rom + length, ".zip", sizeof(".zip"));
}

static bool monitor_game(cJSON *snapshot, game_t *game)
{
    const cJSON *seq = cJSON_GetObjectItemCaseSensitive(snapshot, "seq");
    const cJSON *arcade = cJSON_GetObjectItemCaseSensitive(snapshot, "is_arcade");
    const cJSON *path = cJSON_GetObjectItemCaseSensitive(snapshot, "game_path");
    if (!cJSON_IsObject(snapshot) || !cJSON_IsNumber(seq) || !isfinite(seq->valuedouble) ||
        trunc(seq->valuedouble) != seq->valuedouble || !cJSON_IsBool(arcade) ||
        (path && !cJSON_IsString(path))) return false;

    cJSON *core = cJSON_GetObjectItemCaseSensitive(snapshot, "core");
    cJSON *title = cJSON_GetObjectItemCaseSensitive(snapshot, "game");
    cJSON *system = cJSON_GetObjectItemCaseSensitive(snapshot, "game_system");
    if (!cJSON_IsString(core) || !cJSON_IsString(title) || (system && !cJSON_IsString(system)))
        return false;
    const char *core_name = trim(core->valuestring);
    const char *game_title = trim(title->valuestring);
    if (strcasecmp(core_name, "menu") == 0) {
        game->state = *game_title ? GAME_UNKNOWN : GAME_IDLE;
        return true;
    }
    if (!*core_name || !*game_title) return true;
    char key[65] = "arcade";
    if (!cJSON_IsTrue(arcade)) {
        const char *system_name = system ? trim(system->valuestring) : "";
        system_key(*system_name ? system_name : core_name, key);
    }
    filename_t name = basename_of(path ? path->valuestring : "");
    if (cJSON_IsTrue(arcade)) {
        if (!has_suffix(name, ".mra")) name.size = 0;
        const cJSON *raw = cJSON_GetObjectItemCaseSensitive(snapshot, "core_raw");
        if (name.size && cJSON_IsString(raw)) set_arcade_rom(game, trim(raw->valuestring));
    }
    return game_set(game, key, (filename_t){game_title, strlen(game_title)}, name);
}

bool monitor_parse(const char *json, size_t length, game_t *game)
{
    *game = (game_t){0};
    cJSON *root = cJSON_ParseWithLengthOpts(json, length + 1, NULL, true);
    bool ok = root && monitor_game(root, game);
    cJSON_Delete(root);
    return ok;
}

static bool timestamp(const char *stamp, int64_t *result)
{
    if (!*stamp) return false;
    char *end;
    errno = 0;
    int64_t seconds = strtoll(stamp, &end, 10);
    if (end == stamp || (*end && *end != ':') || errno ||
        seconds < -9000000000LL || seconds > 9000000000LL) return false;
    int fraction = 0;
    for (const char *p = end; strlen(p) >= 10; ++p) {
        if (isdigit((unsigned char)p[0]) && isdigit((unsigned char)p[1]) && p[2] == ':' &&
            isdigit((unsigned char)p[3]) && isdigit((unsigned char)p[4]) && p[5] == ':' &&
            isdigit((unsigned char)p[6]) && isdigit((unsigned char)p[7]) &&
            (p[8] == '.' || p[8] == ',') && isdigit((unsigned char)p[9])) {
            const char *digit = p + 9;
            for (int i = 0; i < 9; ++i)
                fraction = fraction * 10 + (isdigit((unsigned char)*digit) ? *digit++ - '0' : 0);
            break;
        }
    }
    *result = seconds * SECOND_NS + fraction;
    return true;
}

bool ssh_parse(const char *wire, size_t length, mister_snapshot_t *snapshot)
{
    memset(snapshot, 0, sizeof(*snapshot));
    for (size_t i = 0; i < MISTER_FIELDS; ++i) {
        const char *end = memchr(wire, 0, length);
        if (!end || end - wire > 80) return false;
        const char *stamp = wire;
        length -= end - wire + 1;
        wire = end + 1;
        end = memchr(wire, 0, length);
        if (!end || end - wire > MISTER_MAX_FIELD) return false;
        if ((*stamp || *wire) && !timestamp(stamp, &snapshot->fields[i].changed_ns)) return false;
        char *value = snapshot->fields[i].value;
        memcpy(value, wire, end - wire);
        char *start = trim(value);
        memmove(value, start, strlen(start) + 1);
        length -= end - wire + 1;
        wire = end + 1;
    }
    return length == 0;
}

static bool matching_serial(const state_file_t *id, const char *core, bool *has_serial)
{
    for (const char *line = id->value; *line;) {
        size_t length = strcspn(line, "\r\n");
        if (length >= 7 && strncasecmp(line, "serial:", 7) == 0) *has_serial = true;
        if (length == 8 + strlen(core) && strncasecmp(line, "serial: ", 8) == 0 &&
            strncasecmp(line + 8, core, length - 8) == 0) return true;
        line += length;
        line += strspn(line, "\r\n");
    }
    return false;
}

static bool valid_rom(filename_t name, const char *system)
{
    return strcmp(system, "nes") == 0 ? has_suffix(name, ".nes") :
           has_suffix(name, ".sfc") || has_suffix(name, ".smc");
}

void ssh_identify(const mister_snapshot_t *snapshot, game_t *game)
{
    *game = (game_t){0};
    const state_file_t *core = &snapshot->fields[0], *start = &snapshot->fields[1];
    const state_file_t *selection = &snapshot->fields[2], *current = &snapshot->fields[3];
    const state_file_t *full = &snapshot->fields[4], *id = &snapshot->fields[5];
    if (strcasecmp(core->value, "menu") == 0) {
        game->state = GAME_IDLE;
        return;
    }
    filename_t file = basename_of(start->value);
    if (!*core->value || !file.size || start->changed_ns > core->changed_ns) return;
    if (has_suffix(file, ".mra")) {
        bool has_serial = false;
        bool matching = id->changed_ns >= start->changed_ns &&
                        matching_serial(id, core->value, &has_serial);
        if (start->changed_ns < core->changed_ns - 30 * SECOND_NS && !matching) return;
        if (game_set(game, "arcade", (filename_t){file.text, file.size - 4}, file) &&
            (!has_serial || matching)) set_arcade_rom(game, core->value);
        return;
    }

    char system[65];
    system_key(core->value, system);
    if ((strcmp(system, "nes") != 0 && strcmp(system, "snes") != 0) ||
        strcmp(selection->value, "selected") != 0 ||
        current->changed_ns < start->changed_ns || full->changed_ns < start->changed_ns ||
        current->changed_ns > selection->changed_ns || full->changed_ns > selection->changed_ns ||
        !*current->value || !*full->value) return;
    filename_t selected = basename_of(current->value);
    filename_t resolved = basename_of(full->value);
    bool current_rom = valid_rom(selected, system);
    bool full_rom = valid_rom(resolved, system);
    if ((suffix_length(selected) && !current_rom) ||
        (current_rom && full_rom && (selected.size != resolved.size ||
                                    memcmp(selected.text, resolved.text, selected.size) != 0)) ||
        (!current_rom && !full_rom)) return;
    file = full_rom ? resolved : selected;
    game_set(game, system, (filename_t){file.text, file.size - suffix_length(file)}, file);
}

bool ssh_stable(const mister_snapshot_t *before, const mister_snapshot_t *now, game_t *game)
{
    *game = (game_t){0};
    for (size_t i = 0; i < MISTER_FIELDS; ++i)
        if (before->fields[i].changed_ns != now->fields[i].changed_ns ||
            strcmp(before->fields[i].value, now->fields[i].value) != 0) return false;
    ssh_identify(now, game);
    return true;
}
