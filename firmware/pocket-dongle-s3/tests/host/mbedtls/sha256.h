#pragma once
#include <openssl/sha.h>
#define mbedtls_sha256(bytes, length, out, is224) (SHA256(bytes, length, out) == NULL)
