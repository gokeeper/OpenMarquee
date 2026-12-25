#include "artwork.h"
#include "screenscraper.h"
#include "board.h"
#include "config.h"
#include "font.h"
#include "mister.h"
#include "mister_usb.h"
#include "panel.h"
#include "portal.h"

#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <time.h>
#include "driver/usb_serial_jtag.h"
#include "driver/usb_serial_jtag_vfs.h"
#include "esp_app_desc.h"
#include "esp_chip_info.h"
#include "esp_check.h"
#include "esp_flash.h"
#include "esp_heap_caps.h"
#include "esp_netif_sntp.h"
#include "esp_psram.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "nvs_flash.h"

enum { WIFI_SETUP, WIFI_JOINING, WIFI_ONLINE, WIFI_RETRY, WIFI_ERROR };
enum { SOURCE_WAITING, SOURCE_UNAVAILABLE, SOURCE_PENDING, SOURCE_MENU, SOURCE_GAME, SOURCE_USB_WAIT };
enum { PANEL_SETUP, PANEL_CONNECTING, PANEL_READY, PANEL_SENT, PANEL_RETRY, PANEL_ERROR };
enum { ART_WAITING, ART_TITLE, ART_CACHE, ART_LIVE };
enum { SCAN_RUNNING = -2, SCAN_FAILED = -1 };
enum { USB_LINE_SIZE = 8192 };
#define SECONDS(value) (INT64_C(1000000) * (value))

static const char *TAG = "openmarquee";
static const char *const source_labels[] = {
    "MISTER: WAITING FOR WIFI", "MISTER: UNREACHABLE", "MISTER: WAITING FOR GAME",
    "MISTER: MENU", "MISTER: PLAYING", "MISTER: WAITING FOR USB",
};
static bool diagnostic, lcd_ok, usb_ok, usb_driver;
static _Atomic bool sd_ok;
static _Atomic int wifi_state, scan_result = SCAN_RUNNING, source_state, panel_state, art_state;
static _Atomic int wifi_reason;
static _Atomic unsigned active_generation;
static TaskHandle_t panel_worker;
static QueueHandle_t art_jobs;
static SemaphoreHandle_t display_lock;
static char display_title[1025];
static frame_t *latest_frame;
static unsigned latest_revision;
static char console_line[USB_LINE_SIZE];
static char *usb_line = console_line;
static size_t line_capacity = USB_LINE_SIZE;

typedef struct { game_t game; unsigned generation; } artwork_job_t;

typedef struct {
    usb_source_t source;
    game_t previous;
    artwork_job_t job;
    char line[USB_SNAPSHOT_CAPACITY];
} usb_receiver_t;

static usb_receiver_t *receiver;

static void wifi_event(void *arg, esp_event_base_t base, int32_t event, void *data)
{
    (void)arg;
    if (base == IP_EVENT && event == IP_EVENT_STA_GOT_IP) {
        const ip_event_got_ip_t *ip = data;
        wifi_state = WIFI_ONLINE;
        printf("Wi-Fi PASS. IP " IPSTR "\n", IP2STR(&ip->ip_info.ip));
    } else if (base == WIFI_EVENT && event == WIFI_EVENT_STA_DISCONNECTED) {
        const wifi_event_sta_disconnected_t *disconnected = data;
        wifi_reason = disconnected->reason;
        wifi_state = WIFI_RETRY;
    }
}

