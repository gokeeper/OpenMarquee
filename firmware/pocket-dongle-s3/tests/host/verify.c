#include "artwork.h"
#include "screenscraper.h"
#include "config.h"
#include "esp_http_client.h"
#include "esp_timer.h"
#include "mister_usb.h"
#include "screenscraper_parse.h"

#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "jpeg_decoder.h"

static const device_config_t config = {.ss_devid = "fake+dev", .ss_devpassword = "fake&pass"};
const device_config_t *const device_config = &config;
static const game_t example = {
    .state = GAME_PLAYING, .system = "arcade", .title = "Galaga & Friends (Midway, Set 1)",
    .filename = "Galaga & Friends (World).mra",
};
static unsigned requests;
static size_t image_len;
static uint8_t *image_bytes;

// The host suite drives the PNG path with libpng. The target uses Espressif's JPEG component.
esp_err_t esp_jpeg_decode(esp_jpeg_image_cfg_t *cfg, esp_jpeg_image_output_t *image)
{
    (void)cfg;
    (void)image;
    return -1;
}

static uint8_t *read_file(const char *path, size_t *length)
{
    FILE *file = fopen(path, "rb");
    assert(file);
    assert(fseek(file, 0, SEEK_END) == 0);
    long size = ftell(file);
    assert(size >= 0);
    rewind(file);
    uint8_t *data = calloc(size + 1, 1);
    assert(data && fread(data, 1, size, file) == (size_t)size);
    assert(fclose(file) == 0);
    *length = size;
    return data;
}

static void save_file(const char *path, const frame_t *frame)
{
    FILE *file = fopen(path, "wb");
    assert(file);
    assert(fwrite(frame->png, 1, frame->length, file) == frame->length);
    assert(fclose(file) == 0);
}

