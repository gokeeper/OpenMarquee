#include "panel.h"
#include "panel_protocol.h"

#include <ctype.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include "esp_log.h"
#include "esp_rom_crc.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "host/ble_att.h"
#include "host/ble_gap.h"
#include "host/ble_gatt.h"
#include "host/ble_hs.h"
#include "host/util/util.h"
#include "nimble/nimble_port.h"
#include "nimble/nimble_port_freertos.h"
#include "os/os_mbuf.h"

enum {
    HOST_READY = 1 << 0, SCAN_DONE = 1 << 1, PEER_FOUND = 1 << 2, CONNECT_DONE = 1 << 3,
    DISCONNECTED = 1 << 4, GATT_DONE = 1 << 5, INFO_DONE = 1 << 6,
    ACK_WINDOW = 1 << 7, ACK_FINAL = 1 << 8,
};
enum { NO_LINK = BLE_HS_CONN_HANDLE_NONE };
static const char *TAG = "panel";
static EventGroupHandle_t events;
static uint8_t own_address_type;
static _Atomic uint16_t link = NO_LINK;
static ble_addr_t peer;
static uint8_t desired_address[6];
static bool diagnostic_scan;
static struct { ble_addr_t address; bool has_name; panel_candidate_t info; } devices[MAX_SCAN_DEVICES];
static int device_count;
static uint16_t write_handle, notify_end, cccd_handle;
static _Atomic uint16_t notify_handle;
static size_t gatt_status;
static _Atomic bool expecting_info;
static bool dimensions_ok;

static void list_candidate(const struct ble_gap_disc_desc *report)
{
    struct ble_hs_adv_fields fields = {0};
    bool named = ble_hs_adv_parse_fields(&fields, report->data, report->length_data) == 0 &&
                 fields.name_len > 0;
    int i = 0;
    while (i < device_count && ble_addr_cmp(&report->addr, &devices[i].address) != 0) ++i;
    if (i == device_count) {
        if (device_count == MAX_SCAN_DEVICES) return;
        devices[device_count++].address = report->addr;
    } else if (!named || devices[i].has_name) {
        return;
    }
    devices[i].has_name = named;
    char name[32] = "(unnamed)";
    if (named) {
        unsigned n = fields.name_len < sizeof(name) ? fields.name_len : sizeof(name) - 1;
        for (unsigned j = 0; j < n; ++j) name[j] = isprint(fields.name[j]) ? fields.name[j] : '?';
        name[n] = 0;
    }
    const uint8_t *a = report->addr.val;
    panel_candidate_t *info = &devices[i].info;
    info->rssi = report->rssi;
    strlcpy(info->name, name, sizeof(info->name));
    snprintf(info->address, sizeof(info->address), "%02X:%02X:%02X:%02X:%02X:%02X",
             a[5], a[4], a[3], a[2], a[1], a[0]);
    printf("BLE %02X:%02X:%02X:%02X:%02X:%02X %4d dBm %s%s\n",
           a[5], a[4], a[3], a[2], a[1], a[0], report->rssi, name,
           report->addr.type == BLE_ADDR_RANDOM ? " (random)" : "");
}