static esp_err_t wifi_init(void)
{
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_RETURN_ON_ERROR(esp_netif_init(), TAG, "netif");
    ESP_RETURN_ON_ERROR(esp_event_loop_create_default(), TAG, "event loop");
    if (!esp_netif_create_default_wifi_sta()) return ESP_ERR_NO_MEM;
    ESP_RETURN_ON_ERROR(esp_wifi_init(&init), TAG, "Wi-Fi init");
    ESP_RETURN_ON_ERROR(esp_wifi_set_storage(WIFI_STORAGE_RAM), TAG, "Wi-Fi storage");
    ESP_RETURN_ON_ERROR(esp_event_handler_register(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED,
                                                    wifi_event, NULL), TAG, "Wi-Fi events");
    ESP_RETURN_ON_ERROR(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event, NULL),
                        TAG, "IP events");
    wifi_config_t config = {
        .sta = {
            .threshold.authmode = *device_config->wifi_password ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN,
            .pmf_cfg = {.capable = true},
        },
    };
    memcpy(config.sta.ssid, device_config->wifi_ssid, strlen(device_config->wifi_ssid));
    memcpy(config.sta.password, device_config->wifi_password, strlen(device_config->wifi_password));
    ESP_RETURN_ON_ERROR(esp_wifi_set_mode(WIFI_MODE_STA), TAG, "Wi-Fi station");
    ESP_RETURN_ON_ERROR(esp_wifi_set_config(WIFI_IF_STA, &config), TAG, "Wi-Fi config");
    ESP_RETURN_ON_ERROR(portal_prepare(diagnostic && !device_config->panel_set &&
                                       !*device_config->wifi_ssid), TAG, "setup Wi-Fi");
    ESP_RETURN_ON_ERROR(esp_wifi_start(), TAG, "Wi-Fi start");
    if (!*device_config->wifi_ssid) return ESP_OK;
    if (*device_config->ss_devid && !device_config->downloads_paused) {
        esp_sntp_config_t clock = ESP_NETIF_SNTP_DEFAULT_CONFIG("pool.ntp.org");
        esp_err_t error = esp_netif_sntp_init(&clock);
        if (error != ESP_OK) ESP_LOGW(TAG, "Could not start SNTP (%s)", esp_err_to_name(error));
    }
    wifi_state = WIFI_RETRY;
    return ESP_OK;
}

static void wifi_service(void)
{
    if (!*device_config->wifi_ssid) return;
    static int64_t retry_at, join_until;
    const int64_t now = esp_timer_get_time();
    if (wifi_state == WIFI_JOINING && now >= join_until) {
        esp_wifi_disconnect();
        wifi_state = WIFI_RETRY;
    }
    if (wifi_state == WIFI_RETRY && !portal_hotspot() && now >= retry_at) {
        retry_at = now + SECONDS(5);
        join_until = now + SECONDS(25);
        wifi_state = WIFI_JOINING;
        if (esp_wifi_connect() != ESP_OK) wifi_state = WIFI_RETRY;
    }
}

static unsigned take_frame(frame_t *frame, unsigned already_sent)
{
    unsigned revision = 0;
    xSemaphoreTake(display_lock, portMAX_DELAY);
    if (latest_frame->length && latest_revision != already_sent) {
        frame->length = latest_frame->length;
        memcpy(frame->png, latest_frame->png, frame->length);
        revision = latest_revision;
    }
    xSemaphoreGive(display_lock);
    return revision;
}

static void publish_frame(const artwork_job_t *job, const frame_t *frame, int state)
{
    xSemaphoreTake(display_lock, portMAX_DELAY);
    if (job->generation == active_generation) {
        latest_frame->length = frame->length;
        memcpy(latest_frame->png, frame->png, frame->length);
        ++latest_revision;
        art_state = state;
    }
    xSemaphoreGive(display_lock);
}

// The same task owns NimBLE for normal display, setup scans and test frames.
enum { JOB_IDLE, JOB_SCAN, JOB_TEST };
static _Atomic int panel_job;
static uint8_t test_address[6];
static panel_candidate_t *candidates;
static SemaphoreHandle_t panel_lock;
static const char *panel_result = "idle";

bool app_panel_request(const uint8_t *address)
{
    if (!panel_worker || !panel_lock || !candidates) return false;
    xSemaphoreTake(panel_lock, portMAX_DELAY);
    bool available = panel_job == JOB_IDLE;
    bool already_scanning = !address && panel_job == JOB_SCAN;
    if (available) {
        if (address) memcpy(test_address, address, sizeof(test_address));
        else scan_result = SCAN_RUNNING;
        panel_result = address ? "testing" : "scanning";
        panel_job = address ? JOB_TEST : JOB_SCAN;
        xTaskNotifyGive(panel_worker);
    }
    xSemaphoreGive(panel_lock);
    return available || already_scanning;
}

