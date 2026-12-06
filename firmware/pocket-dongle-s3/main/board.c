#include "board.h"
#include "font.h"

#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include "driver/gpio.h"
#include "driver/sdspi_host.h"
#include "driver/spi_master.h"
#include "esp_check.h"
#include "esp_heap_caps.h"
#include "esp_random.h"
#include "esp_vfs_fat.h"
#include "sdmmc_cmd.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "board";
enum {
#ifdef CONFIG_OM_LCD_PINS_GNPE
    LCD_CLK = 1, LCD_MOSI = 3, LCD_CS = 4, LCD_DC = 2, LCD_RST = 5,
#else
    LCD_CLK = 10, LCD_MOSI = 11, LCD_CS = 12, LCD_DC = 13, LCD_RST = 14,
#endif
    LCD_WIDTH = 160, LCD_HEIGHT = 80,
};
static spi_device_handle_t lcd;
static uint16_t *pixels;
static sdmmc_card_t *card;
static bool sd_bus_ready;

void board_report(void)
{
    printf("LCD ST7735 160x80 SCLK=%d MOSI=%d CS=%d DC=%d RST=%d BL=%d "
           "offset=%d,%d MADCTL=0x%02x\n",
           LCD_CLK, LCD_MOSI, LCD_CS, LCD_DC, LCD_RST, CONFIG_OM_LCD_BL,
           CONFIG_OM_LCD_X_OFFSET, CONFIG_OM_LCD_Y_OFFSET, CONFIG_OM_LCD_MADCTL);
    printf("SD SPI CLK=%d MOSI=%d MISO=%d CS=%d\n",
           CONFIG_OM_SD_CLK, CONFIG_OM_SD_MOSI, CONFIG_OM_SD_MISO, CONFIG_OM_SD_CS);
}

static esp_err_t lcd_write(bool data, const void *bytes, size_t size)
{
    gpio_set_level(LCD_DC, data);
    spi_transaction_t transaction = {.length = size * 8, .tx_buffer = bytes};
    if (size <= sizeof(transaction.tx_data)) {
        transaction.flags = SPI_TRANS_USE_TXDATA;
        memcpy(transaction.tx_data, bytes, size);
    }
    return spi_device_polling_transmit(lcd, &transaction);
}

static esp_err_t lcd_command(uint8_t command, const void *parameters, size_t size)
{
    esp_err_t error = lcd_write(false, &command, 1);
    return error == ESP_OK && size ? lcd_write(true, parameters, size) : error;
}

esp_err_t lcd_init(void)
{
    const spi_bus_config_t bus = {
        .sclk_io_num = LCD_CLK, .mosi_io_num = LCD_MOSI, .miso_io_num = -1,
        .quadwp_io_num = -1, .quadhd_io_num = -1,
        .max_transfer_sz = LCD_WIDTH * LCD_HEIGHT * sizeof(*pixels),
    };
    const spi_device_interface_config_t device = {
        .clock_speed_hz = 20 * 1000 * 1000, .spics_io_num = LCD_CS, .queue_size = 1,
    };
    ESP_RETURN_ON_ERROR(gpio_set_direction(LCD_DC, GPIO_MODE_OUTPUT), TAG, "LCD DC");
    ESP_RETURN_ON_ERROR(gpio_set_direction(LCD_RST, GPIO_MODE_OUTPUT), TAG, "LCD reset");
#if CONFIG_OM_LCD_BL >= 0
    ESP_RETURN_ON_ERROR(gpio_set_direction(CONFIG_OM_LCD_BL, GPIO_MODE_OUTPUT), TAG, "LCD backlight");
    gpio_set_level(CONFIG_OM_LCD_BL, 1);
#endif
    gpio_set_level(LCD_RST, 0);
    vTaskDelay(pdMS_TO_TICKS(30));
    gpio_set_level(LCD_RST, 1);
    vTaskDelay(pdMS_TO_TICKS(120));
    ESP_RETURN_ON_ERROR(spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_CH_AUTO), TAG, "LCD SPI bus");
    ESP_RETURN_ON_ERROR(spi_bus_add_device(SPI2_HOST, &device, &lcd), TAG, "LCD SPI device");
    pixels = heap_caps_malloc(LCD_WIDTH * LCD_HEIGHT * sizeof(*pixels), MALLOC_CAP_DMA);
    if (!pixels) return ESP_ERR_NO_MEM;

    ESP_RETURN_ON_ERROR(lcd_command(0x11, NULL, 0), TAG, "LCD sleep out");
    vTaskDelay(pdMS_TO_TICKS(120));
    const uint8_t rgb565 = 0x05;
    const uint8_t rotation = CONFIG_OM_LCD_MADCTL;
    ESP_RETURN_ON_ERROR(lcd_command(0x3a, &rgb565, 1), TAG, "LCD color format");
    ESP_RETURN_ON_ERROR(lcd_command(0x36, &rotation, 1), TAG, "LCD rotation");
