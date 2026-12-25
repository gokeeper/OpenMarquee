#pragma once

#include "esp_err.h"
#include "artwork.h"
#include "cJSON.h"

// Called on the main task. Prepare Wi-Fi before starting the radio.
esp_err_t portal_prepare(bool open);
esp_err_t portal_start(void);
void portal_open(void);
void portal_poll(void);
bool portal_screen(char lines[7][32]);
bool portal_hotspot(void);

// HTTP handlers access live state through the application's worker interfaces.
void app_status(cJSON *status);
bool app_preview(frame_t *frame);
bool app_panel_request(const uint8_t *test_address);
void app_panel_results(cJSON *status);
