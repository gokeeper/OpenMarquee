#include "portal.h"
#include "board.h"
#include "config.h"

#include <stdatomic.h>
#include <dirent.h>
#include <sys/stat.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "driver/gpio.h"
#include "esp_check.h"
#include "esp_http_server.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "esp_vfs_fat.h"
#include "esp_wifi.h"
#include "mdns.h"
#include "lwip/sockets.h"

#define AP_NAME "OpenMarquee-Setup"
#define WINDOW_US (INT64_C(15) * 60 * 1000000)
#define BOOT GPIO_NUM_0
static const char *TAG = "setup";
static char password[13], lan_code[11];
static bool ready;
static _Atomic bool hotspot;
static int64_t close_at, show_until;
static _Atomic bool lan_enabled, restart_pending;
static esp_netif_t *ap;

static void random_code(char *code, size_t size)
{
    const char alphabet[] = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
    for (size_t i = 0; i + 1 < size; ++i) code[i] = alphabet[esp_random() & 31];
    code[size - 1] = 0;
}

esp_err_t portal_prepare(bool open)
{
    ap = esp_netif_create_default_wifi_ap();
    if (!ap) return ESP_ERR_NO_MEM;
    // Configure WPA2 before the AP can broadcast, even when enabled later.
    random_code(password, sizeof(password));
    wifi_config_t config = {.ap = {
        .ssid = AP_NAME, .channel = 1, .authmode = WIFI_AUTH_WPA2_PSK, .max_connection = 2,
    }};
    memcpy(config.ap.password, password, sizeof(password));
    ESP_RETURN_ON_ERROR(esp_wifi_set_mode(WIFI_MODE_APSTA), TAG, "AP mode");
    ESP_RETURN_ON_ERROR(esp_wifi_set_config(WIFI_IF_AP, &config), TAG, "AP config");
    if (!open) ESP_RETURN_ON_ERROR(esp_wifi_set_mode(WIFI_MODE_STA), TAG, "STA mode");
    hotspot = open;
    return ESP_OK;
}

bool portal_hotspot(void)
{
    return hotspot;
}

void portal_open(void)
{
    if (!ready || esp_wifi_set_mode(WIFI_MODE_APSTA) != ESP_OK) {
        puts("Web setup unavailable.");
        return;
    }
    hotspot = true;
    close_at = esp_timer_get_time() + WINDOW_US;
    puts("Setup hotspot active. See LCD for connection details.");
}

void portal_poll(void)
{
    static int64_t pressed, restart_at;
    static bool held;
    int64_t now = esp_timer_get_time();
    if (restart_pending) {
        if (!restart_at) restart_at = now + 1200000;
        if (now >= restart_at && gpio_get_level(BOOT)) esp_restart();
    }
    if (!ready) {
        if (hotspot && esp_wifi_set_mode(WIFI_MODE_STA) == ESP_OK) hotspot = false;
        return;
    }
    if (gpio_get_level(BOOT) == 0) {
        if (!pressed) pressed = now;
        if (!held && now - pressed >= 5000000) {
            held = true;
            portal_open();
        }
    } else if (pressed) {
        if (!held && !hotspot && now - pressed >= 50000) {
            show_until = now + 60000000;
            close_at = now + WINDOW_US;
            lan_enabled = true;
        }
        pressed = 0;
        held = false;
    }
    if (now >= close_at) {
        lan_enabled = false;
        if (hotspot && esp_wifi_set_mode(WIFI_MODE_STA) == ESP_OK) hotspot = false;
    }
}

