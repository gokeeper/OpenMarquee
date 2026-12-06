#pragma once
#include <zlib.h>
#define esp_rom_crc32_le(crc, bytes, size) crc32(crc, bytes, size)
