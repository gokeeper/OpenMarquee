idf_component_register(
    SRCS app.c artwork.c board.c config.c font.c http.c mister.c mister_parse.c mister_usb.c
         panel.c panel_protocol.c screenscraper.c screenscraper_parse.c portal.c
    EMBED_TXTFILES setup.html
    INCLUDE_DIRS "."
    PRIV_REQUIRES bt esp_driver_gpio esp_driver_spi esp_driver_sdspi esp_http_server mdns
                  esp_driver_usb_serial_jtag esp_app_format esp_event esp_http_client esp_netif
                  esp_psram esp_timer esp_wifi fatfs json mbedtls nvs_flash sdmmc spi_flash)

# Embed the fixed read-only command directly from the Linux source.
set(ssh_source "${CMAKE_CURRENT_SOURCE_DIR}/../../../src/openmarquee/sources/mister_ssh.py")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${ssh_source}")
file(READ "${ssh_source}" ssh_source_text)
set(command_marker [=[_READ_COMMAND = r"""]=])
string(FIND "${ssh_source_text}" "${command_marker}" start)
if(start EQUAL -1)
    message(FATAL_ERROR "Cannot find the Linux MiSTer snapshot command")
endif()
string(LENGTH "${command_marker}" marker_size)
math(EXPR start "${start} + ${marker_size}")
string(SUBSTRING "${ssh_source_text}" ${start} -1 command_and_tail)
string(FIND "${command_and_tail}" [=["""]=] end)
if(end LESS 1)
    message(FATAL_ERROR "Cannot find the end of the Linux MiSTer snapshot command")
endif()
string(SUBSTRING "${command_and_tail}" 0 ${end} ssh_command)
set(command_file "${CMAKE_CURRENT_BINARY_DIR}/mister-command.txt")
file(CONFIGURE OUTPUT "${command_file}" CONTENT "${ssh_command}" @ONLY)
target_add_binary_data(${COMPONENT_LIB} "${command_file}" TEXT)

target_add_binary_data(${COMPONENT_LIB}
    "${CMAKE_CURRENT_SOURCE_DIR}/../../../src/openmarquee/artwork/screenscraper-arcade-systems.txt"
    TEXT)
