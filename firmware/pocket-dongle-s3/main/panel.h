#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

enum { MAX_SCAN_DEVICES = 64 };
typedef struct {
    char address[18], name[32];
    int rssi;
} panel_candidate_t;

esp_err_t panel_init(void);
int panel_scan(panel_candidate_t *results);
bool panel_connect(const uint8_t address[6]);
bool panel_connected(void);
void panel_disconnect(void);
bool panel_send(const uint8_t *data, size_t length);