http_result_t mock_response(const char *url, int timeout_ms)
{
    if (strstr(url, "jeuInfos.php")) {
        assert(timeout_ms == 35000 && strstr(url, "systemeid=75&") && strstr(url, "romtype=rom&"));
        assert(!strstr(url, "recherche=") && !strstr(url, ".mra"));
        if (strstr(url, "romnom=absent.zip")) return (http_result_t){.status = 404};
        if (strstr(url, "romnom=blocked.zip")) return (http_result_t){.status = 429};
        const char mock[] =
            "{\"response\":{\"jeu\":{\"id\":37377,\"systeme\":{\"id\":6},"
            "\"rom\":{\"romfilename\":\"SF2CE.ZIP\"},\"roms\":[{\"romfilename\":\"other.zip\"}],"
            "\"medias\":[{\"type\":\"marquee\"}]}}}";
        return (http_result_t){.data = (uint8_t *)strdup(mock), .length = sizeof(mock) - 1, .status = 200};
    }
    if (strstr(url, "systemeid=6&jeuid=37377&")) {
        assert(strstr(url, "media=marquee"));
        image_bytes = read_file("input.png", &image_len);
        return (http_result_t){.data = image_bytes, .length = image_len, .status = 200};
    }
    if (strstr(url, "recherche=Fallback")) {
        ++requests;
        return (http_result_t){.status = 404};
    }
    bool metadata = strstr(url, "jeuRecherche.php") != NULL;
    assert(timeout_ms == (metadata ? 18000 : 30000));
    assert(strncmp(url, "https://api.screenscraper.fr/api2/", sizeof("https://api.screenscraper.fr/api2/") - 1) == 0);
    assert(strstr(url, "devid=fake%2Bdev") && strstr(url, "devpassword=fake%26pass"));
    if (metadata) assert(strstr(url, requests == 8 ? "systemeid=3" : "systemeid=75"));
    assert(!strstr(url, "ignored.invalid"));
    if (!metadata)
        assert(strstr(url, "maxwidth=512&maxheight=256&outputformat=png"));
    switch (++requests) {
    case 1: {
        assert(strstr(url, "jeuRecherche.php") && strstr(url, "recherche=Galaga%20%26%20Friends"));
        const char first[] =
            "{\"response\":{\"ssuser\":{\"maxrequestsperdmin\":\"10\"},\"jeux\":["
            "{\"id\":1,\"systeme\":{\"id\":168},\"noms\":{\"us\":\"Galaga & Friends\"},"
            "\"ignored\":\"";
        const char last[] =
            "\"},"
            "{\"id\":1,\"systeme\":{\"id\":3},\"noms\":{\"us\":\"Galaga & Friends\"}},"
            "{\"id\":2,\"systeme\":{\"id\":155},\"noms\":{\"us\":\"Galaga  & Friends  \"},"
            "\"medias\":[{\"type\":\"marquee\"},"
            "{\"type\":\"wheel\",\"region\":\"jp\",\"url\":\"https://ignored.invalid/pic\"},"
            "{\"type\":\"wheel\",\"region\":\"us\"}]}]}}";
        size_t padding = 2300 * 1024;
        size_t size = sizeof(first) - 1 + padding + sizeof(last);
        uint8_t *mock = malloc(size);
        assert(mock);
        memcpy(mock, first, sizeof(first) - 1);
        memset(mock + sizeof(first) - 1, 'x', padding);
        memcpy(mock + sizeof(first) - 1 + padding, last, sizeof(last));
        return (http_result_t){.data = mock, .length = size - 1, .status = 200};
    }
    case 2:
        assert(strstr(url, "systemeid=155"));
        assert(strstr(url, "mediaJeu.php") && strstr(url, "jeuid=2") && strstr(url, "media=marquee"));
        return (http_result_t){.status = 404};
    case 3:
        assert(strstr(url, "media=wheel%28jp%29"));
        image_bytes = read_file("narrow.png", &image_len);
        return (http_result_t){.data = image_bytes, .length = image_len, .status = 200};
    case 4:
        image_bytes = read_file("input.png", &image_len);
        assert(strstr(url, "systemeid=155"));
        assert(strstr(url, "media=wheel%28us%29"));
        return (http_result_t){.data = image_bytes, .length = image_len, .status = 200};
    case 5:
        mock_time_us += 2000000; // Retry-After starts when the response arrives.
        return (http_result_t){.status = 429, .retry_after = 45};
    case 6: {
        const char mock[] = "{\"response\":{\"jeux\":[]}}";
        return (http_result_t){.data = (uint8_t *)strdup(mock), .length = sizeof(mock) - 1, .status = 200};
    }
    case 7: {
        assert(metadata && strstr(url, "&recherche=Tenchi%20wo%20Kurau%20II"));
        assert(!strstr(url, "Sekiheki"));
        const char mock[] =
            "{\"response\":{\"jeux\":["
            "{\"id\":1,\"systeme\":{\"id\":6},\"nom\":\"Tenchi wo Kurau II\"},"
            "{\"id\":44111,\"systeme\":{\"id\":6},\"noms\":["
            "{\"region\":\"wor\",\"text\":\"Warriors of Fate\"},"
            "{\"region\":\"jp\",\"text\":\"Tenchi wo Kurau II: Sekiheki no Tatakai\"}],"
            "\"medias\":[{\"type\":\"wheel\",\"region\":\"jp\"},{\"type\":\"marquee\"}]}]}}";
        return (http_result_t){.data = (uint8_t *)strdup(mock), .length = sizeof(mock) - 1, .status = 200};
    }
    case 8:
        assert(!metadata && strstr(url, "systemeid=6&jeuid=44111&"));
        assert(strstr(url, "media=marquee"));
        return (http_result_t){.data = image_bytes, .length = image_len, .status = 200};
    case 9: {
        const char mock[] =
            "{\"response\":{\"jeux\":[{\"id\":33,\"systeme\":{\"id\":3},\"nom\":\"Example\","
            "\"medias\":[{\"type\":\"marquee\"},{\"type\":\"wheel\",\"region\":\"jp\"},"
            "{\"type\":\"wheel\",\"region\":\"us\"}]}]}}";
        return (http_result_t){.data = (uint8_t *)strdup(mock), .length = sizeof(mock) - 1, .status = 200};
    }
    case 10:
        assert(strstr(url, "media=wheel%28jp%29"));
        image_bytes = read_file("narrow.png", &image_len);
        return (http_result_t){.data = image_bytes, .length = image_len, .status = 200};
    case 11: {
        const char mock[] = "Erreur de login";
        return (http_result_t){.data = (uint8_t *)strdup(mock), .length = sizeof(mock) - 1, .status = 200};
    }
    default:
        assert(!"Unexpected ScreenScraper request");
        return (http_result_t){0};
    }
}

