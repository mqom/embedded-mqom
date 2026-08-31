#ifndef __EXTERNAL_COMMON_OVERRIDE_H__
#define __EXTERNAL_COMMON_OVERRIDE_H__

/* XXX: this file is used to remove the allocation related probing 
 * effect on measurements when malloc/free is heavily used ... */

/* External APIs for pausing and resuming cycles count */
extern void hal_pause_cycles(void);
extern void hal_unpause_cycles(void);

/* MQOM3 parameters */
#include "mqom3_parameters.h"
#include <string.h>
#include <stdint.h>

/* Alignment macro */
#ifdef ALIGN
#undef ALIGN
#endif
#if defined(__GNUC__)
#define ALIGN(x) __attribute__ ((aligned(x)))
#elif defined(_MSC_VER)
#define ALIGN(x) __declspec(align(x))
#elif defined(__ARMCC_VERSION)
#define ALIGN(x) __align(x)
#else
#define ALIGN(x)
#endif

/* Namespacing with the appropriate prefix */
#ifndef MQOM_NAMESPACE
#ifdef APPLY_NAMESPACE
#ifndef concat2
#define _concat2(a, b) a ## b
#define concat2(a, b) _concat2(a, b)
#endif
#define MQOM_NAMESPACE(s) concat2(APPLY_NAMESPACE, s)
#else
#define MQOM_NAMESPACE(s) s
#endif
#endif

#ifndef MQOM_PUBLIC_API_NAMESPACE
#ifdef APPLY_PUBLIC_API_NAMESPACE
#ifndef concat2
#define _concat2(a, b) a ## b
#define concat2(a, b) _concat2(a, b)
#endif
#define MQOM_PUBLIC_API_NAMESPACE(s) concat2(APPLY_PUBLIC_API_NAMESPACE, s)
#else
#define MQOM_PUBLIC_API_NAMESPACE(s) s
#endif
#endif

#if defined(MQOM3_FOR_LIBOQS)
#define USE_ENC_CTX_CLEANSING
/* Useful includes for libOQS integration */
#include <oqs/common.h>
#endif

#ifndef EMBEDDED_SRAM
#if defined(__GNUC__) && !defined(NO_EMBEDDED_SRAM_SECTION) && !(defined(__APPLE__) && defined(__MACH__))
#define EMBEDDED_SRAM __attribute__((section(".embedded_sram_tables")))
#else
#define EMBEDDED_SRAM
#endif
#endif


#if defined(MQOM3_FOR_LIBOQS) && !defined(USE_ENC_CTX_CLEANSING)
/* XXX: NOTE: for liboqs, cleansing is mandatory, we always perform it */
#define USE_ENC_CTX_CLEANSING
#endif

#if defined(USE_ENC_CTX_CLEANSING)
#define DECL_VAR(x) x = { 0 }
#else
#define DECL_VAR(x) x
#endif
/**/

/* Malloc redirection to allow for max allocation accounting */
#if (defined(BENCHMARK) || defined(BENCHMARK_CYCLES) || defined(BENCHMARK_TIME)) && !defined(MQOM3_FOR_LIBOQS) && !defined(NO_ALLOC_PROBE)
#include <stdio.h>
#include <stdlib.h>
#define MAX_TRACKED_POINTERS 1000
typedef struct {
	void *ptr;
	size_t size;
	uint8_t alive;
} living_pointer;

/* Deal with namespacing */
#define living_pointers MQOM_NAMESPACE(living_pointers)
#define alloc_peak_usage MQOM_NAMESPACE(alloc_peak_usage)

__attribute__((weak)) living_pointer living_pointers[MAX_TRACKED_POINTERS] = { 0 };

__attribute__((weak)) long int alloc_peak_usage = 0;

static void update_alloc_stats(void) {
	long int alloc_current_usage = 0;
	unsigned int i;
	for (i = 0; i < MAX_TRACKED_POINTERS; i++) {
		if (living_pointers[i].alive) {
			alloc_current_usage += living_pointers[i].size;
		}
	}
	if (alloc_current_usage > alloc_peak_usage) {
		alloc_peak_usage = alloc_current_usage;
	}
}

static inline void *mqom_malloc(size_t size) {
	void *ptr = malloc(size); // IGNORE memory-check
	hal_pause_cycles();
	if (ptr != NULL) {
		/* Find a suitable slot */
		unsigned int i;
		for (i = 0; i < MAX_TRACKED_POINTERS; i++) {
			if (!living_pointers[i].alive) {
				break;
			}
		}
		if (i == MAX_TRACKED_POINTERS) {
			/* No more space ... */
			printf("[-] WARNING: no more slots available to track malloc!\r\n");
			goto out;
		}
		living_pointers[i].alive = 1;
		living_pointers[i].ptr = ptr;
		living_pointers[i].size = size;
	}
out:
	update_alloc_stats();
	hal_unpause_cycles();
	return ptr;
}

