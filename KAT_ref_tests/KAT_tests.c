#define __concat(x) #x
#define _concat(file_prefix, x) __concat(file_prefix##x.h)
#define concat(file_prefix, x) _concat(file_prefix, x)

#define _concat2(x, y) x##y
#define concat2(x, y) _concat2(x, y)

#define _concatt(file_prefix, x) __concat(file_prefix##x)
#define concatt(file_prefix, x) _concatt(file_prefix, x)

/* NOTE: we use the preprocessor to include the proper test file */
#include <mqom3_parameters.h>
#include <api.h>
#include concat(KAT_, MQOM3_PARAM_KAT)

#include "kat_aes256.h"

#include <stdio.h>
#include <stdlib.h>

/* Internal APIs exercised in addition to the NIST crypto_sign_* wrappers:
 * Sign/Verify (sign.h), PreSign (sign_pre.h), StreamedVerify (verify_stream.h). */
#include <sign.h>
#include <sign_pre.h>
#include <verify_stream.h>

/* ====================================== */
/* Standalone implementation of the KAT randomness
 * provider */
typedef struct {
    unsigned char   buffer[16];
    int             buffer_pos;
    unsigned long   length_remaining;
    unsigned char   key[32];
    unsigned char   ctr[16];
} AES_XOF_struct;

typedef struct {
    unsigned char   Key[32];
    unsigned char   V[16];
    int             reseed_counter;
} AES256_CTR_DRBG_struct;
static AES256_CTR_DRBG_struct  DRBG_ctx;

#define RNG_SUCCESS      0
#define RNG_BAD_MAXLEN  -1
#define RNG_BAD_OUTBUF  -2
#define RNG_BAD_REQ_LEN -3
#define RNG_INTERNAL_ERROR -4

/* Wire AES-256 ECB to the harness' own minimal implementation rather than to
 * MQOM3's Rijndael back-end. The back-end keeps its tables in SRAM on embedded
 * targets (EMBEDDED_SRAM, for constant time on cacheless MCUs), and the board
 * harness counts SRAM tables as part of the reported memory, so linking it here
 * charged the scheme for test-only data. Worse on the ARMv7M profile, where the
 * assembly only covers AES-128: AES-256 fell back to the generic table back-end
 * and pulled in 4352 bytes of SRAM that the scheme itself never uses.
 * kat_aes256.h costs zero SRAM (its sbox is plain const, hence in flash), and
 * its lack of constant-timeness is harmless here: the DRBG only ever processes
 * public KAT seeds. */
int
AES256_ECB(unsigned char *key, unsigned char *ctr, unsigned char *buffer)
{
	kat_aes256_encrypt(key, ctr, buffer);

	return RNG_SUCCESS;
}

int
AES256_CTR_DRBG_Update(unsigned char *provided_data,
                       unsigned char *Key,
                       unsigned char *V)
{
    unsigned char   temp[48];
    int ret = RNG_INTERNAL_ERROR;

    for (int i=0; i<3; i++) {
        //increment V
        for (int j=15; j>=0; j--) {
            if ( V[j] == 0xff )
                V[j] = 0x00;
            else {
                V[j]++;
                break;
            }
        }

        if(AES256_ECB(Key, V, temp+16*i) != RNG_SUCCESS){
            goto err;
        }
    }
    if ( provided_data != NULL )
        for (int i=0; i<48; i++)
            temp[i] ^= provided_data[i];
    memcpy(Key, temp, 32);
    memcpy(V, temp+32, 16);

    ret = RNG_SUCCESS;
err:
    return ret;
}

int
randombytes_init(const unsigned char *entropy_input,
                 const unsigned char *personalization_string,
                 int security_strength)
{
    unsigned char   seed_material[48];
    (void) security_strength;
    int ret = RNG_INTERNAL_ERROR;

    memcpy(seed_material, entropy_input, 48);
    if (personalization_string)
        for (int i=0; i<48; i++)
            seed_material[i] ^= personalization_string[i];
    memset(DRBG_ctx.Key, 0x00, 32);
    memset(DRBG_ctx.V, 0x00, 16);
    if(AES256_CTR_DRBG_Update(seed_material, DRBG_ctx.Key, DRBG_ctx.V) != RNG_SUCCESS){
        goto err;
    }
    DRBG_ctx.reseed_counter = 1;

    ret = RNG_SUCCESS;
err:
    return ret;
}

