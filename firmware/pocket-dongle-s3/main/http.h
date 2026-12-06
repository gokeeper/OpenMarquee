#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct {
    uint8_t *data;
    size_t length;
    int status;
    unsigned retry_after;
} http_result_t;

http_result_t http_get(const char *url, size_t limit, bool tls, int timeout_ms);
