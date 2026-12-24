// Simulate the ESP-IDF streaming API below http_get, including the chunk terminator.
#include "esp_http_client.h"
#include "esp_timer.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int64_t mock_time_us;
static struct mock_client {
    esp_http_client_config_t config;
    http_result_t response;
    size_t offset;
    bool finished;
} client;
static bool fixed_length, truncated;
static int read_ms;
static size_t test_size;

esp_http_client_handle_t esp_http_client_init(const esp_http_client_config_t *config)
{
    assert(config->disable_auto_redirect && config->crt_bundle_attach);
    client = (struct mock_client){.config = *config};
    return &client;
}

esp_err_t esp_http_client_set_header(esp_http_client_handle_t c, const char *name, const char *value)
{
    assert(c && !strcmp(name, "Accept-Encoding") && !strcmp(value, "identity"));
    return ESP_OK;
}

esp_err_t esp_http_client_open(esp_http_client_handle_t c, int length)
{
    assert(length == 0);
    if (test_size) {
        c->response = (http_result_t){.status = 200, .length = test_size, .data = malloc(test_size)};
        memset(c->response.data, 42, test_size);
    } else {
        c->response = mock_response(c->config.url, c->config.timeout_ms);
    }
    return ESP_OK;
}

esp_err_t esp_http_client_set_timeout_ms(esp_http_client_handle_t c, int timeout_ms)
{
    assert(timeout_ms > 0 && timeout_ms <= c->config.timeout_ms);
    c->config.timeout_ms = timeout_ms;
    return ESP_OK;
}

int64_t esp_http_client_fetch_headers(esp_http_client_handle_t c)
{
    if (c->response.retry_after) {
        char seconds[16];
        snprintf(seconds, sizeof(seconds), "%u", c->response.retry_after);
        esp_http_client_event_t event = {HTTP_EVENT_ON_HEADER, c->config.user_data, "Retry-After", seconds};
        c->config.event_handler(&event);
    }
    return fixed_length ? (int64_t)c->response.length : 0;
}

int esp_http_client_get_status_code(esp_http_client_handle_t c) { return c->response.status; }

int esp_http_client_read(esp_http_client_handle_t c, char *dest, int length)
{
    if (read_ms > c->config.timeout_ms) {
        mock_time_us += c->config.timeout_ms * 1000;
        return -ESP_ERR_HTTP_EAGAIN;
    }
    mock_time_us += read_ms * 1000;
    size_t remaining = c->response.length - c->offset;
    if ((size_t)length > remaining) length = remaining;
    memcpy(dest, c->response.data + c->offset, length);
    c->offset += length;
    c->finished = !truncated && (fixed_length ? c->offset == c->response.length : length == 0);
    return length;
}

bool esp_http_client_is_complete_data_received(esp_http_client_handle_t c) { return c->finished; }

void esp_http_client_cleanup(esp_http_client_handle_t c) { free(c->response.data); }

void check_http(void)
{
    // Size of the WOFJ Japanese wheel. Simulate a slow link without sleeping.
    test_size = 181571;
    read_ms = 50;
    http_result_t r = http_get("test", 1024 * 1024, true, 6000);
    assert(!r.data && r.length == 120 * 1024 && !strcmp(r.error, "download timed out"));
    r = http_get("test", 1024 * 1024, true, 30000);
    assert(r.data && r.length == test_size && r.data[test_size] == 0 && r.data[test_size - 1] == 42);
    free(r.data);
    read_ms = 0;
    for (int fixed = 0; fixed <= 1; ++fixed) {
        fixed_length = fixed;
        test_size = 65536;
        r = http_get("test", test_size, true, 30000);
        assert(r.data && r.length == test_size && r.data[test_size] == 0);
        free(r.data);
        r = http_get("test", test_size - 1, true, 30000);
        assert(!r.data && !strcmp(r.error, "response too large"));
        truncated = true;
        r = http_get("test", test_size, true, 30000);
        assert(!r.data && r.length == test_size && !strcmp(r.error, "incomplete response"));
        truncated = false;
    }
}