void app_panel_results(cJSON *status)
{
    if (!panel_lock) return;
    xSemaphoreTake(panel_lock, portMAX_DELAY);
    cJSON_AddStringToObject(status, "job", panel_result);
    cJSON *list = cJSON_AddArrayToObject(status, "devices");
    if (panel_job != JOB_SCAN) {
        for (int i = 0; i < scan_result; ++i) {
            cJSON *entry = cJSON_CreateObject();
            cJSON_AddStringToObject(entry, "name", candidates[i].name);
            cJSON_AddStringToObject(entry, "address", candidates[i].address);
            cJSON_AddNumberToObject(entry, "rssi", candidates[i].rssi);
            cJSON_AddItemToArray(list, entry);
        }
    }
    xSemaphoreGive(panel_lock);
}

static void panel_setup_job(frame_t *frame)
{
    const char *result;
    panel_disconnect();
    if (panel_job == JOB_SCAN) {
        puts("BLE scan started (5 seconds)");
        int found = panel_scan(candidates);
        scan_result = found;
        if (found < 0) puts("BLE FAIL. Scan did not complete.");
        else printf("BLE %s. %d candidate(s).\n", found ? "PASS" : "NO DEVICES", found);
        result = found < 0 ? "scan_failed" : "scanned";
    } else {
        static const game_t sample = {.title = "OPENMARQUEE", .system = "arcade"};
        bool sent = artwork_title(frame, &sample) && panel_connect(test_address) &&
                    panel_send(frame->png, frame->length);
        result = sent ? "sent" : "test_failed";
        if (sent) vTaskDelay(pdMS_TO_TICKS(2500));
        panel_disconnect();
    }
    xSemaphoreTake(panel_lock, portMAX_DELAY);
    panel_result = result;
    panel_job = JOB_IDLE;
    xSemaphoreGive(panel_lock);
}

static void panel_task(void *unused)
{
    (void)unused;
    frame_t *send_frame = heap_caps_malloc(sizeof(*send_frame), MALLOC_CAP_SPIRAM);
    if (!send_frame) {
        panel_state = PANEL_ERROR;
        panel_worker = NULL;
        vTaskDelete(NULL);
        return;
    }

    unsigned delay = 1;
    while (true) {
        if (panel_job != JOB_IDLE) {
            panel_setup_job(send_frame);
            delay = 1;
        }
        if (diagnostic || !device_config->panel_set) {
            ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
            continue;
        }
        panel_state = PANEL_CONNECTING;
        panel_disconnect();
        if (panel_connect(device_config->panel_address)) {
            panel_state = PANEL_READY;
            delay = 1;
            unsigned sent = 0;
            while (panel_connected() && panel_job == JOB_IDLE) {
                unsigned revision = take_frame(send_frame, sent);
                if (revision) {
                    if (!panel_send(send_frame->png, send_frame->length)) {
                        ESP_LOGW(TAG, "Panel transfer interrupted or missing acknowledgment");
                        break;
                    }
                    panel_state = PANEL_SENT;
                    sent = revision;
                }
                vTaskDelay(pdMS_TO_TICKS(200));
            }
        }
        panel_state = PANEL_RETRY;
        panel_disconnect();
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(delay * 1000));
        if (delay < 16) delay *= 2;
    }
}

static bool still_current(void *context)
{
    const artwork_job_t *job = context;
    return job->generation == active_generation;
}

static void artwork_task(void *unused)
{
    (void)unused;
    frame_t *frame = heap_caps_malloc(sizeof(*frame), MALLOC_CAP_SPIRAM);
    if (!frame) {
        vTaskDelete(NULL);
        return;
    }
    artwork_job_t job = {0};
    int64_t retry_at = 0;
    for (;;) {
        if (xQueueReceive(art_jobs, &job, pdMS_TO_TICKS(1000)) == pdTRUE) {
            if (!still_current(&job)) continue;
            cache_result_t cached = sd_ok ? artwork_read(frame, &job.game) : CACHE_MISS;
            if (cached != CACHE_MISS) {
                publish_frame(&job, frame, ART_CACHE);
                if (cached == CACHE_READY) {
                    retry_at = INT64_MAX;
                    continue;
                }
                puts("Checking for updated arcade artwork");
            } else if (artwork_title(frame, &job.game)) {
                publish_frame(&job, frame, ART_TITLE);
            }
            retry_at = 0;
        }
        int64_t now = esp_timer_get_time();
        if (!job.generation || !still_current(&job) || now < retry_at || wifi_state != WIFI_ONLINE ||
            device_config->downloads_paused || !*device_config->ss_devid || time(NULL) < 1704067200) continue;

        artwork_info_t info;
        ss_status_t result = screenscraper_lookup(&job.game, frame, &info, still_current, &job);
        if (result == SS_FOUND) {
            if (!still_current(&job)) continue;
            publish_frame(&job, frame, ART_LIVE);
            if (sd_ok && !artwork_store(frame, &job.game, &info))
                ESP_LOGW(TAG, "Could not save the artwork and attribution to microSD");
            retry_at = INT64_MAX;
        } else {
            printf("ScreenScraper %s\n", screenscraper_status());
            retry_at = esp_timer_get_time() + SECONDS(result == SS_MISS ? 600 : 30);
        }
    }
}

