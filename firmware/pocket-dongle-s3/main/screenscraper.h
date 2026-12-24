#pragma once

#include "mister_parse.h"

typedef struct {
    uint8_t *data;
    size_t length;
    int game_id;
    const char *media;
} ss_image_t;

typedef enum { SS_UNAVAILABLE, SS_MISS, SS_FOUND } ss_status_t;

const char *screenscraper_status(void);
ss_status_t screenscraper_lookup(const game_t *game, int64_t now, ss_image_t *image,
                                bool (*current)(void *), void *context);