static int gap_event(struct ble_gap_event *event, void *arg)
{
    (void)arg;
    switch (event->type) {
    case BLE_GAP_EVENT_DISC:
        if (diagnostic_scan) {
            list_candidate(&event->disc);
        } else if (memcmp(desired_address, event->disc.addr.val, sizeof(desired_address)) == 0) {
            peer = event->disc.addr;
            if (ble_gap_disc_cancel() == 0) xEventGroupSetBits(events, PEER_FOUND);
        }
        break;
    case BLE_GAP_EVENT_DISC_COMPLETE:
        xEventGroupSetBits(events, SCAN_DONE);
        break;
    case BLE_GAP_EVENT_CONNECT:
        link = event->connect.status == 0 ? event->connect.conn_handle : NO_LINK;
        xEventGroupSetBits(events, CONNECT_DONE);
        break;
    case BLE_GAP_EVENT_DISCONNECT:
        link = NO_LINK;
        xEventGroupSetBits(events, DISCONNECTED);
        break;
    case BLE_GAP_EVENT_NOTIFY_RX: {
        if (event->notify_rx.conn_handle != link || event->notify_rx.attr_handle != notify_handle)
            break;
        uint8_t data[5];
        if (os_mbuf_copydata(event->notify_rx.om, 0, sizeof(data), data) != 0) break;
        if (expecting_info) {
            if (!ipixel_ack(data, sizeof(data))) {
                dimensions_ok = ipixel_dimensions_ok(data, sizeof(data));
                ESP_LOGI(TAG, "iPixel controller type 0x%02x", data[4]);
                xEventGroupSetBits(events, INFO_DONE);
            }
        } else {
            unsigned ack = ipixel_ack(data, sizeof(data));
            EventBits_t bits = 0;
            if (ack & IPIXEL_WINDOW_ACK) bits |= ACK_WINDOW;
            if (ack & IPIXEL_FINAL_ACK) bits |= ACK_FINAL;
            if (bits) xEventGroupSetBits(events, bits);
        }
        break;
    }
    default:
        break;
    }
    return 0;
}

static void host_reset(int reason)
{
    ESP_LOGW(TAG, "BLE host reset (%d)", reason);
    link = NO_LINK;
    xEventGroupClearBits(events, HOST_READY);
    xEventGroupSetBits(events, DISCONNECTED | SCAN_DONE | CONNECT_DONE);
}

static void host_sync(void)
{
    if (ble_hs_util_ensure_addr(0) == 0 && ble_hs_id_infer_auto(0, &own_address_type) == 0)
        xEventGroupSetBits(events, HOST_READY);
}

static void host_task(void *unused)
{
    (void)unused;
    nimble_port_run();
    nimble_port_freertos_deinit();
}

esp_err_t panel_init(void)
{
    events = xEventGroupCreate();
    if (!events) return ESP_ERR_NO_MEM;
    esp_err_t error = nimble_port_init();
    if (error != ESP_OK) return error;
    ble_hs_cfg.sync_cb = host_sync;
    ble_hs_cfg.reset_cb = host_reset;
    nimble_port_freertos_init(host_task);
    return ESP_OK;
}

static EventBits_t wait_bits(EventBits_t bits, unsigned timeout_ms)
{
    return xEventGroupWaitBits(events, bits, pdFALSE, pdFALSE, pdMS_TO_TICKS(timeout_ms));
}

static bool start_scan(bool diagnostic, int duration_ms)
{
    if (!(wait_bits(HOST_READY, 5000) & HOST_READY)) return false;
    diagnostic_scan = diagnostic;
    memset(devices, 0, sizeof(devices));
    device_count = 0;
    xEventGroupClearBits(events, SCAN_DONE | PEER_FOUND);
    const struct ble_gap_disc_params parameters = {
        .passive = 0, .filter_duplicates = 1,
    };
    return ble_gap_disc(own_address_type, duration_ms, &parameters, gap_event, NULL) == 0;
}

int panel_scan(panel_candidate_t *results)
{
    if (!start_scan(true, 5000)) return -1;
    if (!(wait_bits(SCAN_DONE, 6500) & SCAN_DONE)) {
        ble_gap_disc_cancel();
        return -1;
    }
    if (!(xEventGroupGetBits(events) & HOST_READY)) return -1;
    for (int i = 0; i < device_count; ++i) results[i] = devices[i].info;
    return device_count;
}

static void gatt_done(const struct ble_gatt_error *error)
{
    gatt_status = error->status;
    xEventGroupSetBits(events, GATT_DONE);
}

