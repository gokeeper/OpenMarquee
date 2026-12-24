#include "http.h"

#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include "esp_crt_bundle.h"
#include "esp_heap_caps.h"
#include "esp_http_client.h"
#include "esp_timer.h"

typedef struct {
    bool unsupported_encoding;
    unsigned retry_after;
} headers_t;

static esp_err_t header_event(esp_http_client_event_t *event)
{
    if (event->event_id != HTTP_EVENT_ON_HEADER) return ESP_OK;
    headers_t *headers = event->user_data;
    if (strcasecmp(event->header_key, "Content-Encoding") == 0 &&
        strcasecmp(event->header_value, "identity") != 0)
        headers->unsupported_encoding = true;
    if (strcasecmp(event->header_key, "Retry-After") == 0) {
        char *end = NULL;
        unsigned long seconds = strtoul(event->header_value, &end, 10);
        if (end != event->header_value && !*end && seconds <= 86400) headers->retry_after = seconds;
    }
    return ESP_OK;
}

static bool set_remaining_timeout(esp_http_client_handle_t client, int64_t deadline)
{
    int64_t remaining = deadline - esp_timer_get_time();
    return remaining > 0 && esp_http_client_set_timeout_ms(client, (remaining + 999) / 1000) == ESP_OK;
}

http_result_t http_get(const char *url, size_t limit, bool tls, int timeout_ms)
{
    http_result_t result = {0};
    headers_t headers = {0};
    // Credentials are query parameters for ScreenScraper. Never log the URL.
    const esp_http_client_config_t config = {
        .url = url, .timeout_ms = timeout_ms, .disable_auto_redirect = true,
        .crt_bundle_attach = tls ? esp_crt_bundle_attach : NULL,
        .event_handler = header_event, .user_data = &headers,
    };
    esp_http_client_handle_t client = esp_http_client_init(&config);
    if (!client) return (http_result_t){.error = "HTTP initialization failed"};
    int64_t deadline = esp_timer_get_time() + (int64_t)timeout_ms * 1000;
    if (esp_http_client_set_header(client, "Accept-Encoding", "identity") != ESP_OK ||
        esp_http_client_open(client, 0) != ESP_OK) {
        result.error = "connection failed";
        goto done;
    }
    if (!set_remaining_timeout(client, deadline)) {
        result.error = "connection timed out";
        goto done;
    }
    int64_t length = esp_http_client_fetch_headers(client);
    if (length < 0) {
        result.error = length == -ESP_ERR_HTTP_EAGAIN ? "header timeout" : "header read failed";
        goto done;
    }
    result.status = esp_http_client_get_status_code(client);
    result.retry_after = headers.retry_after;
    if (result.status != 200) goto done;
    if (headers.unsupported_encoding) {
        result.error = "unsupported content encoding";
        goto done;
    }
    if (length > (int64_t)limit) {
        result.error = "response too large";
        goto done;
    }

    // Chunked ScreenScraper results have no Content-Length. Avoid reserving
    // the entire 6 MiB search limit alongside TLS, Wi-Fi, BLE and SSH.
    size_t capacity = length > 0 ? (size_t)length : (limit < 65536 ? limit : 65536);
    result.data = heap_caps_malloc(capacity + 1, MALLOC_CAP_SPIRAM);
    if (!result.data) {
        result.error = "out of PSRAM";
        goto done;
    }
    // fetch_headers can already have parsed the complete body. Drain its cached bytes too.
    while (true) {
        if (result.length == capacity) {
            if (length > 0) break;
            if (capacity < limit) {
                size_t larger = capacity > limit / 2 ? limit : capacity * 2;
                uint8_t *grown = heap_caps_realloc(result.data, larger + 1, MALLOC_CAP_SPIRAM);
                if (!grown) {
                    result.error = "out of PSRAM";
                    break;
                }
                result.data = grown;
                capacity = larger;
            }
        }
        if (!set_remaining_timeout(client, deadline)) {
            result.error = "download timed out";
            break;
        }
        // At the cap, allow one extra byte to detect overflow or consume
        // the terminating chunk. Never write more than capacity + 1 bytes.
        size_t chunk = result.length == capacity ? 1 : capacity - result.length;
        if (chunk > 1024) chunk = 1024;
        int count = esp_http_client_read(client, (char *)result.data + result.length, chunk);
        if (count < 0) {
            result.error = count == -ESP_ERR_HTTP_EAGAIN ? "download timed out" : "body read failed";
            break;
        }
        if (count == 0) break;
        result.length += count;
        if (result.length > capacity) {
            result.error = "response too large";
            break;
        }
        if (esp_http_client_is_complete_data_received(client)) break;
    }
    if (!result.error && result.length && (length <= 0 || result.length == capacity) &&
        esp_http_client_is_complete_data_received(client)) {
        result.data[result.length] = 0;
    } else {
        free(result.data);
        result.data = NULL;
        if (!result.error) result.error = result.length ? "incomplete response" : "empty response";
    }
done:
    esp_http_client_cleanup(client);
    return result;
}