static bool active(void *unused)
{
    (void)unused;
    return true;
}

static void check_sets(void)
{
    frame_t frame;
    artwork_info_t info;
    game_t game = {.system = "arcade", .arcade_rom = "sf2ce.zip", .title = "Fallback"};
    assert(screenscraper_lookup(&game, &frame, &info, active, NULL) == SS_FOUND);
    assert(requests == 0 && info.game_id == 37377 && !strcmp(info.media, "marquee"));
    strcpy(game.arcade_rom, "other.zip");
    assert(screenscraper_lookup(&game, &frame, &info, active, NULL) == SS_MISS);
    assert(requests == 1);
    strcpy(game.arcade_rom, "absent.zip");
    assert(screenscraper_lookup(&game, &frame, &info, active, NULL) == SS_MISS);
    assert(requests == 2);
    strcpy(game.arcade_rom, "blocked.zip");
    assert(screenscraper_lookup(&game, &frame, &info, active, NULL) == SS_UNAVAILABLE);
    assert(requests == 2 && !strcmp(screenscraper_status(), "rate limited"));
    const char wrong[] = "{\"response\":{\"jeu\":{\"systeme\":{\"id\":3},\"id\":7,"
        "\"rom\":{\"romfilename\":\"sf2ce.zip\"},\"medias\":[{\"type\":\"marquee\"}]}}}";
    assert(ss_rom_metadata(wrong, strlen(wrong), "sf2ce.zip").game_id == 0);
}

static void check_champion_edition(void)
{
    const char title[] = "Street Fighter II' Champion Edition (World 920513)";
    const char catalog[] = "Street Fighter II' : Champion Edition";
    const char other[] = "{\"response\":{\"jeux\":["
        "{\"id\":37378,\"systeme\":{\"id\":6},\"nom\":\"Street Fighter II' : Hyper Fighting\"},"
        "{\"id\":42982,\"systeme\":{\"id\":6},\"nom\":\"Street Fighter II : The World Warrior\"}]}}";
    const char result[] = "{\"response\":{\"jeux\":[{\"id\":37377,\"systeme\":{\"id\":6},"
        "\"noms\":[{\"text\":\"Street Fighter 2' - Champion Edition\"},"
        "{\"text\":\"Street Fighter II' : Champion Edition\"}],\"medias\":[{\"type\":\"marquee\"}]}]}}";
    char term[sizeof(catalog)];
    char query[sizeof(title)];
    ss_search_title(title, 75, query, sizeof(query));
    assert(!strcmp(query, "Street Fighter II' Champion Edition"));
    strcpy(term, query);
    ss_prepare_search(term, sizeof(term) - 1, 75);
    assert(!strcmp(term, query)); // No room for the separator.
    ss_prepare_search(term, sizeof(term), 75);
    assert(!strcmp(term, catalog));
    ss_prepare_search(term, sizeof(term), 75);
    assert(!strcmp(term, catalog));
    assert(ss_metadata(other, strlen(other), title, query, 75).game_id == 0);
    ss_match_t match = ss_metadata(result, strlen(result), title, query, 75);
    assert(match.game_id == 37377 && match.system_id == 6 && match.media == (1u << SS_MARQUEE));
}