static bool uuid_matches(const ble_uuid_t *uuid, uint16_t short_id)
{
    if (ble_uuid_u16(uuid) == short_id) return true;
    // The same characteristic can be advertised with an expanded Bluetooth base UUID.
    const ble_uuid128_t full = BLE_UUID128_INIT(
        0xfb, 0x34, 0x9b, 0x5f, 0x80, 0x00, 0x00, 0x80,
        0x00, 0x10, 0x00, 0x00, short_id & 0xff, short_id >> 8, 0x00, 0x00);
    return ble_uuid_cmp(uuid, &full.u) == 0;
}

static int characteristic(uint16_t conn, const struct ble_gatt_error *error,
                          const struct ble_gatt_chr *chr, void *arg)
{
    (void)arg;
    if (conn != link) return 0;
    if (error->status) {
        gatt_done(error);
        return 0;
    }
    if (notify_handle && notify_end == UINT16_MAX) notify_end = chr->def_handle - 1;
    if (uuid_matches(&chr->uuid.u, 0xfa02) &&
        (chr->properties & BLE_GATT_CHR_PROP_WRITE)) write_handle = chr->val_handle;
    if (uuid_matches(&chr->uuid.u, 0xfa03) &&
        (chr->properties & BLE_GATT_CHR_PROP_NOTIFY)) {
        notify_handle = chr->val_handle;
        notify_end = UINT16_MAX;
    }
    return 0;
}

static int descriptor(uint16_t conn, const struct ble_gatt_error *error, uint16_t chr_val_handle,
                      const struct ble_gatt_dsc *dsc, void *arg)
{
    (void)arg;
    (void)chr_val_handle;
    if (conn != link) return 0;
    if (error->status) gatt_done(error);
    else if (!cccd_handle && uuid_matches(&dsc->uuid.u, 0x2902))
        cccd_handle = dsc->handle;
    return 0;
}

static int written(uint16_t conn, const struct ble_gatt_error *error,
                   struct ble_gatt_attr *attr, void *arg)
{
    (void)attr;
    (void)arg;
    if (conn == link) gatt_done(error);
    return 0;
}

static int mtu_exchanged(uint16_t conn, const struct ble_gatt_error *error, uint16_t mtu, void *arg)
{
    (void)arg;
    (void)mtu;
    if (conn == link) gatt_done(error);
    return 0;
}

static bool gatt_wait(int submitted, size_t expected, unsigned timeout_ms)
{
    if (submitted != 0) return false;
    EventBits_t bits = wait_bits(GATT_DONE | DISCONNECTED, timeout_ms);
    return (bits & GATT_DONE) && panel_connected() && gatt_status == expected;
}

static bool write_gatt(uint16_t handle, const uint8_t *data, size_t length)
{
    xEventGroupClearBits(events, GATT_DONE);
    return gatt_wait(ble_gattc_write_flat(link, handle, data, length, written, NULL), 0, 3000);
}

bool panel_connected(void)
{
    return link != NO_LINK;
}

void panel_disconnect(void)
{
    uint16_t current = link;
    if (current == NO_LINK) return;
    int rc = ble_gap_terminate(current, BLE_ERR_REM_USER_CONN_TERM);
    if (!rc || rc == BLE_HS_EALREADY) wait_bits(DISCONNECTED, 6000);
}

