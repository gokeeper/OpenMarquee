#pragma once

#include "artwork.h"

typedef enum { SS_UNAVAILABLE, SS_MISS, SS_FOUND } ss_status_t;

const char *screenscraper_status(void);
ss_status_t screenscraper_lookup(const game_t *game, frame_t *frame, artwork_info_t *info,
                                bool (*current)(void *), void *context);