static void simulate_artwork(void)
{
    check_champion_edition();
    artwork_info_t image;
    frame_t frame;
    mock_time_us = 0;
    assert(screenscraper_lookup(&example, &frame, &image, active, NULL) == SS_FOUND);
    assert(image.game_id == 2 && strcmp(image.media, "wheel(us)") == 0);
    assert(artwork_store(&frame, &example, &image));
    save_file("rendered.png", &frame);
    assert(artwork_title(&frame, &example));
    save_file("title.png", &frame);
    game_t title = {.system = "arcade", .title = "Galaga (Midway, Set 1)"};
    assert(artwork_title(&frame, &title));
    frame_t cleaned;
    strcpy(title.title, "Galaga");
    assert(artwork_title(&cleaned, &title));
    assert(frame.length == cleaned.length && !memcmp(frame.png, cleaned.png, frame.length));

    const int64_t second = 1000000;
    mock_time_us = second;
    assert(screenscraper_lookup(&example, &frame, &image, active, NULL) == SS_UNAVAILABLE);
    mock_time_us = 47 * second;
    assert(screenscraper_lookup(&example, &frame, &image, active, NULL) == SS_UNAVAILABLE);
    assert(requests == 5);
    assert(!strcmp(screenscraper_status(), "rate limited"));
    mock_time_us = 48 * second;
    assert(screenscraper_lookup(&example, &frame, &image, active, NULL) == SS_MISS);
    assert(!strcmp(screenscraper_status(), "no unique match"));
    game_t wofj = {.system = "arcade",
                   .title = "Tenchi wo Kurau II Sekiheki no Tatakai (Japan 921031)"};
    image_bytes = read_file("input.png", &image_len);
    mock_time_us = 49 * second;
    assert(screenscraper_lookup(&wofj, &frame, &image, active, NULL) == SS_FOUND);
    assert(image.game_id == 44111 && !strcmp(image.media, "marquee"));
    char query[128];
    ss_search_title(wofj.title, 75, query, sizeof(query));
    assert(!strcmp(query, "Tenchi wo Kurau II Sekiheki no Tatakai"));
    ss_prepare_search(query, sizeof(query), 3);
    assert(!strcmp(query, "Tenchi wo Kurau II Sekiheki no Tatakai"));
    const char other[] = "{\"response\":{\"jeux\":[{\"id\":1,\"systeme\":{\"id\":6},"
                         "\"nom\":\"Tenchi wo Kurau II: Another Subtitle\"}]}}";
    assert(ss_metadata(other, strlen(other), wofj.title, query, 75).game_id == 0);
    ss_search_title("Game (Japan 921332)", 75, query, sizeof(query));
    assert(!strcmp(query, "Game (Japan 921332)"));
    ss_search_title("Game (Japan 921031)", 3, query, sizeof(query));
    assert(!strcmp(query, "Game (Japan 921031)"));

    mock_time_us = 50 * second;
    game_t nes = {.system = "nes", .title = "Example"};
    assert(screenscraper_lookup(&nes, &frame, &image, active, NULL) == SS_FOUND);
    assert(image.game_id == 33 && !strcmp(image.media, "wheel(jp)"));
    mock_time_us = 51 * second;
    assert(screenscraper_lookup(&example, &frame, &image, active, NULL) == SS_UNAVAILABLE);
    assert(requests == 10); // The advertised per-minute budget is exhausted.
    mock_time_us = 61 * second;
    assert(screenscraper_lookup(&example, &frame, &image, active, NULL) == SS_UNAVAILABLE);
    assert(!strcmp(screenscraper_status(), "login rejected"));
    mock_time_us = 120 * second;
    assert(screenscraper_lookup(&example, &frame, &image, active, NULL) == SS_UNAVAILABLE);
    assert(requests == 11);
}

static void check_ssh(const char *prior, const char *current, game_t *game)
{
    size_t first_size, second_size;
    uint8_t *first = read_file(prior, &first_size), *second = read_file(current, &second_size);
    mister_snapshot_t before, now;
    assert(ssh_parse((char *)first, first_size, &before));
    assert(ssh_parse((char *)second, second_size, &now));
    assert(!ssh_parse((char *)second, second_size - 1, &now));
    assert(ssh_parse((char *)second, second_size, &now));
    ssh_stable(&before, &now, game);
    free(first);
    free(second);
}

