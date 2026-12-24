#include "artwork.h"
#include "board.h"
#include "font.h"
#include "screenscraper_parse.h"

#include <ctype.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include "cJSON.h"
#include "esp_heap_caps.h"
#include "esp_rom_crc.h"
#include "jpeg_decoder.h"
#include "mbedtls/sha256.h"
#include "png.h"

#define CACHE_DIR SD_ROOT "/openmarquee"
#define RGB_SIZE (FRAME_WIDTH * FRAME_HEIGHT * 3)
#define MAX_ART_PIXELS (1024 * 1024)

typedef struct {
    uint8_t *pixels;
    unsigned width, height, channels;
} raster_t;

static bool size_allowed(unsigned width, unsigned height)
{
    return width > 0 && height > 0 && width <= 4096 && height <= 4096 &&
           width * height <= MAX_ART_PIXELS;
}

static bool png_decode(const uint8_t *bytes, size_t length, raster_t *raster)
{
    png_image image = {.version = PNG_IMAGE_VERSION};
    if (!png_image_begin_read_from_memory(&image, bytes, length) ||
        !size_allowed(image.width, image.height)) {
        png_image_free(&image);
        return false;
    }
    image.format = PNG_FORMAT_RGBA;
    uint8_t *pixels = heap_caps_malloc(PNG_IMAGE_SIZE(image), MALLOC_CAP_SPIRAM);
    bool ok = pixels && png_image_finish_read(&image, NULL, pixels, 0, NULL);
    if (ok) *raster = (raster_t){pixels, image.width, image.height, 4};
    else free(pixels);
    png_image_free(&image);
    return ok;
}

static bool jpeg_decode(uint8_t *bytes, size_t length, raster_t *raster)
{
    // Read the bounded baseline frame header before allocating or calling TJpgDec.
    unsigned width = 0, height = 0;
    for (size_t offset = 2; offset + 4 <= length;) {
        if (bytes[offset++] != 0xff) return false;
        while (offset < length && bytes[offset] == 0xff) ++offset;
        if (offset + 3 > length) return false;
        uint8_t marker = bytes[offset++];
        size_t segment = (bytes[offset] << 8) | bytes[offset + 1];
        if (segment < 2 || segment > length - offset) return false;
        if (marker == 0xc0) {
            if (segment < 8) return false;
            height = (bytes[offset + 3] << 8) | bytes[offset + 4];
            width = (bytes[offset + 5] << 8) | bytes[offset + 6];
            break;
        }
        if (marker == 0xda || marker == 0xd9) return false;
        offset += segment;
    }
    if (!size_allowed(width, height)) return false;
    esp_jpeg_image_cfg_t config = {
        .indata = bytes, .indata_size = length, .out_format = JPEG_IMAGE_FORMAT_RGB888,
        .outbuf_size = width * height * 3,
    };
    esp_jpeg_image_output_t image;
    config.outbuf = heap_caps_malloc(config.outbuf_size, MALLOC_CAP_SPIRAM);
    if (!config.outbuf) return false;
    if (esp_jpeg_decode(&config, &image) != ESP_OK || image.width != width || image.height != height) {
        free(config.outbuf);
        return false;
    }
    *raster = (raster_t){config.outbuf, image.width, image.height, 3};
    return true;
}

static bool encode(frame_t *frame, const uint8_t *rgb)
{
    png_image image = {
        .version = PNG_IMAGE_VERSION, .width = FRAME_WIDTH, .height = FRAME_HEIGHT,
        .format = PNG_FORMAT_RGB,
    };
    png_alloc_size_t size = sizeof(frame->png);
    bool ok = png_image_write_to_memory(&image, frame->png, &size, 0, rgb, 0, NULL);
    frame->length = ok ? size : 0;
    png_image_free(&image);
    return ok;
}

static void text_pixel(void *target, int x, int y, uint16_t gray)
{
    if (x < 0 || x >= FRAME_WIDTH || y < 0 || y >= FRAME_HEIGHT) return;
    uint8_t *pixel = (uint8_t *)target + 3 * (y * FRAME_WIDTH + x);
    memset(pixel, gray, 3);
}

bool artwork_title(frame_t *frame, const game_t *game)
{
    char title[sizeof(game->title)];
    ss_search_title(game->title, ss_system_id(game->system), title, sizeof(title));
    uint8_t *rgb = heap_caps_calloc(1, RGB_SIZE, MALLOC_CAP_SPIRAM);
    if (!rgb) return false;
    char first[22], second[22];
    const char *rest = title;
    size_t length = font_line(first, sizeof(first), &rest);
    if (*rest && length) {
        // Keep words together when a title can fit across two lines.
        char *space = strrchr(first, ' ');
        if (space && space != first && *rest != ' ' && first[length - 1] != ' ') {
            *space = 0;
            length = strlen(first);
            rest = title;
            font_line(first, length + 1, &rest);
        }
        while (*rest == ' ') ++rest;
        size_t second_length = font_line(second, sizeof(second), &rest);
        if (*rest && second_length >= 3) memset(second + second_length - 3, '.', 3);
        font_draw(text_pixel, rgb, first, (FRAME_WIDTH - (int)length * 6 + 1) / 2, 6, 1, 255);
        font_draw(text_pixel, rgb, second, (FRAME_WIDTH - (int)second_length * 6 + 1) / 2, 19, 1, 255);
    } else {
        int scale = length <= 10 ? 2 : 1;
        int x = (FRAME_WIDTH - (int)length * 6 * scale + scale) / 2;
        int y = (FRAME_HEIGHT - 7 * scale) / 2;
        font_draw(text_pixel, rgb, first, x, y, scale, 255);
    }
    bool ok = encode(frame, rgb);
    free(rgb);
    return ok;
}