bool portal_screen(char lines[7][32])
{
    if (!ready) return false;
    if (hotspot) {
        strcpy(lines[0], "OPENMARQUEE SETUP");
        strcpy(lines[1], "JOIN WI-FI");
        strcpy(lines[2], AP_NAME);
        snprintf(lines[3], 32, "PASSWORD: %s", password);
        strcpy(lines[4], "OPEN IN BROWSER");
        strcpy(lines[5], "HTTP://192.168.4.1");
        strcpy(lines[6], "USE PASSWORD AS CODE");
        return true;
    }
    if (show_until <= esp_timer_get_time()) return false;
    esp_netif_ip_info_t ip = {0};
    esp_netif_get_ip_info(esp_netif_get_handle_from_ifkey("WIFI_STA_DEF"), &ip);
    strcpy(lines[0], "OPENMARQUEE WEB");
    if (ip.ip.addr) {
        strcpy(lines[1], "HTTP://OPENMARQUEE.LOCAL");
        snprintf(lines[2], 32, "HTTP://" IPSTR, IP2STR(&ip.ip));
        snprintf(lines[3], 32, "CODE: %s", lan_code);
    } else {
        strcpy(lines[1], "WI-FI OFFLINE");
    }
    strcpy(lines[5], "HOLD BOOT 5 SEC");
    strcpy(lines[6], "FOR SETUP HOTSPOT");
    return true;
}

static esp_err_t json_reply(httpd_req_t *req, cJSON *root)
{
    char *text = cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    if (!text) return httpd_resp_send_500(req);
    httpd_resp_set_type(req, "application/json");
    esp_err_t error = httpd_resp_sendstr(req, text);
    cJSON_free(text);
    return error;
}

// Only these non-secret fields are returned. Blank password inputs keep NVS values.
static cJSON *settings(void)
{
    const device_config_t *c = device_config;
    cJSON *out = cJSON_CreateObject();
    cJSON_AddStringToObject(out, "source", c->source == SOURCE_SSH ? "ssh" :
                            c->source == SOURCE_MONITOR ? "monitor" : "usb");
    cJSON_AddStringToObject(out, "wifi_ssid", c->wifi_ssid);
    cJSON_AddBoolToObject(out, "open", *c->wifi_ssid && !*c->wifi_password);
    cJSON_AddStringToObject(out, "monitor_url", c->monitor_url);
    cJSON_AddStringToObject(out, "ssh_host", c->ssh_host);
    cJSON_AddStringToObject(out, "ssh_user", c->ssh_user);
    cJSON_AddNumberToObject(out, "ssh_port", c->ssh_port);
    cJSON_AddStringToObject(out, "ssh_host_key_type", c->ssh_host_key_type);
    cJSON_AddBoolToObject(out, "key", *c->ssh_key != 0);
    cJSON_AddBoolToObject(out, "scraper", *c->ss_devid != 0);
    cJSON_AddBoolToObject(out, "downloads", *c->ss_devid && !c->downloads_paused);
    cJSON_AddBoolToObject(out, "account", *c->ss_user != 0);
    cJSON_AddBoolToObject(out, "pin", memcmp(c->ssh_sha256, (uint8_t[32]){0}, 32) != 0);
    if (c->panel_set) {
        const uint8_t *p = c->panel_address;
        char mac[18];
        snprintf(mac, sizeof(mac), "%02X:%02X:%02X:%02X:%02X:%02X",
                 p[0], p[1], p[2], p[3], p[4], p[5]);
        cJSON_AddStringToObject(out, "panel_address", mac);
    }
    return out;
}

static esp_err_t busy(httpd_req_t *req)
{
    httpd_resp_set_status(req, "503 Service Unavailable");
    return httpd_resp_sendstr(req, "Busy");
}

static esp_err_t networks(httpd_req_t *req)
{
    wifi_scan_config_t scan = {.scan_time.active = {.min = 30, .max = 90}};
    if (esp_wifi_scan_start(&scan, true) != ESP_OK)
        return busy(req);
    uint16_t count = 24;
    wifi_ap_record_t *records = calloc(count, sizeof(*records));
    if (!records || esp_wifi_scan_get_ap_records(&count, records) != ESP_OK) {
        esp_wifi_clear_ap_list();
        free(records);
        return httpd_resp_send_500(req);
    }
    cJSON *list = cJSON_CreateArray();
    for (int i = 0; i < count; ++i) {
        const char *ssid = (const char *)records[i].ssid;
        if (!*ssid) continue;
        bool duplicate = false;
        for (int j = 0; j < i; ++j)
            if (!strcmp(ssid, (const char *)records[j].ssid)) duplicate = true;
        if (duplicate) continue;
        cJSON *entry = cJSON_CreateObject();
        cJSON_AddStringToObject(entry, "ssid", ssid);
        cJSON_AddNumberToObject(entry, "rssi", records[i].rssi);
        cJSON_AddBoolToObject(entry, "open", records[i].authmode == WIFI_AUTH_OPEN);
        cJSON_AddItemToArray(list, entry);
    }
    free(records);
    return json_reply(req, list);
}

