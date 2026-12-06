#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum { FRAME_WIDTH = 128, FRAME_HEIGHT = 32, FRAME_CAPACITY = 16384 };
enum { IPIXEL_HEADER_SIZE = 15, IPIXEL_WINDOW_SIZE = 12 * 1024 };
enum { IPIXEL_WINDOW_ACK = 1, IPIXEL_FINAL_ACK = 2 };

void ipixel_header(uint8_t header[IPIXEL_HEADER_SIZE], size_t total_size, uint32_t crc,
                   size_t window_size, bool continuation);
unsigned ipixel_ack(const uint8_t *data, size_t size);
bool ipixel_dimensions_ok(const uint8_t *data, size_t size);
