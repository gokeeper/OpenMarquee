#pragma once

#include "mister_parse.h"

// One hex-encoded, NUL-delimited MiSTer snapshot per console line.
#define USB_SNAPSHOT_PREFIX "OM1 "
#define USB_SNAPSHOT_CAPACITY (sizeof(USB_SNAPSHOT_PREFIX) + 2 * MISTER_MAX_WIRE)
#define USB_LINK_TIMEOUT_US INT64_C(6000000)

typedef struct {
    mister_snapshot_t samples[2];
    unsigned next;
    bool connected;
    int64_t last_us;
} usb_source_t;

// The payload is decoded in place. A valid but changing snapshot returns GAME_UNKNOWN.
bool usb_snapshot(usb_source_t *source, char *payload, int64_t now, game_t *game);
bool usb_expired(usb_source_t *source, int64_t now);