int
randombytes(unsigned char *x, unsigned long long xlen)
{
    unsigned char   block[16];
    int             i = 0;
    int ret = RNG_INTERNAL_ERROR;

    while ( xlen > 0 ) {
        //increment V
        for (int j=15; j>=0; j--) {
            if ( DRBG_ctx.V[j] == 0xff )
                DRBG_ctx.V[j] = 0x00;
            else {
                DRBG_ctx.V[j]++;
                break;
            }
        }
        if(AES256_ECB(DRBG_ctx.Key, DRBG_ctx.V, block) != RNG_SUCCESS){
            goto err;
        }
        if ( xlen > 15 ) {
            memcpy(x+i, block, 16);
            i += 16;
            xlen -= 16;
        }
        else {
            memcpy(x+i, block, xlen);
            xlen = 0;
        }
    }
    if(AES256_CTR_DRBG_Update(NULL, DRBG_ctx.Key, DRBG_ctx.V) != RNG_SUCCESS){
        goto err;
    }
    DRBG_ctx.reseed_counter++;

    ret = RNG_SUCCESS;
err:
    return ret;
}

/* Our embedded tests routine */
int KAT_embedded_test_vectors(int num_tests)
{
	int ret = -1;
	int test_num;
	int max_tests = (int)concat2(MQOM3_PARAM_KAT, _TEST_VECTORS_COUNT);
	num_tests = (num_tests < 0) ? max_tests : num_tests;
	num_tests = (num_tests < max_tests) ? num_tests : max_tests;
	
	for(test_num = 0; test_num < num_tests; test_num++){
		const test_vector_t *test = &concat2(MQOM3_PARAM_KAT, _TEST_VECTORS)[test_num];
		unsigned char pk[CRYPTO_PUBLICKEYBYTES], sk[CRYPTO_SECRETKEYBYTES], sig[CRYPTO_BYTES];
		unsigned long long siglen = CRYPTO_BYTES;
		/* Set the random seed */
		if(test->seed_len != 48){
			goto err;
		}
		if(randombytes_init(test->seed, NULL, 256) != RNG_SUCCESS){
			goto err;
		}
		/* Generate the keypair */
		ret = crypto_sign_keypair(pk, sk);
		if(ret){
			ret = test_num+1;
			goto err;
		}
		/* Check the keypair */
		if((test->pk_len != CRYPTO_PUBLICKEYBYTES) || (test->sk_len != CRYPTO_SECRETKEYBYTES)){
			ret = test_num+1;
			goto err;	
		}
		if(memcmp(pk, test->pk, CRYPTO_PUBLICKEYBYTES) || memcmp(sk, test->sk, CRYPTO_SECRETKEYBYTES)){

			ret = test_num+1;
			goto err;	
		}
		/* Execute the signature */
		ret = crypto_sign_signature(sig, &siglen, test->msg, test->mlen, test->sk);
		if(ret){
			ret = test_num+1;
			goto err;
		}
		/* Check the signature */
		ret = crypto_sign_verify(sig, siglen, test->msg, test->mlen, test->pk);
		if(ret){
			ret = test_num+1;
			goto err;
		}
		/* Check elements */
		if(siglen != (test->smlen - test->mlen)){
			ret = test_num+1;
			goto err;
		}
		if(memcmp(sig, &test->sm[test->mlen], siglen)){
			ret = test_num+1;
			goto err;
		}
		/* Negative test: a tampered signature MUST be rejected. */
		sig[0] ^= 0xff;
		if(crypto_sign_verify(sig, siglen, test->msg, test->mlen, test->pk) == 0){
			ret = test_num+1;
			goto err;
		}
		sig[0] ^= 0xff;
		if(crypto_sign_verify(sig, siglen, test->msg, test->mlen, test->pk)){
			ret = test_num+1;
			goto err;
		}
	}

	ret = 0;
err:
	return ret;
}