static inline void *mqom_calloc(size_t nmemb, size_t size) {
	void *ptr = calloc(nmemb, size); // IGNORE memory-check
	hal_pause_cycles();
	size = nmemb * size;
	if (ptr != NULL) {
		/* Find a suitable slot */
		unsigned int i;
		for (i = 0; i < MAX_TRACKED_POINTERS; i++) {
			if (!living_pointers[i].alive) {
				break;
			}
		}
		if (i == MAX_TRACKED_POINTERS) {
			/* No more space ... */
			printf("[-] WARNING: no more slots available to track malloc!\r\n");
			goto out;
		}
		living_pointers[i].alive = 1;
		living_pointers[i].ptr = ptr;
		living_pointers[i].size = size;
	}
out:
	update_alloc_stats();
	hal_unpause_cycles();
	return ptr;
}

static inline void mqom_free(void *ptr, size_t len) {
	(void)len;
	hal_pause_cycles();
	if (ptr != NULL) {
		/* Find the slot */
		unsigned int i;
		for (i = 0; i < MAX_TRACKED_POINTERS; i++) {
			if (living_pointers[i].ptr == ptr) {
				if (living_pointers[i].size != len) {
					printf("[-] WARNING: internal error in malloc tracking (inconsistent length in free) ...\r\n");
					goto out;
				}
				break;
			}
		}
		if ((i == MAX_TRACKED_POINTERS) || (!living_pointers[i].alive)) {
			/* Should not happen ... */
			printf("[-] WARNING: internal error in malloc tracking (living pointer not found during free) ...\r\n");
			goto out;
		}
		living_pointers[i].alive = 0;
		living_pointers[i].ptr = NULL;
		living_pointers[i].size = 0;
	}
out:
	hal_unpause_cycles();
	free(ptr); // IGNORE memory-check
	hal_pause_cycles();
	update_alloc_stats();
	hal_unpause_cycles();
}

#define reset_alloc_usage() do { \
    memset(living_pointers, 0, MAX_TRACKED_POINTERS * sizeof(living_pointer)); \
    alloc_peak_usage = 0; \
} while(0);

#define print_alloc_usage(s) do { \
    printf("[+] Malloc stats %s: Peak Usage is %ld bytes\r\n", s, alloc_peak_usage); \
} while(0);

#elif defined(MQOM3_FOR_LIBOQS)
/* libOQS specific helpers */
#define mqom_malloc OQS_MEM_malloc
#define mqom_calloc OQS_MEM_calloc
#define mqom_free OQS_MEM_secure_free
#define reset_alloc_usage()
#define print_alloc_usage(s)

#else
#define mqom_malloc malloc // IGNORE memory-check
#define mqom_calloc calloc // IGNORE memory-check
#define mqom_free(ptr, sz) free(ptr) // IGNORE memory-check
#define reset_alloc_usage()
#define print_alloc_usage(s)
#endif

/* Cleaning function */
#if defined(MQOM3_FOR_LIBOQS)
#define mqom_cleanse OQS_MEM_cleanse
#else
static inline void mqom_cleanse(void *ptr, size_t len) {
	if (ptr != NULL) {
		memset(ptr, 0, len);
	}
}
#endif

#undef ERR
#define ERR(r, e) if(r) { goto e; }

