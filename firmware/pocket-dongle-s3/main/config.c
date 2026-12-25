#include "config.h"

#include <ctype.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "nvs.h"

#define CONFIG_VERSION 1
static device_config_t active_config;
const device_config_t *const device_config = &active_config;
static device_config_t saved_config;
static nvs_handle_t handle;
static bool nvs_opened;

#define TEXT_FIELD(field) {#field, offsetof(device_config_t, field), sizeof(active_config.field)}
static const struct {
    const char *name;
    size_t offset;
    size_t capacity;
} text_fields[] = {
    TEXT_FIELD(wifi_ssid), TEXT_FIELD(wifi_password), TEXT_FIELD(monitor_url),
    TEXT_FIELD(ssh_host), TEXT_FIELD(ssh_user), TEXT_FIELD(ssh_password), TEXT_FIELD(ssh_key),
    TEXT_FIELD(ssh_host_key_type),
    TEXT_FIELD(ss_devid), TEXT_FIELD(ss_devpassword), TEXT_FIELD(ss_user), TEXT_FIELD(ss_password),
};

static void defaults(device_config_t *config)
{
    memset(config, 0, sizeof(*config));
    config->version = CONFIG_VERSION;
    config->ssh_port = 22;
}

esp_err_t config_load(void)
{
    defaults(&active_config);
    esp_err_t error = nvs_open("openmarquee", NVS_READWRITE, &handle);
    if (error != ESP_OK) return error;
    nvs_opened = true;
    size_t length = sizeof(active_config);
    error = nvs_get_blob(handle, "settings", &active_config, &length);
    if (error == ESP_ERR_NVS_NOT_FOUND) error = ESP_OK;
    if (length != sizeof(active_config) || active_config.version != CONFIG_VERSION)
        error = ESP_ERR_INVALID_VERSION;
    if (error != ESP_OK) defaults(&active_config);
    saved_config = active_config;
    return error;
}

static int hex_digit(unsigned char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    c = tolower(c);
    return c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
}

static bool hex_bytes(const char *value, uint8_t *bytes, size_t count, bool mac)
{
    if (strlen(value) != count * 2 + (mac ? count - 1 : 0)) return false;
    for (size_t i = 0; i < count; ++i) {
        if (mac && i && *value++ != ':') return false;
        int high = hex_digit(*value++);
        int low = hex_digit(*value++);
        if (high < 0 || low < 0) return false;
        bytes[i] = high * 16 + low;
    }
    return true;
}

static bool apply_field(device_config_t *config, const cJSON *field)
{
    const char *name = field->string;
    if (strcmp(name, "ssh_port") == 0) {
        if (!cJSON_IsNumber(field) || field->valuedouble != field->valueint ||
            field->valueint < 1 || field->valueint > 65535) return false;
        config->ssh_port = field->valueint;
        return true;
    }

    if (!cJSON_IsString(field)) return false;
    const char *value = field->valuestring;
    if (strcmp(name, "source") == 0) {
        if (strcmp(value, "none") == 0) config->source = SOURCE_NONE;
        else if (strcmp(value, "usb") == 0) config->source = SOURCE_USB;
        else if (strcmp(value, "monitor") == 0) config->source = SOURCE_MONITOR;
        else if (strcmp(value, "ssh") == 0) config->source = SOURCE_SSH;
        else return false;
        return true;
    }
    if (strcmp(name, "panel_address") == 0) {
        config->panel_set = *value != 0;
        return !config->panel_set || hex_bytes(value, config->panel_address, 6, true);
    }
    if (strcmp(name, "ssh_sha256") == 0) {
        if (*value) return hex_bytes(value, config->ssh_sha256, 32, false);
        memset(config->ssh_sha256, 0, sizeof(config->ssh_sha256));
        return true;
    }
    for (size_t i = 0; i < sizeof(text_fields) / sizeof(*text_fields); ++i) {
        if (strcmp(name, text_fields[i].name) != 0) continue;
        size_t length = strlen(value);
        if (length >= text_fields[i].capacity) return false;
        char *dest = (char *)config + text_fields[i].offset;
        memset(dest, 0, text_fields[i].capacity);
        memcpy(dest, value, length);
        return true;
    }
    return false;
}

static bool valid_settings(const device_config_t *config)
{
    const char *url = config->monitor_url;
    if (*url && (strncmp(url, "http://", 7) != 0 || !url[7] || strpbrk(url, "?#@ \r\n\t")))
        return false;
    if (config->source == SOURCE_MONITOR && !*url) return false;
    const char *key_type = config->ssh_host_key_type;
    if (*key_type && strcmp(key_type, "rsa") != 0 && strcmp(key_type, "ecdsa") != 0) return false;
    const uint8_t empty_pin[32] = {0};
    bool password = *config->ssh_password != 0, key = *config->ssh_key != 0;
    if (config->source == SOURCE_SSH &&
        (!*config->ssh_host || !*config->ssh_user || key == password ||
         memcmp(config->ssh_sha256, empty_pin, sizeof(empty_pin)) == 0)) return false;
    if (!*config->ss_devid != !*config->ss_devpassword ||
        !*config->ss_user != !*config->ss_password) return false;
    const size_t length = strlen(config->wifi_password);
    if (length == 64) {
        uint8_t psk[32];
        return hex_bytes(config->wifi_password, psk, sizeof(psk), false);
    }
    return !length || length >= 8;
}

bool config_apply(const cJSON *patch)
{
    if (!nvs_opened || !cJSON_IsObject(patch)) return false;
    device_config_t *next = malloc(sizeof(*next));
    if (!next) return false;
    *next = saved_config;
    const cJSON *field;
    cJSON_ArrayForEach(field, patch) {
        if (!apply_field(next, field)) {
            free(next);
            return false;
        }
    }
    // First-time panel setup defaults to USB. Preserve existing sources and
    // an explicit "none" request for diagnostics.
    if (!saved_config.panel_set && next->panel_set && next->source == SOURCE_NONE &&
        !cJSON_GetObjectItemCaseSensitive(patch, "source")) next->source = SOURCE_USB;
    bool ok = valid_settings(next) &&
              nvs_set_blob(handle, "settings", next, sizeof(*next)) == ESP_OK &&
              nvs_commit(handle) == ESP_OK;
    if (ok) saved_config = *next;
    free(next);
    return ok;
}

esp_err_t config_clear(void)
{
    if (!nvs_opened) return ESP_ERR_INVALID_STATE;
    esp_err_t error = nvs_erase_key(handle, "settings");
    if (error != ESP_OK && error != ESP_ERR_NVS_NOT_FOUND) return error;
    error = nvs_commit(handle);
    if (error == ESP_OK) defaults(&saved_config);
    return error;
}