static bool same_game(const game_t *before, const game_t *after)
{
    if (before->state != GAME_PLAYING || strcmp(before->system, after->system) != 0) return false;
    if (*before->filename || *after->filename) return strcasecmp(before->filename, after->filename) == 0;
    return strcasecmp(before->title, after->title) == 0;
}

static void source_idle(game_t *previous, int state)
{
    if (previous->state == GAME_PLAYING) {
        xSemaphoreTake(display_lock, portMAX_DELAY);
        ++active_generation;
        xSemaphoreGive(display_lock);
    }
    previous->state = GAME_IDLE;
    source_state = state;
}

static void source_update(artwork_job_t *job, game_t *previous)
{
    if (job->game.state == GAME_UNKNOWN) {
        source_state = SOURCE_PENDING;
    } else if (job->game.state == GAME_IDLE) {
        source_idle(previous, SOURCE_MENU);
    } else {
        if (!same_game(previous, &job->game)) {
            *previous = job->game;
            xSemaphoreTake(display_lock, portMAX_DELAY);
            job->generation = ++active_generation;
            strlcpy(display_title, job->game.title, sizeof(display_title));
            art_state = ART_WAITING;
            xSemaphoreGive(display_lock);
            xQueueOverwrite(art_jobs, job);
            ESP_LOGI(TAG, "MiSTer game detected (%s)", job->game.system);
        }
        source_state = SOURCE_GAME;
    }
}

static void source_task(void *unused)
{
    (void)unused;
    game_t previous = {0};
    artwork_job_t job;
    unsigned delay = 1;
    for (;;) {
        if (wifi_state != WIFI_ONLINE) {
            source_state = SOURCE_WAITING;
            mister_reset();
            delay = 1;
        } else if (!mister_poll(&job.game)) {
            source_state = SOURCE_UNAVAILABLE;
            if (delay < 16) delay *= 2;
        } else {
            delay = 1;
            source_update(&job, &previous);
        }
        vTaskDelay(pdMS_TO_TICKS(delay * 1000));
    }
}

static const char *wifi_label(void)
{
    static const char *const labels[] = {
        "WIFI: SETUP", "WIFI: CONNECTING", "WIFI: PASS", "WIFI: RETRYING", "WIFI: FAIL",
    };
    if (receiver && wifi_state == WIFI_SETUP) return "WIFI: OFF";
    return labels[wifi_state];
}

