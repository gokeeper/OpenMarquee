#pragma once

#include "mister_parse.h"
#include "panel_protocol.h"

typedef struct {
    int game_id;
    const char *media;
} artwork_info_t;

typedef enum { RENDER_FAILED, RENDER_NARROW, RENDER_WIDE } render_result_t;
typedef enum { CACHE_MISS, CACHE_READY, CACHE_UPGRADE } cache_result_t;

typedef struct {
    size_t length;
    uint8_t png[FRAME_CAPACITY];
} frame_t;

bool artwork_title(frame_t *frame, const game_t *game);
render_result_t artwork_render(frame_t *frame, uint8_t *data, size_t length);
cache_result_t artwork_read(frame_t *frame, const game_t *game);
bool artwork_store(const frame_t *frame, const game_t *game, const artwork_info_t *info);
