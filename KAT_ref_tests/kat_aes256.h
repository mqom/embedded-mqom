#ifndef __KAT_AES256_H__
#define __KAT_AES256_H__

/* Minimal, self-contained AES-256 ECB encryption for the NIST KAT harness.
 *
 * WHY THIS EXISTS. The KAT harness needs AES-256 for its CTR-DRBG. Wiring that
 * to MQOM3's own Rijndael back-end drags the back-end's tables into the test
 * binary, and on embedded targets those tables are deliberately placed in SRAM
 * (EMBEDDED_SRAM, so that a cacheless MCU stays constant time). On the ARMv7M
 * profile the effect is worse still: the hand-written assembly only covers
 * AES-128, so AES-256 falls back to the generic table back-end and pulls in
 * sbox + Te0..Te3, i.e. 4352 bytes of SRAM that the scheme itself never needs.
 * The board harness reports SRAM tables as part of the memory figures, so this
 * inflated every measurement of the LUT profile by 4.25 kB of test-only cost.
 *
 * The table below is plain 'const', hence read-only data (flash), and is NEVER
 * tagged EMBEDDED_SRAM: this implementation costs zero SRAM.
 *
 * NOT CONSTANT TIME, and it does not need to be: the DRBG only ever processes
 * public KAT seeds, and no secret of the scheme goes through it. Do not reuse
 * it anywhere else.
 *
 * Encryption only, single block, one key size (256 bits): that is all the
 * CTR-DRBG asks for. Plain C99, no dependency on the rest of the code base. */

#include <stdint.h>
#include <string.h>

#define KAT_AES256_NR 14 /* rounds for a 256-bit key */

static const uint8_t kat_aes_sbox[256] = {
	0x63, 0x7c, 0x77, 0x7b, 0xf2, 0x6b, 0x6f, 0xc5, 0x30, 0x01, 0x67, 0x2b, 0xfe, 0xd7, 0xab, 0x76,
	0xca, 0x82, 0xc9, 0x7d, 0xfa, 0x59, 0x47, 0xf0, 0xad, 0xd4, 0xa2, 0xaf, 0x9c, 0xa4, 0x72, 0xc0,
	0xb7, 0xfd, 0x93, 0x26, 0x36, 0x3f, 0xf7, 0xcc, 0x34, 0xa5, 0xe5, 0xf1, 0x71, 0xd8, 0x31, 0x15,
	0x04, 0xc7, 0x23, 0xc3, 0x18, 0x96, 0x05, 0x9a, 0x07, 0x12, 0x80, 0xe2, 0xeb, 0x27, 0xb2, 0x75,
	0x09, 0x83, 0x2c, 0x1a, 0x1b, 0x6e, 0x5a, 0xa0, 0x52, 0x3b, 0xd6, 0xb3, 0x29, 0xe3, 0x2f, 0x84,
	0x53, 0xd1, 0x00, 0xed, 0x20, 0xfc, 0xb1, 0x5b, 0x6a, 0xcb, 0xbe, 0x39, 0x4a, 0x4c, 0x58, 0xcf,
	0xd0, 0xef, 0xaa, 0xfb, 0x43, 0x4d, 0x33, 0x85, 0x45, 0xf9, 0x02, 0x7f, 0x50, 0x3c, 0x9f, 0xa8,
	0x51, 0xa3, 0x40, 0x8f, 0x92, 0x9d, 0x38, 0xf5, 0xbc, 0xb6, 0xda, 0x21, 0x10, 0xff, 0xf3, 0xd2,
	0xcd, 0x0c, 0x13, 0xec, 0x5f, 0x97, 0x44, 0x17, 0xc4, 0xa7, 0x7e, 0x3d, 0x64, 0x5d, 0x19, 0x73,
	0x60, 0x81, 0x4f, 0xdc, 0x22, 0x2a, 0x90, 0x88, 0x46, 0xee, 0xb8, 0x14, 0xde, 0x5e, 0x0b, 0xdb,
	0xe0, 0x32, 0x3a, 0x0a, 0x49, 0x06, 0x24, 0x5c, 0xc2, 0xd3, 0xac, 0x62, 0x91, 0x95, 0xe4, 0x79,
	0xe7, 0xc8, 0x37, 0x6d, 0x8d, 0xd5, 0x4e, 0xa9, 0x6c, 0x56, 0xf4, 0xea, 0x65, 0x7a, 0xae, 0x08,
	0xba, 0x78, 0x25, 0x2e, 0x1c, 0xa6, 0xb4, 0xc6, 0xe8, 0xdd, 0x74, 0x1f, 0x4b, 0xbd, 0x8b, 0x8a,
	0x70, 0x3e, 0xb5, 0x66, 0x48, 0x03, 0xf6, 0x0e, 0x61, 0x35, 0x57, 0xb9, 0x86, 0xc1, 0x1d, 0x9e,
	0xe1, 0xf8, 0x98, 0x11, 0x69, 0xd9, 0x8e, 0x94, 0x9b, 0x1e, 0x87, 0xe9, 0xce, 0x55, 0x28, 0xdf,
	0x8c, 0xa1, 0x89, 0x0d, 0xbf, 0xe6, 0x42, 0x68, 0x41, 0x99, 0x2d, 0x0f, 0xb0, 0x54, 0xbb, 0x16
};

