#pragma once

#include <stddef.h>
#include <stdint.h>

typedef void (*font_pixel)(void *, int, int, uint16_t);

size_t font_line(char *line, size_t capacity, const char **text);
void font_draw(font_pixel pixel, void *target, const char *line, int x, int y,
               int scale, uint16_t color);