static void screen_update(void)
{
    static char previous[7][32];
    static uint16_t previous_colors[7];
    char content[7][32] = {0};
    const char *lines[7];
    uint16_t colors[7];
    for (size_t i = 0; i < 7; ++i) {
        lines[i] = content[i];
        colors[i] = LCD_NORMAL;
    }
    snprintf(content[0], sizeof(content[0]), "OPENMARQUEE %s", diagnostic ? "DIAG" : "");
    colors[0] = LCD_MUTED;
    if (portal_screen(content)) {
        colors[2] = LCD_GOOD;
    } else if (diagnostic) {
        snprintf(content[1], sizeof(content[1]), "LCD: DRAW PASS");
        snprintf(content[2], sizeof(content[2]), "SD: %s", sd_ok ? "PASS" : "FAIL");
        snprintf(content[3], sizeof(content[3]), "USB: %s", usb_ok ? "PASS" : usb_driver ? "SEND STATUS" : "FAIL");
        snprintf(content[4], sizeof(content[4]), "%s", wifi_label());
        int scan = scan_result;
        if (scan >= 0)
            snprintf(content[5], sizeof(content[5]), "BLE: %d %s", scan, scan ? "FOUND" : "DEVICES");
        else
            snprintf(content[5], sizeof(content[5]), "BLE: %s", scan == SCAN_FAILED ? "FAIL" : "SCANNING");
        snprintf(content[6], sizeof(content[6]), "RED  GREEN  BLUE  WHITE");
        colors[1] = LCD_GOOD;
        colors[2] = sd_ok ? LCD_GOOD : LCD_ERROR;
        colors[3] = usb_ok ? LCD_GOOD : usb_driver ? LCD_MUTED : LCD_ERROR;
        colors[4] = wifi_state == WIFI_ONLINE ? LCD_GOOD :
                    wifi_state == WIFI_ERROR || wifi_state == WIFI_RETRY ? LCD_ERROR : LCD_MUTED;
        colors[5] = scan > 0 ? LCD_GOOD : scan == SCAN_RUNNING ? LCD_MUTED : LCD_ERROR;
    } else {
        static const char *const panel_labels[] = {
            "PANEL: SETUP", "PANEL: CONNECTING", "PANEL: 128X32", "PANEL: ACKNOWLEDGED",
            "PANEL: RETRYING", "PANEL: FAIL",
        };
        static const char *const art_labels[] = {"", "ART: TITLE", "ART: SD CACHE", "ART: SCREENSCRAPER"};
        int source = source_state;
        xSemaphoreTake(display_lock, portMAX_DELAY);
        const char *title = display_title;
        if (source == SOURCE_MENU) title = "MENU";
        else if (!*title) title = "WAITING FOR GAME";
        font_line(content[1], 26, &title);
        font_line(content[2], 26, &title);
        xSemaphoreGive(display_lock);
        snprintf(content[3], sizeof(content[3]), "%s", wifi_label());
        snprintf(content[4], sizeof(content[4]), "%s", source_labels[source]);
        snprintf(content[5], sizeof(content[5]), "%s", panel_labels[panel_state]);
        snprintf(content[6], sizeof(content[6]), "%s", art_labels[art_state]);
    }
    if (memcmp(previous, content, sizeof(content)) == 0 &&
        memcmp(previous_colors, colors, sizeof(colors)) == 0) return;
    lcd_ok = lcd_draw(lines, colors, diagnostic) == ESP_OK;
    if (lcd_ok) {
        memcpy(previous, content, sizeof(content));
        memcpy(previous_colors, colors, sizeof(colors));
    }
}

static void sd_test(void)
{
    esp_err_t result = sd_mount();
    if (result == ESP_OK) result = sd_check();
    sd_ok = result == ESP_OK;
    printf("SD %s (%s)\n", sd_ok ? "PASS. Write, readback, removal" : "FAIL", esp_err_to_name(result));
}

static void serial_status(void)
{
    esp_chip_info_t chip;
    esp_chip_info(&chip);
    uint32_t flash_size = 0;
    esp_flash_get_physical_size(NULL, &flash_size);
    printf("OpenMarquee firmware %s.\n", esp_app_get_description()->version);
    printf("Pocket-Dongle-S3. Chip revision %u. Flash %lu MiB. PSRAM %u MiB. Mode %s.\n",
           chip.revision, (unsigned long)(flash_size / (1024 * 1024)),
           (unsigned)(esp_psram_get_size() / (1024 * 1024)),
           diagnostic ? "diagnostics" : "standalone");
    board_report();
    printf("LCD %s. SD %s. USB PASS. %s.\n",
           lcd_ok ? "draw PASS" : "FAIL", sd_ok ? "PASS" : "FAIL", wifi_label());
    if (diagnostic) {
        printf("BLE scan count %d.\n", scan_result);
    } else {
        if (receiver)
            printf("MiSTer USB: %s. %s.\n", receiver->source.connected ? "connected" : "waiting",
                   source_labels[source_state]);
        const char *status = screenscraper_status();
        if (art_state == ART_CACHE) status = "SD cache";
        else if (art_state == ART_LIVE) status = "artwork rendered";
        else if (device_config->downloads_paused) status = "disabled";
        else if (!*device_config->ss_devid) status = "credentials missing";
        else if (wifi_state != WIFI_ONLINE) status = "waiting for Wi-Fi";
        else if (time(NULL) < 1704067200) status = "waiting for clock sync (NTP)";
        else if (source_state != SOURCE_GAME) status = "waiting for game";
        printf("ScreenScraper: %s.\n", status);
    }
    if ((wifi_state == WIFI_RETRY || wifi_state == WIFI_JOINING) && wifi_reason)
        printf("Last Wi-Fi disconnect reason %d.\n", wifi_reason);
}