#ifdef CONFIG_OM_LCD_INVERT
    ESP_RETURN_ON_ERROR(lcd_command(0x21, NULL, 0), TAG, "LCD inversion");
#endif
    ESP_RETURN_ON_ERROR(lcd_command(0x13, NULL, 0), TAG, "LCD normal mode");
    return lcd_command(0x29, NULL, 0);
}

static void lcd_pixel(void *target, int x, int y, uint16_t color)
{
    (void)target;
    if (x >= 0 && x < LCD_WIDTH && y >= 0 && y < LCD_HEIGHT)
        pixels[y * LCD_WIDTH + x] = __builtin_bswap16(color);
}

esp_err_t lcd_draw(const char *const lines[7], const uint16_t colors[7], bool diagnostic)
{
    if (!pixels) return ESP_ERR_INVALID_STATE;
    memset(pixels, 0, LCD_WIDTH * LCD_HEIGHT * sizeof(*pixels));
    for (int row = 0; row < 7; ++row) {
        char line[26];
        const char *text = lines[row];
        font_line(line, sizeof(line), &text);
        font_draw(lcd_pixel, NULL, line, 4, 4 + row * 10, 1, colors[row]);
    }
    if (diagnostic) {
        const uint16_t swatches[] = {0xf800, 0x07e0, 0x001f, 0xffff};
        for (int x = 0; x < LCD_WIDTH; ++x)
            for (int y = 76; y < LCD_HEIGHT; ++y)
                lcd_pixel(NULL, x, y, swatches[x / 40]);
    }

    const uint8_t columns[] = {0, CONFIG_OM_LCD_X_OFFSET, 0, CONFIG_OM_LCD_X_OFFSET + LCD_WIDTH - 1};
    const uint8_t rows[] = {0, CONFIG_OM_LCD_Y_OFFSET, 0, CONFIG_OM_LCD_Y_OFFSET + LCD_HEIGHT - 1};
    ESP_RETURN_ON_ERROR(lcd_command(0x2a, columns, sizeof(columns)), TAG, "LCD columns");
    ESP_RETURN_ON_ERROR(lcd_command(0x2b, rows, sizeof(rows)), TAG, "LCD rows");
    ESP_RETURN_ON_ERROR(lcd_command(0x2c, NULL, 0), TAG, "LCD memory write");
    return lcd_write(true, pixels, LCD_WIDTH * LCD_HEIGHT * sizeof(*pixels));
}

esp_err_t sd_mount(void)
{
    if (card) return ESP_OK;
    sdmmc_host_t host = SDSPI_HOST_DEFAULT();
    host.slot = SPI3_HOST;
    host.max_freq_khz = 4000;
    const spi_bus_config_t bus = {
        .mosi_io_num = CONFIG_OM_SD_MOSI, .miso_io_num = CONFIG_OM_SD_MISO,
        .sclk_io_num = CONFIG_OM_SD_CLK, .quadwp_io_num = -1, .quadhd_io_num = -1,
        .max_transfer_sz = 4096,
    };
    if (!sd_bus_ready) {
        ESP_RETURN_ON_ERROR(spi_bus_initialize(host.slot, &bus, SPI_DMA_CH_AUTO), TAG, "SD SPI bus");
        sd_bus_ready = true;
    }
    sdspi_device_config_t slot = SDSPI_DEVICE_CONFIG_DEFAULT();
    slot.host_id = host.slot;
    slot.gpio_cs = CONFIG_OM_SD_CS;
    const esp_vfs_fat_sdmmc_mount_config_t mount = {
        .format_if_mount_failed = false, .max_files = 4,
    };
    sdmmc_card_t *mounted = NULL;
    esp_err_t error = esp_vfs_fat_sdspi_mount(SD_ROOT, &host, &slot, &mount, &mounted);
    if (error == ESP_OK) {
        card = mounted;
        sdmmc_card_print_info(stdout, card);
    }
    return error;
}

esp_err_t sd_check(void)
{
    if (!card) return ESP_ERR_INVALID_STATE;
    uint8_t sent[128], received[128], extra;
    esp_fill_random(sent, sizeof(sent));
    char path[48];
    snprintf(path, sizeof(path), SD_ROOT "/om-%08lx.tmp", (unsigned long)esp_random());
    int fd = open(path, O_WRONLY | O_CREAT | O_EXCL, 0600);
    if (fd < 0) return ESP_FAIL;
    bool ok = write(fd, sent, sizeof(sent)) == sizeof(sent) && fsync(fd) == 0;
    if (close(fd) != 0) ok = false;
    if (ok) {
        fd = open(path, O_RDONLY);
        ok = fd >= 0 && read(fd, received, sizeof(received)) == sizeof(received) &&
             read(fd, &extra, 1) == 0 && memcmp(sent, received, sizeof(sent)) == 0;
        if (fd >= 0 && close(fd) != 0) ok = false;
    }
    if (unlink(path) != 0) ok = false;
    return ok ? ESP_OK : ESP_FAIL;
}
