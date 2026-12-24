#pragma once

#include <stddef.h>

typedef struct {
    int game_id, system_id;
    unsigned media;
    int per_minute, daily_remaining, misses_remaining;
} ss_match_t;

enum { SS_WHEEL_JP, SS_WHEEL_US, SS_WHEEL_WOR, SS_MARQUEE, SS_MEDIA_COUNT };
extern const char *const ss_media_names[SS_MEDIA_COUNT];

int ss_system_id(const char *system);
void ss_prepare_search(char *term, size_t capacity, int system);
void ss_search_title(const char *title, int system, char *query, size_t capacity);
ss_match_t ss_rom_metadata(const char *json, size_t length, const char *filename);
ss_match_t ss_metadata(const char *json, size_t length, const char *title, const char *query, int system);