static void check_usb(const char *first, const char *second, game_t *game)
{
    usb_source_t source = {0};
    char *payload = strdup(first);
    assert(usb_snapshot(&source, payload, 1, game));
    assert(game->state == GAME_UNKNOWN);
    free(payload);

    char invalid[][8] = {"", "0", "ff", "00zz", "000000"};
    for (size_t i = 0; i < sizeof(invalid) / sizeof(invalid[0]); ++i)
        assert(!usb_snapshot(&source, invalid[i], 2, game));
    char oversized[MISTER_MAX_WIRE * 2 + 3];
    memset(oversized, '0', sizeof(oversized) - 1);
    oversized[sizeof(oversized) - 1] = 0;
    assert(!usb_snapshot(&source, oversized, 2, game));
    assert(source.last_us == 1);

    payload = strdup(second);
    assert(usb_snapshot(&source, payload, 3, game));
    free(payload);
    assert(!usb_expired(&source, 2 + USB_LINK_TIMEOUT_US));
    assert(usb_expired(&source, 3 + USB_LINK_TIMEOUT_US));
    assert(!source.connected);
    game_t resumed;
    payload = strdup(second);
    assert(usb_snapshot(&source, payload, 4 + USB_LINK_TIMEOUT_US, &resumed));
    assert(resumed.state == GAME_UNKNOWN);
    free(payload);
}

static void check_protocol(void)
{
    const uint8_t first[] = {0x0f, 0x30, 2, 0, 0, 0x64, 0x30, 0, 0, 0x78, 0x56, 0x34, 0x12, 0, 0};
    const uint8_t final[] = {0x73, 0, 2, 0, 2, 0x64, 0x30, 0, 0, 0x78, 0x56, 0x34, 0x12, 0, 0};
    uint8_t header[IPIXEL_HEADER_SIZE];
    ipixel_header(header, 12388, 0x12345678, 12288, false);
    assert(memcmp(header, first, sizeof(first)) == 0);
    ipixel_header(header, 12388, 0x12345678, 100, true);
    assert(memcmp(header, final, sizeof(final)) == 0);
    assert(ipixel_ack((const uint8_t[]){5, 0, 0, 0, 1}, 5) == IPIXEL_WINDOW_ACK);
    assert(ipixel_ack((const uint8_t[]){5, 0, 0, 0, 3}, 5) == (IPIXEL_WINDOW_ACK | IPIXEL_FINAL_ACK));
    assert(ipixel_ack((const uint8_t[]){5, 0, 0, 0, 2}, 5) == 0);
    assert(ipixel_dimensions_ok((const uint8_t[]){8, 0, 0, 0, 134}, 5));
    assert(ipixel_dimensions_ok((const uint8_t[]){8, 0, 0, 0, 140}, 5));
    assert(!ipixel_dimensions_ok((const uint8_t[]){8, 0, 0, 0, 129}, 5));
}

int main(int argc, char **argv)
{
    assert(argc >= 2);
    game_t game = {0};
    if (strcmp(argv[1], "monitor") == 0) {
        size_t size;
        uint8_t *payload = read_file(argv[2], &size);
        bool parsed = monitor_parse((char *)payload, size, &game);
        free(payload);
        if (!parsed) return 2;
    } else if (strcmp(argv[1], "ssh") == 0) {
        check_ssh(argv[2], argv[3], &game);
    } else if (strcmp(argv[1], "usb") == 0) {
        check_usb(argv[2], argv[3], &game);
    } else if (strcmp(argv[1], "http") == 0) {
        check_http();
        return 0;
    } else if (strcmp(argv[1], "sets") == 0) {
        check_sets();
        return 0;
    } else if (strcmp(argv[1], "artwork") == 0) {
        simulate_artwork();
        return 0;
    } else if (!strcmp(argv[1], "cache") || !strcmp(argv[1], "legacy")) {
        frame_t frame;
        assert(requests == 0);
        cache_result_t expected = !strcmp(argv[1], "legacy") ? CACHE_UPGRADE : CACHE_READY;
        assert(artwork_read(&frame, &example) == expected);
        save_file("cached.png", &frame);
        return 0;
    } else if (strcmp(argv[1], "corrupt-cache") == 0) {
        frame_t frame;
        assert(!artwork_read(&frame, &example));
        return 0;
    } else {
        assert(strcmp(argv[1], "protocol") == 0);
        check_protocol();
        return 0;
    }
    printf("%d\n%s\n%s\n%s\n%s\n", game.state, game.system, game.title, game.filename, game.arcade_rom);
    return 0;
}
