#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

#ifndef SD_ROOT
#define SD_ROOT "/sd"
#endif

enum { LCD_NORMAL = 0xffff, LCD_GOOD = 0x07e0, LCD_ERROR = 0xf800, LCD_MUTED = 0x9d1f };

void board_report(void);
esp_err_t lcd_init(void);
esp_err_t lcd_draw(const char *const lines[7], const uint16_t colors[7], bool diagnostic);
esp_err_t sd_mount(void);
esp_err_t sd_check(void);
