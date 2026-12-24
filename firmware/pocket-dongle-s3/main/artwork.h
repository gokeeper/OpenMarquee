#pragma once

#include "mister_parse.h"
#include "panel_protocol.h"
#include "screenscraper.h"

typedef struct {
    size_t length;
    uint8_t png[FRAME_CAPACITY];
} frame_t;

bool artwork_title(frame_t *frame, const game_t *game);
bool artwork_render(frame_t *frame, const ss_image_t *image);
bool artwork_read(frame_t *frame, const game_t *game);
bool artwork_store(const frame_t *frame, const game_t *game, const ss_image_t *image);