bool panel_connect(const uint8_t address[6])
{
    if (panel_connected()) return false;
    for (size_t i = 0; i < sizeof(desired_address); ++i)
        desired_address[i] = address[sizeof(desired_address) - i - 1];
    if (!start_scan(false, 5000)) return false;
    EventBits_t found = wait_bits(PEER_FOUND | SCAN_DONE, 6500);
    if (!(found & PEER_FOUND)) {
        ble_gap_disc_cancel();
        return false;
    }
    xEventGroupClearBits(events, CONNECT_DONE | DISCONNECTED);
    if (ble_gap_connect(own_address_type, &peer, 5000, NULL, gap_event, NULL) != 0) return false;
    if (!(wait_bits(CONNECT_DONE, 6500) & CONNECT_DONE)) {
        ble_gap_conn_cancel();
        wait_bits(CONNECT_DONE, 1000);
        return false;
    }
    if (!panel_connected()) return false;
    xEventGroupClearBits(events, GATT_DONE);
    int rc = ble_gattc_exchange_mtu(link, mtu_exchanged, NULL);
    if (rc != BLE_HS_EALREADY && !gatt_wait(rc, 0, 3000)) return false;

    write_handle = notify_handle = cccd_handle = 0;
    notify_end = UINT16_MAX;
    xEventGroupClearBits(events, GATT_DONE);
    if (!gatt_wait(ble_gattc_disc_all_chrs(link, 1, UINT16_MAX, characteristic, NULL),
                   BLE_HS_EDONE, 5000) || !write_handle || !notify_handle || notify_end <= notify_handle)
        return false;
    xEventGroupClearBits(events, GATT_DONE);
    if (!gatt_wait(ble_gattc_disc_all_dscs(link, notify_handle, notify_end, descriptor, NULL),
                   BLE_HS_EDONE, 5000) || !cccd_handle) return false;
    const uint8_t subscribe[] = {1, 0};
    if (!write_gatt(cccd_handle, subscribe, sizeof(subscribe))) return false;

    time_t now = time(NULL);
    struct tm utc = {0};
    gmtime_r(&now, &utc);
    const uint8_t query[] = {8, 0, 1, 0x80, utc.tm_hour, utc.tm_min, utc.tm_sec, 0};
    dimensions_ok = false;
    xEventGroupClearBits(events, INFO_DONE);
    expecting_info = true;
    bool ok = write_gatt(write_handle, query, sizeof(query)) &&
              (wait_bits(INFO_DONE | DISCONNECTED, 5000) & INFO_DONE) &&
              panel_connected() && dimensions_ok;
    expecting_info = false;
    if (!ok) ESP_LOGW(TAG, "Could not verify the panel is 128x32");
    return ok;
}

bool panel_send(const uint8_t *data, size_t length)
{
    if (!panel_connected() || !length || length > FRAME_CAPACITY) return false;
    uint16_t mtu = ble_att_mtu(link);
    if (mtu <= 3) return false;
    size_t chunk_size = mtu < 247 ? mtu - 3 : 244;
    uint8_t chunk[244];
    uint32_t crc = esp_rom_crc32_le(0, data, length);

    for (size_t offset = 0; offset < length;) {
        size_t window = length - offset;
        if (window > IPIXEL_WINDOW_SIZE) window = IPIXEL_WINDOW_SIZE;
        uint8_t header[IPIXEL_HEADER_SIZE];
        ipixel_header(header, length, crc, window, offset > 0);
        xEventGroupClearBits(events, ACK_WINDOW | ACK_FINAL);
        int64_t deadline = esp_timer_get_time() + 15000000;
        for (size_t sent = 0; sent < sizeof(header) + window;) {
            size_t count = 0;
            while (sent < sizeof(header) && count < chunk_size) chunk[count++] = header[sent++];
            size_t remaining = sizeof(header) + window - sent;
            size_t payload = chunk_size - count;
            if (payload > remaining) payload = remaining;
            if (payload) memcpy(chunk + count, data + offset + sent - sizeof(header), payload);
            if (esp_timer_get_time() >= deadline ||
                !write_gatt(write_handle, chunk, count + payload)) return false;
            sent += payload;
        }
        offset += window;
        EventBits_t required = offset == length ? ACK_WINDOW | ACK_FINAL : ACK_WINDOW;
        // The final notification sets both bits. A plain window ACK is insufficient there.
        EventBits_t observe = offset == length ? ACK_FINAL : ACK_WINDOW;
        if ((wait_bits(observe | DISCONNECTED, 8000) & required) != required || !panel_connected())
            return false;
    }
    return true;
}
