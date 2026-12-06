#include "panel_protocol.h"

static void write_le32(uint8_t *bytes, uint32_t value)
{
    for (unsigned i = 0; i < 4; ++i) bytes[i] = value >> (8 * i);
}

// iPixel Color PNG framing as documented by the pypixelcolor v0.5.0 transport.
void ipixel_header(uint8_t header[IPIXEL_HEADER_SIZE], size_t total_size, uint32_t crc,
                   size_t window_size, bool continuation)
{
    size_t length = IPIXEL_HEADER_SIZE + window_size;
    header[0] = length;
    header[1] = length >> 8;
    header[2] = 2;
    header[3] = 0;
    header[4] = continuation ? 2 : 0;
    write_le32(header + 5, total_size);
    write_le32(header + 9, crc);
    header[13] = 0;
    header[14] = 0; // Temporary display slot.
}

unsigned ipixel_ack(const uint8_t *data, size_t size)
{
    if (size < 5 || data[0] != 5) return 0;
    if (data[4] <= 1) return IPIXEL_WINDOW_ACK;
    if (data[4] == 3) return IPIXEL_WINDOW_ACK | IPIXEL_FINAL_ACK;
    return 0;
}

bool ipixel_dimensions_ok(const uint8_t *data, size_t size)
{
    // Both controller type codes map to 128 by 32 in the device-info table.
    return size >= 5 && (data[4] == 134 || data[4] == 140);
}
