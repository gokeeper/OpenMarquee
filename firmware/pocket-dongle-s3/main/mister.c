#include "mister.h"
#include "config.h"
#include "http.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "libssh2.h"
#include "lwip/netdb.h"
#include "lwip/sockets.h"
#include "mbedtls/sha256.h"

extern const char snapshot_command[] asm("_binary_mister_command_txt_start");

static const char *TAG = "mister";
static int connection = -1;
static LIBSSH2_SESSION *session;
static LIBSSH2_CHANNEL *channel;
static bool ssh_initialized;
static bool previous_valid;
static mister_snapshot_t *previous;
static mister_snapshot_t *next;
static char *wire;

static bool wait_socket(int direction, int64_t deadline)
{
    int64_t remaining = deadline - esp_timer_get_time();
    if (remaining <= 0) return false;
    struct timeval timeout = {.tv_sec = remaining / 1000000, .tv_usec = remaining % 1000000};
    fd_set read, write;
    FD_ZERO(&read);
    FD_ZERO(&write);
    if (direction != LIBSSH2_SESSION_BLOCK_OUTBOUND) FD_SET(connection, &read);
    if (direction != LIBSSH2_SESSION_BLOCK_INBOUND) FD_SET(connection, &write);
    return select(connection + 1, &read, &write, NULL, &timeout) > 0;
}

static bool wait_ssh(int64_t deadline)
{
    return wait_socket(libssh2_session_block_directions(session), deadline);
}

static int connect_socket(int64_t deadline)
{
    char port[6];
    snprintf(port, sizeof(port), "%u", device_config->ssh_port);
    struct addrinfo hints = {.ai_family = AF_INET, .ai_socktype = SOCK_STREAM};
    struct addrinfo *addresses = NULL;
    if (getaddrinfo(device_config->ssh_host, port, &hints, &addresses) != 0) return -1;
    for (const struct addrinfo *addr = addresses; addr; addr = addr->ai_next) {
        connection = socket(addr->ai_family, addr->ai_socktype, addr->ai_protocol);
        if (connection < 0) continue;
        if (fcntl(connection, F_SETFL, O_NONBLOCK) == 0) {
            if (connect(connection, addr->ai_addr, addr->ai_addrlen) == 0) break;
            if (errno == EINPROGRESS && wait_socket(LIBSSH2_SESSION_BLOCK_OUTBOUND, deadline)) {
                int error;
                socklen_t size = sizeof(error);
                if (getsockopt(connection, SOL_SOCKET, SO_ERROR, &error, &size) == 0 && !error) break;
            }
        }
        close(connection);
        connection = -1;
    }
    freeaddrinfo(addresses);
    return connection;
}

void mister_reset(void)
{
    if (connection >= 0) shutdown(connection, SHUT_RDWR);
    if (session) libssh2_session_free(session);
    if (connection >= 0) {
        close(connection);
        connection = -1;
    }
    channel = NULL;
    session = NULL;
    previous_valid = false;
}

#define RETRY_SSH(result, operation, deadline) \
    do { \
        result = (operation); \
    } while (result == LIBSSH2_ERROR_EAGAIN && wait_ssh(deadline))