static unsigned sample_channel(const raster_t *image, unsigned x, unsigned y, unsigned channel)
{
    const uint8_t *pixel = image->pixels + (y * image->width + x) * image->channels;
    return image->channels == 4 ? (pixel[channel] * pixel[3] + 127) / 255 : pixel[channel];
}

static bool fit(const raster_t *image, uint8_t *rgb, bool *wide)
{
    unsigned min_x = 0, min_y = 0, max_x = image->width, max_y = image->height;
    if (image->channels == 4) {
        min_x = image->width;
        min_y = image->height;
        max_x = max_y = 0;
        for (unsigned y = 0; y < image->height; ++y) {
            for (unsigned x = 0; x < image->width; ++x) {
                if (!image->pixels[4 * (y * image->width + x) + 3]) continue;
                if (x < min_x) min_x = x;
                if (x >= max_x) max_x = x + 1;
                if (y < min_y) min_y = y;
                if (y >= max_y) max_y = y + 1;
            }
        }
        if (!max_x) return false;
    }
    unsigned art_width = max_x - min_x, art_height = max_y - min_y;
    *wide = art_width >= 3 * art_height;
    unsigned width = FRAME_WIDTH, height = FRAME_HEIGHT;
    if (art_width * height > art_height * width) height = art_height * width / art_width;
    else width = art_width * height / art_height;
    if (!width) width = 1;
    if (!height) height = 1;
    unsigned left = (FRAME_WIDTH - width) / 2, top = (FRAME_HEIGHT - height) / 2;

    // Use a bounded area average and composite transparent pixels on black.
    for (unsigned y = 0; y < height; ++y) {
        unsigned sy = min_y + y * art_height / height;
        unsigned ey = min_y + (y + 1) * art_height / height;
        if (sy == ey) ++ey;
        for (unsigned x = 0; x < width; ++x) {
            unsigned sx = min_x + x * art_width / width;
            unsigned ex = min_x + (x + 1) * art_width / width;
            if (sx == ex) ++ex;
            uint8_t *pixel = rgb + ((top + y) * FRAME_WIDTH + left + x) * 3;
            for (unsigned channel = 0; channel < 3; ++channel) {
                unsigned total = 0;
                for (unsigned row = sy; row < ey; ++row)
                    for (unsigned col = sx; col < ex; ++col)
                        total += sample_channel(image, col, row, channel);
                pixel[channel] = total / ((ey - sy) * (ex - sx));
            }
        }
    }
    return true;
}

render_result_t artwork_render(frame_t *frame, uint8_t *data, size_t length)
{
    raster_t raster;
    bool decoded = false;
    if (length >= 8 && png_sig_cmp(data, 0, 8) == 0)
        decoded = png_decode(data, length, &raster);
    else if (length >= 2 && data[0] == 0xff && data[1] == 0xd8)
        decoded = jpeg_decode(data, length, &raster);
    if (!decoded) return RENDER_FAILED;
    bool wide = false;
    uint8_t *rgb = heap_caps_calloc(1, RGB_SIZE, MALLOC_CAP_SPIRAM);
    bool ok = rgb && fit(&raster, rgb, &wide) && encode(frame, rgb);
    free(rgb);
    free(raster.pixels);
    if (!ok) return RENDER_FAILED;
    return wide ? RENDER_WIDE : RENDER_NARROW;
}

typedef struct { char png[112], metadata[112]; } cache_paths_t;

static bool paths_for(const game_t *game, cache_paths_t *paths, bool legacy)
{
    const char *name = *game->filename ? game->filename : game->title;
    uint8_t identity[sizeof(game->system) + sizeof(game->title) + 1];
    size_t length = strlen(game->system) + 1;
    memcpy(identity, game->system, length);
    identity[length++] = *game->filename ? 'F' : 'T';
    for (; *name; ++name) identity[length++] = tolower((unsigned char)*name);
    unsigned char hash[32];
    if (mbedtls_sha256(identity, length, hash, 0) != 0) return false;
    static const char hex[] = "0123456789abcdef";
    char basename[65];
    for (size_t i = 0; i < sizeof(hash); ++i) {
        basename[i * 2] = hex[hash[i] >> 4];
        basename[i * 2 + 1] = hex[hash[i] & 15];
    }
    basename[64] = 0;
    const char *suffix = !legacy && !strcmp(game->system, "arcade") ? "-v2" : "";
    snprintf(paths->png, sizeof(paths->png), CACHE_DIR "/%s%s.png", basename, suffix);
    snprintf(paths->metadata, sizeof(paths->metadata), CACHE_DIR "/%s%s.json", basename, suffix);
    return true;
}