static cJSON *read_object(httpd_req_t *req)
{
    size_t length = req->content_len;
    if (!length || length > 8192) return NULL;
    char *body = malloc(length + 1);
    if (!body) return NULL;
    size_t used = 0;
    while (used < length) {
        int n = httpd_req_recv(req, body + used, length - used);
        if (n <= 0) break;
        used += n;
    }
    body[used] = 0;
    cJSON *obj = NULL;
    if (used == length && !memchr(body, 0, length) && !strstr(body, "\\u0000"))
        obj = cJSON_ParseWithOpts(body, NULL, true);
    memset(body, 0, length);
    free(body);
    if (!cJSON_IsObject(obj)) {
        cJSON_Delete(obj);
        return NULL;
    }
    return obj;
}

static esp_err_t update(httpd_req_t *req)
{
    cJSON *body = read_object(req);
    if (!body) {
        httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Invalid request");
        return ESP_FAIL;
    }
    bool ok;
    if (!strcmp(req->uri, "/api/panel")) {
        cJSON *field = cJSON_GetObjectItemCaseSensitive(body, "address");
        uint8_t address[6];
        ok = field ? parse_panel_address(cJSON_GetStringValue(field), address) &&
                     app_panel_request(address) : app_panel_request(NULL);
    } else if (!strcmp(req->uri, "/api/save")) {
        const char *source = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(body, "source"));
        ok = source && strcmp(source, "none") && config_apply(body);
        if (ok) restart_pending = true;
    } else ok = false;
    cJSON_Delete(body);
    if (!ok) return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Request rejected");
    return httpd_resp_sendstr(req, "{}");
}

static bool authorized(httpd_req_t *req)
{
    char code[16];
    if (httpd_req_get_hdr_value_str(req, "X-OpenMarquee", code, sizeof(code)) != ESP_OK)
        return false;
    struct sockaddr_storage local = {0};
    socklen_t length = sizeof(local);
    if (getsockname(httpd_req_to_sockfd(req), (struct sockaddr *)&local, &length)) return false;
    uint32_t ip = 0;
    if (local.ss_family == AF_INET) ip = ((struct sockaddr_in *)&local)->sin_addr.s_addr;
#if CONFIG_LWIP_IPV6
    if (local.ss_family == AF_INET6) {
        struct in6_addr *v6 = &((struct sockaddr_in6 *)&local)->sin6_addr;
        if (IN6_IS_ADDR_V4MAPPED(v6)) memcpy(&ip, v6->s6_addr + 12, sizeof(ip));
    }
#endif
    esp_netif_ip_info_t info;
    if (ip && hotspot && esp_netif_get_ip_info(ap, &info) == ESP_OK && info.ip.addr == ip)
        return !strcmp(code, password);
    return lan_enabled && !strcmp(code, lan_code);
}

static void cache_usage(cJSON *out)
{
    // Bound SD work on the HTTP task even with thousands of cached titles.
    static int64_t next;
    static uint64_t bytes;
    static bool partial;
    int64_t now = esp_timer_get_time();
    if (now >= next) {
        next = now + 60000000;
        bytes = 0;
        partial = false;
        DIR *dir = opendir(SD_ROOT "/openmarquee");
        if (dir) {
            struct dirent *entry;
            while ((entry = readdir(dir))) {
                if (esp_timer_get_time() - now > 200000) {
                    partial = true;
                    break;
                }
                const char *ext = strrchr(entry->d_name, '.');
                if (!ext || (strcmp(ext, ".png") && strcmp(ext, ".json"))) continue;
                char path[320];
                snprintf(path, sizeof(path), SD_ROOT "/openmarquee/%s", entry->d_name);
                struct stat file;
                if (!stat(path, &file) && S_ISREG(file.st_mode)) bytes += file.st_size;
            }
            closedir(dir);
        }
    }
    cJSON_AddNumberToObject(out, "cache", bytes);
    cJSON_AddBoolToObject(out, "partial", partial);
}