static bool ssh_open(int64_t deadline)
{
    if (!ssh_initialized) {
        if (libssh2_init(0) != 0) return false;
        ssh_initialized = true;
    }
    if (connect_socket(deadline) < 0) return false;
    session = libssh2_session_init();
    if (!session) return false;
    libssh2_session_set_blocking(session, 0);
    const char *key_type = device_config->ssh_host_key_type;
    const char *algorithms = NULL;
    if (strcmp(key_type, "rsa") == 0) algorithms = "rsa-sha2-512,rsa-sha2-256";
    else if (strcmp(key_type, "ecdsa") == 0)
        algorithms = "ecdsa-sha2-nistp256,ecdsa-sha2-nistp384,ecdsa-sha2-nistp521";
    if (algorithms && libssh2_session_method_pref(session, LIBSSH2_METHOD_HOSTKEY, algorithms))
        return false;
    int error;
    RETRY_SSH(error, libssh2_session_handshake(session, connection), deadline);
    if (error) {
        ESP_LOGW(TAG, "SSH handshake failed (%d)", error);
        return false;
    }
    size_t hostkey_length = 0;
    const char *hostkey = libssh2_session_hostkey(session, &hostkey_length, NULL);
    uint8_t fingerprint[32];
    if (!hostkey || mbedtls_sha256((const unsigned char *)hostkey, hostkey_length, fingerprint, 0) ||
        memcmp(fingerprint, device_config->ssh_sha256, sizeof(fingerprint)) != 0) {
        ESP_LOGW(TAG, "SSH host key does not match the provisioned fingerprint");
        return false;
    }

    const char *user = device_config->ssh_user;
    const char *key = device_config->ssh_key;
    if (*key) {
        RETRY_SSH(error, libssh2_userauth_publickey_frommemory(session, user, strlen(user), NULL, 0,
                                                              key, strlen(key), NULL), deadline);
    } else {
        RETRY_SSH(error, libssh2_userauth_password(session, user, device_config->ssh_password),
                  deadline);
    }
    if (error) {
        ESP_LOGW(TAG, "SSH authentication failed (%d)", error);
        return false;
    }
    do {
        channel = libssh2_channel_open_session(session);
    } while (!channel && libssh2_session_last_errno(session) == LIBSSH2_ERROR_EAGAIN &&
             wait_ssh(deadline));
    if (!channel) return false;
    RETRY_SSH(error, libssh2_channel_handle_extended_data2(channel, LIBSSH2_CHANNEL_EXTENDED_DATA_IGNORE),
              deadline);
    if (error) return false;
    RETRY_SSH(error, libssh2_channel_exec(channel, snapshot_command), deadline);
    return error == 0;
}

static bool ssh_read(int64_t deadline, game_t *game)
{
    if (!previous) previous = heap_caps_malloc(sizeof(*previous), MALLOC_CAP_SPIRAM);
    if (!next) next = heap_caps_malloc(sizeof(*next), MALLOC_CAP_SPIRAM);
    if (!wire) wire = heap_caps_malloc(MISTER_MAX_WIRE, MALLOC_CAP_SPIRAM);
    if (!previous || !next || !wire || (!channel && !ssh_open(deadline))) return false;
    const char request[] = "snapshot\n";
    size_t sent = 0;
    while (sent < sizeof(request) - 1) {
        ssize_t count;
        RETRY_SSH(count, libssh2_channel_write(channel, request + sent, sizeof(request) - 1 - sent), deadline);
        if (count <= 0) return false;
        sent += count;
    }
    size_t used = 0, fields = 0;
    while (fields < MISTER_FIELDS * 2 && used < MISTER_MAX_WIRE && esp_timer_get_time() < deadline) {
        ssize_t count;
        RETRY_SSH(count, libssh2_channel_read(channel, wire + used, MISTER_MAX_WIRE - used), deadline);
        if (count <= 0) return false;
        for (size_t i = 0; i < (size_t)count; ++i)
            if (!wire[used + i]) ++fields;
        used += count;
    }
    if (fields != MISTER_FIELDS * 2 || !ssh_parse(wire, used, next)) return false;
    if (previous_valid) ssh_stable(previous, next, game);
    mister_snapshot_t *swap = previous;
    previous = next;
    next = swap;
    previous_valid = true;
    return true;
}

static bool monitor_read(game_t *game)
{
    char url[sizeof(device_config->monitor_url) + 20];
    size_t size = strlen(device_config->monitor_url);
    while (size && device_config->monitor_url[size - 1] == '/') --size;
    snprintf(url, sizeof(url), "%.*s/status/snapshot", (int)size, device_config->monitor_url);
    http_result_t response = http_get(url, 64 * 1024, false, 3000);
    bool ok = response.data && monitor_parse((const char *)response.data, response.length, game);
    free(response.data);
    return ok;
}

bool mister_poll(game_t *game)
{
    *game = (game_t){0};
    if (device_config->source == SOURCE_MONITOR) return monitor_read(game);
    if (device_config->source != SOURCE_SSH) return false;
    if (ssh_read(esp_timer_get_time() + 4000000, game)) return true;
    mister_reset();
    return false;
}