/* PreSign (Sign_Prepare/Sign_Finalize) test: for each KAT vector, generate a
 * fresh (salt, mseed, mask_rnd), check that PreSign+FinalizeSign produces the
 * exact same signature as a direct Sign() call with that same randomness, and
 * that the result verifies against the KAT public key. The original test->sm
 * signature cannot be reproduced bit-for-bit here (it was produced with its
 * own randomly-generated, discarded salt/mseed), so this checks functional
 * and cross-path correctness against the KAT-derived (sk, pk) instead. */
int KAT_embedded_test_presign(int num_tests)
{
	int ret = -1;
	int test_num;
	int max_tests = (int)concat2(MQOM3_PARAM_KAT, _TEST_VECTORS_COUNT);
	/* presig always embeds the small, fixed-size compressed opening key
	 * ("ckey" - see the comment in sign_pre.h) - a plain stack buffer is
	 * always fine here, regardless of BLC_KEEP_ALL_TREES_IN_MEMORY. */
	uint8_t presig[MQOM3_PRESIG_SIZE];
	num_tests = (num_tests < 0) ? max_tests : num_tests;
	num_tests = (num_tests < max_tests) ? num_tests : max_tests;

	for(test_num = 0; test_num < num_tests; test_num++){
		const test_vector_t *test = &concat2(MQOM3_PARAM_KAT, _TEST_VECTORS)[test_num];
		uint8_t salt[MQOM3_PARAM_SALT_SIZE], mseed[MQOM3_PARAM_SEED_SIZE];
		uint8_t mask_rnd[MQOM3_PARAM_PRESIGN_RND_SIZE];
		uint8_t sig_direct[MQOM3_SIG_SIZE], sig_presign[MQOM3_SIG_SIZE];

		if(test->sk_len != CRYPTO_SECRETKEYBYTES){
			ret = test_num+1;
			goto err;
		}
		if(randombytes_init(test->seed, NULL, 256) != RNG_SUCCESS){
			goto err;
		}
		if(randombytes(salt, MQOM3_PARAM_SALT_SIZE) != RNG_SUCCESS){
			goto err;
		}
		if(randombytes(mseed, MQOM3_PARAM_SEED_SIZE) != RNG_SUCCESS){
			goto err;
		}
		if(randombytes(mask_rnd, MQOM3_PARAM_PRESIGN_RND_SIZE) != RNG_SUCCESS){
			goto err;
		}

		/* Reference: direct Sign() with the same (salt, mseed) */
		ret = Sign(test->sk, test->msg, test->mlen, salt, mseed, sig_direct);
		if(ret){
			ret = test_num+1;
			goto err;
		}

		/* PreSign + FinalizeSign with the same (salt, mseed) */
		ret = Sign_Prepare(test->sk, salt, mseed, mask_rnd, presig);
		if(ret){
			ret = test_num+1;
			goto err;
		}
		ret = Sign_Finalize(test->sk, test->msg, test->mlen, presig, sig_presign);
		if(ret){
			ret = test_num+1;
			goto err;
		}

		if(memcmp(sig_direct, sig_presign, MQOM3_SIG_SIZE)){
			ret = test_num+1;
			goto err;
		}

		ret = Verify(test->pk, test->msg, test->mlen, sig_presign);
		if(ret){
			ret = test_num+1;
			goto err;
		}
	}

	ret = 0;
err:
	return ret;
}

/* StreamedVerify test: for each KAT vector, feed the existing test->sm signature
 * bytes through StreamedVerify_Init/Update/Finalize/Clean, split across two
 * chunks to exercise the streaming path, and confirm it accepts - matching what
 * crypto_sign_verify already confirmed for the same (pk, msg, sig) above. */
