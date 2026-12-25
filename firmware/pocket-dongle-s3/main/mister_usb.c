#include "mister_usb.h"

#include <string.h>

static int digit(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

bool usb_expired(usb_source_t *source, int64_t now)
{
    if (!source->connected || now - source->last_us < USB_LINK_TIMEOUT_US) return false;
    source->connected = false;
    return true;
}

bool usb_snapshot(usb_source_t *source, char *payload, int64_t now, game_t *game)
{
    *game = (game_t){0};
    size_t len = strlen(payload);
    if (!len || len % 2 || len > 2 * MISTER_MAX_WIRE) return false;
    for (size_t i = 0; i < len; i += 2) {
        int high = digit(payload[i]), low = digit(payload[i + 1]);
        if (high < 0 || low < 0) return false;
        payload[i / 2] = (char)((high << 4) | low);
    }
    mister_snapshot_t *sample = &source->samples[source->next];
    if (!ssh_parse(payload, len / 2, sample)) return false;
    source->next ^= 1;
    usb_expired(source, now);
    if (source->connected) ssh_stable(&source->samples[source->next], sample, game);
    source->connected = true;
    source->last_us = now;
    return true;
}
