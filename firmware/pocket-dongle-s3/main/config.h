#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "cJSON.h"
#include "esp_err.h"

typedef enum { SOURCE_NONE, SOURCE_MONITOR, SOURCE_SSH, SOURCE_USB } source_kind_t;

typedef struct {
    uint32_t version;
    char wifi_ssid[33], wifi_password[65];
    source_kind_t source;
    char monitor_url[256];
    char ssh_host[128], ssh_user[65], ssh_password[129], ssh_key[4096], ssh_host_key_type[10];
    uint8_t ssh_sha256[32];
    uint16_t ssh_port;
    char ss_devid[129], ss_devpassword[129], ss_user[129], ss_password[129];
    uint8_t panel_address[6];
    bool panel_set;
    // Version 1 stored zero-filled tail padding here.
    uint8_t downloads_paused;
} device_config_t;

extern const device_config_t *const device_config;

esp_err_t config_load(void);
bool parse_panel_address(const char *value, uint8_t address[6]);
bool config_apply(const cJSON *patch);
esp_err_t config_clear(void);