int KAT_embedded_test_streamverify(int num_tests)
{
	int ret = -1;
	int test_num;
	int max_tests = (int)concat2(MQOM3_PARAM_KAT, _TEST_VECTORS_COUNT);
	num_tests = (num_tests < 0) ? max_tests : num_tests;
	num_tests = (num_tests < max_tests) ? num_tests : max_tests;

	for(test_num = 0; test_num < num_tests; test_num++){
		const test_vector_t *test = &concat2(MQOM3_PARAM_KAT, _TEST_VECTORS)[test_num];
		const uint8_t *sig = &test->sm[test->mlen];
		size_t siglen = test->smlen - test->mlen;
		size_t half = siglen / 2;
		stream_verify_ctx_t *ctx;

		if((test->pk_len != CRYPTO_PUBLICKEYBYTES) || (siglen != CRYPTO_BYTES)){
			ret = test_num+1;
			goto err;
		}

		ctx = StreamedVerify_Init(test->pk);
		if(ctx == NULL){
			ret = test_num+1;
			goto err;
		}

		ret = StreamedVerify_Update(ctx, sig, half);
		if(ret == 0){
			ret = StreamedVerify_Update(ctx, sig + half, siglen - half);
		}
		if(ret == 0){
			ret = StreamedVerify_Finalize(ctx, test->msg, test->mlen);
		}
		StreamedVerify_Clean(ctx);

		if(ret){
			ret = test_num+1;
			goto err;
		}
	}

	ret = 0;
err:
	return ret;
}

#ifndef BARE_METAL_KAT_TESTS
int main(int argc, char *argv[]) {
	(void)argc;
	(void)argv;
#if defined(EMBEDDED_KAT_NUM_TESTS)
	int num_tests = (EMBEDDED_KAT_NUM_TESTS < (int)concat2(MQOM3_PARAM_KAT, _TEST_VECTORS_COUNT)) ? EMBEDDED_KAT_NUM_TESTS : (int)concat2(MQOM3_PARAM_KAT, _TEST_VECTORS_COUNT);
#else
	int num_tests = (int)concat2(MQOM3_PARAM_KAT, _TEST_VECTORS_COUNT);
#endif
#else
int embedded_KAT_tests(int num_tests) {
	num_tests = (num_tests < 0) ? (int)concat2(MQOM3_PARAM_KAT, _TEST_VECTORS_COUNT) : num_tests;
	num_tests = (num_tests < (int)concat2(MQOM3_PARAM_KAT, _TEST_VECTORS_COUNT)) ? num_tests : (int)concat2(MQOM3_PARAM_KAT, _TEST_VECTORS_COUNT);
#endif
	int ret = -1;

	printf("===== Embedded KAT tests for %s (%d tests)\r\n", concatt(, MQOM3_PARAM_KAT), num_tests);
	ret = KAT_embedded_test_vectors(num_tests);
	if(ret){
		printf("[-] Error: test %d / %d for %s failed ...\r\n", ret-1, num_tests, concatt(, MQOM3_PARAM_KAT));
		goto err;
	}
	else{
		printf("[+] OK: all tests passed ... (%d) for %s\r\n", num_tests, concatt(, MQOM3_PARAM_KAT));
	}

	ret = KAT_embedded_test_presign(num_tests);
	if(ret){
		printf("[-] Error: PreSign test %d / %d for %s failed ...\r\n", ret-1, num_tests, concatt(, MQOM3_PARAM_KAT));
		goto err;
	}
	else{
		printf("[+] OK: PreSign (Sign_Prepare/Sign_Finalize) passed ... (%d) for %s\r\n", num_tests, concatt(, MQOM3_PARAM_KAT));
	}

	ret = KAT_embedded_test_streamverify(num_tests);
	if(ret){
		printf("[-] Error: StreamedVerify test %d / %d for %s failed ...\r\n", ret-1, num_tests, concatt(, MQOM3_PARAM_KAT));
		goto err;
	}
	else{
		printf("[+] OK: StreamedVerify passed ... (%d) for %s\r\n", num_tests, concatt(, MQOM3_PARAM_KAT));
	}

	ret = 0;
err:
	return ret;
}
