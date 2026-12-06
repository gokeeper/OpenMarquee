#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

esp_err_t panel_init(void);
int panel_scan(void);
bool panel_connect(const uint8_t address[6]);
bool panel_connected(void);
void panel_disconnect(void);
bool panel_send(const uint8_t *data, size_t length);