/* Multiplication by x in GF(2^8) modulo the Rijndael polynomial. Branchless so
 * that the compiler cannot turn it into a conditional. */
static inline uint8_t kat_aes_xtime(uint8_t a) {
	return (uint8_t)(((uint8_t)(a << 1)) ^ ((uint8_t)(0x1b & (uint8_t)(-(int)(a >> 7)))));
}

/* Key expansion: 15 round keys of 16 bytes for AES-256 (Nk = 8, Nr = 14). */
static inline void kat_aes256_key_expansion(const uint8_t key[32], uint8_t rk[(KAT_AES256_NR + 1) * 16]) {
	uint32_t i;
	uint8_t rcon = 0x01;

	memcpy(rk, key, 32);

	for (i = 8; i < (4 * (KAT_AES256_NR + 1)); i++) {
		uint8_t t[4];

		memcpy(t, &rk[4 * (i - 1)], 4);
		if ((i % 8) == 0) {
			/* RotWord, SubWord, then XOR with the round constant */
			uint8_t tmp = t[0];

			t[0] = (uint8_t)(kat_aes_sbox[t[1]] ^ rcon);
			t[1] = kat_aes_sbox[t[2]];
			t[2] = kat_aes_sbox[t[3]];
			t[3] = kat_aes_sbox[tmp];
			rcon = kat_aes_xtime(rcon);
		} else if ((i % 8) == 4) {
			/* AES-256 only: SubWord without RotWord every 4th word */
			t[0] = kat_aes_sbox[t[0]];
			t[1] = kat_aes_sbox[t[1]];
			t[2] = kat_aes_sbox[t[2]];
			t[3] = kat_aes_sbox[t[3]];
		}
		rk[(4 * i) + 0] = (uint8_t)(rk[(4 * (i - 8)) + 0] ^ t[0]);
		rk[(4 * i) + 1] = (uint8_t)(rk[(4 * (i - 8)) + 1] ^ t[1]);
		rk[(4 * i) + 2] = (uint8_t)(rk[(4 * (i - 8)) + 2] ^ t[2]);
		rk[(4 * i) + 3] = (uint8_t)(rk[(4 * (i - 8)) + 3] ^ t[3]);
	}
}

/* Encrypt one 16-byte block under a 256-bit key. 'in' and 'out' may alias. */
static inline void kat_aes256_encrypt(const uint8_t key[32], const uint8_t in[16], uint8_t out[16]) {
	uint8_t rk[(KAT_AES256_NR + 1) * 16];
	uint8_t s[16];
	uint32_t r, c, i;

	kat_aes256_key_expansion(key, rk);

	for (i = 0; i < 16; i++) {
		s[i] = (uint8_t)(in[i] ^ rk[i]);
	}

	for (r = 1; r <= KAT_AES256_NR; r++) {
		uint8_t t[16];

		/* SubBytes and ShiftRows, fused: byte (row, col) comes from column
		 * (col + row) mod 4, i.e. source index ((4 * ((c + row) % 4)) + row). */
		for (c = 0; c < 4; c++) {
			t[(4 * c) + 0] = kat_aes_sbox[s[(4 * ((c + 0) % 4)) + 0]];
			t[(4 * c) + 1] = kat_aes_sbox[s[(4 * ((c + 1) % 4)) + 1]];
			t[(4 * c) + 2] = kat_aes_sbox[s[(4 * ((c + 2) % 4)) + 2]];
			t[(4 * c) + 3] = kat_aes_sbox[s[(4 * ((c + 3) % 4)) + 3]];
		}

		/* MixColumns, skipped in the last round */
		if (r != KAT_AES256_NR) {
			for (c = 0; c < 4; c++) {
				uint8_t a0 = t[(4 * c) + 0], a1 = t[(4 * c) + 1];
				uint8_t a2 = t[(4 * c) + 2], a3 = t[(4 * c) + 3];
				uint8_t x = (uint8_t)(a0 ^ a1 ^ a2 ^ a3);

				t[(4 * c) + 0] = (uint8_t)(a0 ^ x ^ kat_aes_xtime((uint8_t)(a0 ^ a1)));
				t[(4 * c) + 1] = (uint8_t)(a1 ^ x ^ kat_aes_xtime((uint8_t)(a1 ^ a2)));
				t[(4 * c) + 2] = (uint8_t)(a2 ^ x ^ kat_aes_xtime((uint8_t)(a2 ^ a3)));
				t[(4 * c) + 3] = (uint8_t)(a3 ^ x ^ kat_aes_xtime((uint8_t)(a3 ^ a0)));
			}
		}

		for (i = 0; i < 16; i++) {
			s[i] = (uint8_t)(t[i] ^ rk[(16 * r) + i]);
		}
	}

	memcpy(out, s, 16);
}

#endif /* __KAT_AES256_H__ */