static size_t read_file(const char *path, void *dest, size_t capacity)
{
    FILE *file = fopen(path, "rb");
    if (!file) return 0;
    size_t size = fread(dest, 1, capacity, file);
    bool ok = fgetc(file) == EOF && !ferror(file);
    fclose(file);
    return ok ? size : 0;
}

static bool write_file(const char *path, const void *data, size_t length)
{
    FILE *file = fopen(path, "wb");
    if (!file) return false;
    bool ok = fwrite(data, 1, length, file) == length && fflush(file) == 0 &&
              fsync(fileno(file)) == 0;
    if (fclose(file) != 0) ok = false;
    return ok;
}

static cache_result_t read_cached(frame_t *frame, const game_t *game, bool legacy)
{
    cache_paths_t paths;
    if (!paths_for(game, &paths, legacy)) return CACHE_MISS;
    char metadata[384];
    size_t size = read_file(paths.metadata, metadata, sizeof(metadata) - 1);
    if (!size) return CACHE_MISS;
    metadata[size] = 0;
    cJSON *root = cJSON_ParseWithLengthOpts(metadata, size + 1, NULL, true);
    const cJSON *source = cJSON_GetObjectItemCaseSensitive(root, "source");
    const cJSON *attribution = cJSON_GetObjectItemCaseSensitive(root, "attribution");
    const cJSON *crc_text = cJSON_GetObjectItemCaseSensitive(root, "crc32");
    bool ok = cJSON_IsString(source) && strcmp(source->valuestring, "screenscraper") == 0 &&
              cJSON_IsString(attribution) && *attribution->valuestring &&
              cJSON_IsString(crc_text) && strlen(crc_text->valuestring) == 8;
    char *end = NULL;
    uint32_t crc = ok ? strtoul(crc_text->valuestring, &end, 16) : 0;
    ok = ok && *end == 0;
    const cJSON *media = cJSON_GetObjectItemCaseSensitive(root, "media");
    bool marquee = cJSON_IsString(media) && !strcmp(media->valuestring, "marquee");
    cJSON_Delete(root);
    if (!ok) return CACHE_MISS;

    size = read_file(paths.png, frame->png, sizeof(frame->png));
    if (size < 24 || crc != esp_rom_crc32_le(0, frame->png, size)) return CACHE_MISS;
    png_image image = {.version = PNG_IMAGE_VERSION};
    ok = png_image_begin_read_from_memory(&image, frame->png, size) &&
         image.width == FRAME_WIDTH && image.height == FRAME_HEIGHT;
    png_image_free(&image);
    if (!ok) return CACHE_MISS;
    frame->length = size;
    return legacy && !marquee ? CACHE_UPGRADE : CACHE_READY;
}

cache_result_t artwork_read(frame_t *frame, const game_t *game)
{
    cache_result_t result = read_cached(frame, game, false);
    // Keep the original pair intact until the new artwork is safely on disk.
    if (result == CACHE_MISS && !strcmp(game->system, "arcade"))
        return read_cached(frame, game, true);
    return result;
}

bool artwork_store(const frame_t *frame, const game_t *game, const artwork_info_t *info)
{
    cache_paths_t paths;
    if (!paths_for(game, &paths, false) || (mkdir(CACHE_DIR, 0755) != 0 && errno != EEXIST)) return false;
    char attribution[384];
    int length = snprintf(attribution, sizeof(attribution),
                          "{\"source\":\"screenscraper\","
                          "\"attribution\":\"ScreenScraper and contributors\","
                          "\"url\":\"https://www.screenscraper.fr/gameinfos.php?gameid=%d\","
                          "\"media\":\"%s\",\"crc32\":\"%08lx\"}\n",
                          info->game_id, info->media,
                          (unsigned long)esp_rom_crc32_le(0, frame->png, frame->length));
    if (length <= 0 || (size_t)length >= sizeof(attribution)) return false;
    const char *png_temp = CACHE_DIR "/write.png.tmp", *meta_temp = CACHE_DIR "/write.json.tmp";
    bool ok = write_file(png_temp, frame->png, frame->length) &&
              write_file(meta_temp, attribution, length);
    if (ok) {
        // Publish metadata last. A partial replacement fails the CRC check on the next read.
        unlink(paths.metadata);
        unlink(paths.png);
        ok = rename(png_temp, paths.png) == 0 && rename(meta_temp, paths.metadata) == 0;
    }
    unlink(png_temp);
    unlink(meta_temp);
    return ok;
}