static esp_err_t serve(httpd_req_t *req)
{
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    httpd_resp_set_hdr(req, "X-Frame-Options", "DENY");
    httpd_resp_set_hdr(req, "Content-Security-Policy",
                       "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                       "img-src blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'");
    if (!strcmp(req->uri, "/")) {
        extern const char html[] asm("_binary_setup_html_start");
        httpd_resp_set_type(req, "text/html; charset=utf-8");
        return httpd_resp_sendstr(req, html);
    }
    if (!authorized(req)) {
        httpd_resp_set_status(req, "403 Forbidden");
        httpd_resp_sendstr(req, "Use the code on the LCD");
        return ESP_FAIL;
    }
    if (restart_pending) return busy(req);
    if (!strcmp(req->uri, "/api/wifi")) {
        cJSON *body = read_object(req);
        if (!body) return ESP_FAIL;
        cJSON_Delete(body);
        return networks(req);
    }
    if (req->method == HTTP_POST) return update(req);
    if (!strcmp(req->uri, "/api/settings")) return json_reply(req, settings());
    if (!strcmp(req->uri, "/api/preview")) {
        frame_t *frame = malloc(sizeof(*frame));
        if (!frame) return httpd_resp_send_500(req);
        httpd_resp_set_type(req, "image/png");
        esp_err_t result = app_preview(frame) ?
            httpd_resp_send(req, (char *)frame->png, frame->length) : httpd_resp_send_404(req);
        free(frame);
        return result;
    }
    cJSON *out = cJSON_CreateObject();
    if (!strcmp(req->uri, "/api/panel")) app_panel_results(out);
    else {
        app_status(out);
        uint64_t total, available;
        if (cJSON_IsTrue(cJSON_GetObjectItem(out, "sd")) &&
            esp_vfs_fat_info(SD_ROOT, &total, &available) == ESP_OK) {
            cJSON_AddNumberToObject(out, "free", available);
            cJSON_AddNumberToObject(out, "total", total);
            cache_usage(out);
        }
    }
    return json_reply(req, out);
}

esp_err_t portal_start(void)
{
    gpio_config_t button = {
        .pin_bit_mask = 1ULL << BOOT, .mode = GPIO_MODE_INPUT, .pull_up_en = GPIO_PULLUP_ENABLE,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&button), TAG, "BOOT");
    random_code(lan_code, sizeof(lan_code));
    httpd_config_t config = HTTPD_DEFAULT_CONFIG();
    config.stack_size = 9216;
    config.max_open_sockets = 3;
    config.lru_purge_enable = true;
    config.recv_wait_timeout = 4;
    httpd_handle_t server;
    ESP_RETURN_ON_ERROR(httpd_start(&server, &config), TAG, "HTTP");
    static const struct { const char *path; httpd_method_t method; } routes[] = {
        {"/", HTTP_GET}, {"/api/settings", HTTP_GET}, {"/api/status", HTTP_GET},
        {"/api/preview", HTTP_GET}, {"/api/panel", HTTP_GET}, {"/api/panel", HTTP_POST},
        {"/api/wifi", HTTP_POST}, {"/api/save", HTTP_POST},
    };
    for (size_t i = 0; i < sizeof(routes) / sizeof(*routes); ++i) {
        httpd_uri_t uri = {.uri = routes[i].path, .method = routes[i].method,
                           .handler = serve};
        if (httpd_register_uri_handler(server, &uri) != ESP_OK) {
            httpd_stop(server);
            return ESP_FAIL;
        }
    }
    if (mdns_init() == ESP_OK && mdns_hostname_set("openmarquee") == ESP_OK)
        mdns_service_add("OpenMarquee", "_http", "_tcp", 80, NULL, 0);
    ready = true;
    close_at = esp_timer_get_time() + WINDOW_US;
    puts("Web setup ready. Tap BOOT for the local address or hold 5 seconds for the hotspot.");
    return ESP_OK;
}
