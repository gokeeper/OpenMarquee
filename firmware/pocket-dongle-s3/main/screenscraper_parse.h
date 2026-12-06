#pragma once

#include <stddef.h>

typedef struct {
    int game_id;
    unsigned media;
    int per_minute, daily_remaining, misses_remaining;
} ss_match_t;

enum { SS_MEDIA_COUNT = 4 };
extern const char *const ss_media_names[SS_MEDIA_COUNT];

int ss_system_id(const char *system);
ss_match_t ss_metadata(const char *json, size_t length, const char *title, int system);