/* Helpers to compute some sizes of serialized objects */
#define MQOM3_PK_SIZE ((2 * MQOM3_PARAM_SEED_SIZE) + BYTE_SIZE_FIELD_EXT(MQOM3_PARAM_MQ_M/MQOM3_PARAM_MU))
#define MQOM3_SK_SIZE ((2 * MQOM3_PARAM_SEED_SIZE) + BYTE_SIZE_FIELD_EXT(MQOM3_PARAM_MQ_M/MQOM3_PARAM_MU) + BYTE_SIZE_FIELD_BASE(MQOM3_PARAM_MQ_N))
#define MQOM3_PARAM_OPENING_SIZE (MQOM3_PARAM_TAU*(                           \
    BYTE_SIZE_FIELD_BASE(MQOM3_PARAM_MQ_N)-MQOM3_PARAM_SEED_SIZE              \
      + MQOM3_PARAM_NB_EVALS_LOG*MQOM3_PARAM_SEED_SIZE                        \
      + MQOM3_PARAM_DIGEST_SIZE                                               \
      + BYTE_SIZE_FIELD_BASE(MQOM3_PARAM_ETA*MQOM3_PARAM_MU)                 \
))
#define MQOM3_SIG_SIZE (                                                      \
    4 + (MQOM3_PARAM_SALT_SIZE) + (MQOM3_PARAM_DIGEST_SIZE)                   \
      + MQOM3_PARAM_OPENING_SIZE                                              \
)
#if MQOM3_PARAM_OT_VARIANT == 1
#define MQOM3_PARAM_OT_OPENING_SIZE (                                         \
    MQOM3_PARAM_LARGE_GGM_T_OPEN * MQOM3_PARAM_SEED_SIZE                     \
      + MQOM3_PARAM_TAU * MQOM3_PARAM_DIGEST_SIZE                             \
      + MQOM3_PARAM_TAU * BYTE_SIZE_FIELD_BASE(MQOM3_PARAM_MQ_N)             \
      + MQOM3_PARAM_TAU * BYTE_SIZE_FIELD_BASE(MQOM3_PARAM_ETA * MQOM3_PARAM_MU) \
)
#define MQOM3_OT_SIG_SIZE (                                                   \
    4 + (MQOM3_PARAM_SALT_SIZE) + (MQOM3_PARAM_DIGEST_SIZE)                   \
      + MQOM3_PARAM_OT_OPENING_SIZE                                           \
)
#undef MQOM3_SIG_SIZE
#define MQOM3_SIG_SIZE MQOM3_OT_SIG_SIZE
#endif

/* Endianness detection:
 * Return 1 if architecture is big endian, 0 otherwise.
 */
static inline int arch_is_big_endian(void) {
	const uint16_t val = 0x0102;
	const uint8_t *buf = (const uint8_t *)(&val);

	return (buf[0] == 0x01);
}


/* Salt tweaking primitive: replaces the last DOMAIN_SEP_BYTES of the salt with
 * Bits_{8*DOMAIN_SEP_BYTES}(sel + 4*v) in little-endian order. */
static inline void TweakSalt(const uint8_t salt[MQOM3_PARAM_SALT_SIZE], uint8_t tweaked_salt[MQOM3_PARAM_SALT_SIZE], uint8_t sel, uint32_t v) {
	uint32_t tweak = (uint32_t)sel + (4u * v);
	unsigned int i;
	memcpy(tweaked_salt, salt, MQOM3_PARAM_SALT_SIZE);
	for (i = 0; i < MQOM3_PARAM_DOMAIN_SEP_BYTES; i++) {
		tweaked_salt[MQOM3_PARAM_SALT_SIZE - MQOM3_PARAM_DOMAIN_SEP_BYTES + i] = (uint8_t)((tweak >> (8u * i)) & 0xffU);
	}
}

/* LinOrtho primitive */
static inline void LinOrtho(const uint8_t seed[MQOM3_PARAM_SEED_SIZE], uint8_t linortho_seed[MQOM3_PARAM_SEED_SIZE]) {
	unsigned int i;
	memcpy(&linortho_seed[0], &seed[MQOM3_PARAM_SEED_SIZE / 2], MQOM3_PARAM_SEED_SIZE / 2);
	memcpy(&linortho_seed[MQOM3_PARAM_SEED_SIZE / 2], &seed[0], MQOM3_PARAM_SEED_SIZE / 2);

	for (i = 0; i < MQOM3_PARAM_SEED_SIZE / 2; i++) {
		linortho_seed[i] ^= seed[i];
	}

	return;
}

/* Helper to xor MQOM3_PARAM_SEED_SIZE elements
 * NOTE: since we do not have information about alignment, we must
 * copy this to aligned buffers and do this on 64 bits, this will
 * hopefully trigger the compiler vectorization
 */
static inline void xor_blocks(const uint8_t seed_in[MQOM3_PARAM_SEED_SIZE], const uint8_t delta[MQOM3_PARAM_SEED_SIZE], uint8_t seed_out[MQOM3_PARAM_SEED_SIZE]) {
	unsigned int i;
	uint64_t s[2][MQOM3_PARAM_SEED_SIZE / 8];

	memcpy(&s[0], seed_in, MQOM3_PARAM_SEED_SIZE);
	memcpy(&s[1], delta, MQOM3_PARAM_SEED_SIZE);

	for (i = 0; i < MQOM3_PARAM_SEED_SIZE / 8; i++) {
		s[0][i] ^= s[1][i];
	}

	memcpy(seed_out, &s[0], MQOM3_PARAM_SEED_SIZE);

	return;
}

#endif /* __EXTERNAL_COMMON_OVERRIDE_H__ */