static void check_usb_timeout(int64_t now)
{
    if (receiver && usb_expired(&receiver->source, now)) {
        source_idle(&receiver->previous, SOURCE_USB_WAIT);
        puts("MiSTer USB timed out. Holding the last frame.");
    }
}

static void command(char *line)
{
    usb_ok = true;
    if (strcmp(line, "OM1?") == 0) {
        puts(receiver ? "OM1 READY" : "OM1 DISABLED");
    } else if (!strncmp(line, USB_SNAPSHOT_PREFIX, sizeof(USB_SNAPSHOT_PREFIX) - 1)) {
        char *payload = line + sizeof(USB_SNAPSHOT_PREFIX) - 1;
        int64_t now = esp_timer_get_time();
        check_usb_timeout(now);
        if (receiver && usb_snapshot(&receiver->source, payload, now, &receiver->job.game)) {
            source_update(&receiver->job, &receiver->previous);
            puts("OM1 OK");
        } else {
            puts(receiver ? "OM1 INVALID" : "OM1 DISABLED");
        }
    } else if (strcmp(line, "status") == 0) {
        serial_status();
    } else if (strcmp(line, "scan") == 0 && diagnostic && panel_worker) {
        app_panel_request(NULL);
    } else if (strcmp(line, "setup") == 0) {
        portal_open();
    } else if (strcmp(line, "sd") == 0 && diagnostic) {
        sd_test();
    } else if (strncmp(line, "config ", 7) == 0) {
        cJSON *patch = cJSON_ParseWithOpts(line + 7, NULL, true);
        bool saved = config_apply(patch);
        cJSON_Delete(patch);
        puts(saved ? "Configuration saved. Send reboot to apply." : "Configuration rejected.");
    } else if (strcmp(line, "clear") == 0) {
        puts(config_clear() == ESP_OK ? "Settings cleared. Send reboot to apply." :
                                        "Could not clear settings.");
    } else if (strcmp(line, "reboot") == 0) {
        puts("Rebooting.");
        fflush(stdout);
        vTaskDelay(pdMS_TO_TICKS(100));
        esp_restart();
    } else {
        puts("Commands: status | setup | scan | sd | config {JSON} | clear | reboot");
    }
    memset(usb_line, 0, line_capacity);
}

static void serial_poll(void)
{
    static size_t used;
    static bool discard;
    uint8_t data[128];
    int count = usb_serial_jtag_read_bytes(data, sizeof(data), pdMS_TO_TICKS(100));
    for (int i = 0; i < count; ++i) {
        uint8_t c = data[i];
        if (c == '\r' || c == '\n') {
            if (discard) puts("Command too long or contains a control character.");
            else if (used) {
                usb_line[used] = 0;
                command(usb_line);
            }
            used = 0;
            discard = false;
        } else if (discard) {
            continue;
        } else if (c == 8 || c == 127) {
            if (used) --used;
        } else if ((c < 32 && c != '\t') || used >= line_capacity - 1) {
            discard = true;
        } else {
            usb_line[used++] = c;
        }
    }
}

