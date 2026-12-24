#pragma once
#include "esp_err.h"
#include "http.h"

#define ESP_ERR_HTTP_EAGAIN 1
#define HTTP_EVENT_ON_HEADER 1

typedef struct {
    int event_id;
    void *user_data;
    const char *header_key, *header_value;
} esp_http_client_event_t;

typedef struct {
    const char *url;
    int timeout_ms;
    bool disable_auto_redirect;
    void *crt_bundle_attach;
    esp_err_t (*event_handler)(esp_http_client_event_t *);
    void *user_data;
} esp_http_client_config_t;

typedef struct mock_client *esp_http_client_handle_t;
esp_http_client_handle_t esp_http_client_init(const esp_http_client_config_t *config);
esp_err_t esp_http_client_set_header(esp_http_client_handle_t client, const char *name, const char *value);
esp_err_t esp_http_client_open(esp_http_client_handle_t client, int length);
esp_err_t esp_http_client_set_timeout_ms(esp_http_client_handle_t client, int timeout_ms);
int64_t esp_http_client_fetch_headers(esp_http_client_handle_t client);
int esp_http_client_get_status_code(esp_http_client_handle_t client);
int esp_http_client_read(esp_http_client_handle_t client, char *dest, int length);
bool esp_http_client_is_complete_data_received(esp_http_client_handle_t client);
void esp_http_client_cleanup(esp_http_client_handle_t client);

http_result_t mock_response(const char *url, int timeout_ms);
void check_http(void);
