#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef enum { GAME_UNKNOWN, GAME_IDLE, GAME_PLAYING } game_state_t;

typedef struct {
    game_state_t state;
    char system[65];
    char title[1025];
    char filename[1025];
    char arcade_rom[69]; // Up to 64 set name characters plus ".zip".
} game_t;

enum { MISTER_FIELDS = 6, MISTER_MAX_FIELD = 2048, MISTER_MAX_WIRE = MISTER_FIELDS * (MISTER_MAX_FIELD + 82) };

typedef struct {
    int64_t changed_ns;
    char value[MISTER_MAX_FIELD + 1];
} state_file_t;

typedef struct {
    state_file_t fields[MISTER_FIELDS];
} mister_snapshot_t;

bool monitor_parse(const char *json, size_t length, game_t *game);
bool ssh_parse(const char *wire, size_t length, mister_snapshot_t *snapshot);
void ssh_identify(const mister_snapshot_t *snapshot, game_t *game);
bool ssh_stable(const mister_snapshot_t *before, const mister_snapshot_t *now, game_t *game);