void app_main(void)
{
    usb_serial_jtag_driver_config_t usb_config = {.rx_buffer_size = 8192, .tx_buffer_size = 2048};
    usb_driver = usb_serial_jtag_driver_install(&usb_config) == ESP_OK;
    if (usb_driver) usb_serial_jtag_vfs_use_driver();
    setvbuf(stdout, NULL, _IOLBF, 0);

    esp_err_t error = nvs_flash_init();
    if (error == ESP_OK) error = config_load();
    if (error != ESP_OK) ESP_LOGE(TAG, "Could not load settings (%s)", esp_err_to_name(error));
    diagnostic = device_config->source == SOURCE_NONE;

    board_report();
    lcd_ok = lcd_init() == ESP_OK;
    bool lcd_initialized = lcd_ok;
    if (lcd_initialized && diagnostic) {
        const char *lines[] = {"OPENMARQUEE DIAG", "LCD: STARTED", "CHECKING SD AND BLE",
                               "USB: SEND STATUS", "", "", ""};
        const uint16_t colors[] = {LCD_MUTED, LCD_GOOD, LCD_MUTED, LCD_MUTED,
                                   LCD_NORMAL, LCD_NORMAL, LCD_NORMAL};
        lcd_draw(lines, colors, true);
    }
    sd_test();
    if (error == ESP_OK) {
        if (wifi_init() != ESP_OK) wifi_state = WIFI_ERROR;
    } else {
        wifi_state = WIFI_ERROR;
    }

    bool tasks_ready = diagnostic;
    bool usb_source = device_config->source == SOURCE_USB;
    if (!diagnostic) {
        latest_frame = heap_caps_calloc(1, sizeof(*latest_frame), MALLOC_CAP_SPIRAM);
        display_lock = xSemaphoreCreateMutex();
        art_jobs = xQueueCreate(1, sizeof(artwork_job_t));
        if (usb_source) source_state = SOURCE_USB_WAIT;
        if (latest_frame && display_lock && art_jobs &&
            xTaskCreate(artwork_task, "artwork", 14000, NULL, 4, NULL) == pdPASS &&
            (usb_source || xTaskCreate(source_task, "mister", 12000, NULL, 5, NULL) == pdPASS)) {
            if (usb_source && usb_driver) {
                receiver = heap_caps_calloc(1, sizeof(*receiver), MALLOC_CAP_SPIRAM);
                if (receiver) {
                    usb_line = receiver->line;
                    line_capacity = sizeof(receiver->line);
                }
            }
            tasks_ready = !usb_source || receiver;
        }
        if (!tasks_ready) {
            source_state = SOURCE_UNAVAILABLE;
            panel_state = PANEL_ERROR;
            ESP_LOGE(TAG, "Could not start standalone workers");
        }
    }
    if (tasks_ready) {
        panel_lock = xSemaphoreCreateMutex();
        candidates = heap_caps_calloc(MAX_SCAN_DEVICES, sizeof(*candidates), MALLOC_CAP_SPIRAM);
        if (!panel_lock || !candidates || panel_init() != ESP_OK ||
            xTaskCreate(panel_task, "ipixel", 8192, NULL, 4, &panel_worker) != pdPASS) {
            scan_result = SCAN_FAILED;
            panel_state = PANEL_ERROR;
            ESP_LOGE(TAG, "Could not start BLE worker");
        }
    }

    if (diagnostic) app_panel_request(NULL);
    if (wifi_state != WIFI_ERROR && portal_start() != ESP_OK)
        ESP_LOGW(TAG, "Web setup unavailable");
    puts("OpenMarquee ready. Send status or help over USB.");
    for (;;) {
        portal_poll();
        wifi_service();
        check_usb_timeout(esp_timer_get_time());
        if (lcd_initialized && (diagnostic || display_lock)) screen_update();
        if (usb_driver) serial_poll();
        else vTaskDelay(pdMS_TO_TICKS(100));
    }
}

bool app_preview(frame_t *frame)
{
    return latest_frame && display_lock && take_frame(frame, 0) != 0;
}

void app_status(cJSON *status)
{
    static const char *const panel[] = {
        "Not set", "Connecting", "Connected", "Acknowledged", "Retrying", "Unavailable",
    };
    static const char *const art[] = {"Waiting", "Title", "SD cache", "ScreenScraper"};
    int source = source_state;
    cJSON_AddStringToObject(status, "version", esp_app_get_description()->version);
    cJSON_AddStringToObject(status, "wifi", wifi_label() + 6);
    cJSON_AddStringToObject(status, "mister", diagnostic ? "SETUP" : source_labels[source] + 8);
    cJSON_AddStringToObject(status, "panel", panel[panel_state]);
    cJSON_AddBoolToObject(status, "sd", sd_ok);
    if (display_lock) {
        xSemaphoreTake(display_lock, portMAX_DELAY);
        cJSON_AddStringToObject(status, "game", source == SOURCE_GAME ? display_title : "");
        cJSON_AddNumberToObject(status, "revision", latest_revision);
        cJSON_AddStringToObject(status, "art", art[art_state]);
        xSemaphoreGive(display_lock);
    }
    cJSON_AddStringToObject(status, "scraper", *device_config->ss_devid && !device_config->downloads_paused ?
                            screenscraper_status() : "Disabled");
}
