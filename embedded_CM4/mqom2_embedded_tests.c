#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <math.h>
#include <api.h>
#include <benchmark/utils.h>
#include <benchmark.h>
#include <benchmark/timing.h>

#define STRINGIFY(x) #x
#define TOSTRING(x) STRINGIFY(x)

/* XXX:NOTE: only include the MQOM real API here because we might have "broke" the Rijndael
 * context to simplify stuff before */

/* Redirect platform_get_cycles to the board's HAL get cycles */
extern uint64_t hal_get_cycles(void);
long long platform_get_cycles(void){
	return (long long)hal_get_cycles();
}

/* Implement our local gettimeofday */
extern uint32_t _clock_freq;
extern uint64_t hal_get_systick_counter(void);
void gettimeofday(struct timeval *t, void *dummy)
{
	(void)dummy;
	uint64_t ctr = hal_get_systick_counter();
	t->tv_sec  = (ctr / 100);
	t->tv_usec = (ctr - (100 * (ctr / 100))) * 10000;

	return;
}

void panic(void){
	printf("Panic!\r\n");
	while(1){}
}

__attribute__((weak)) int randombytes(unsigned char* x, unsigned long long xlen) {
    for(unsigned long long j=0; j<xlen; j++)
        x[j] = (uint8_t) rand();
    return 0;
}

extern void spray_stack(uint32_t max);
extern uint32_t check_stack(uint32_t max);

extern int embedded_KAT_tests(int num_tests);

#if defined(BOARD_HAS_HW_AES) && !defined(NO_HW_AES)
/***** For the boards with an MCU using a CRYP engine, we override the ****/
extern void hal_cryp_aes_128_set_key(const uint8_t key[16]);
extern void hal_cryp_aes_128_enc(const uint8_t *pt, uint8_t *ct, uint32_t sz);

/* "Dummy" context for hardware acceleration */
/***/
int aes128_table_setkey_enc(rijndael_ctx_aes128 *ctx, const uint8_t key[16]){
	memcpy(ctx->rk, key, 16);
	return 0;
}
int aes128_ct64_setkey_enc(rijndael_ctx_aes128 *ctx, const uint8_t key[16]){
	memcpy(ctx->rk, key, 16);
	return 0;
}
/***/
static int hw_aes128_enc(const rijndael_ctx_aes128 *ctx, const uint8_t data_in[16], uint8_t data_out[16])
{
	hal_cryp_aes_128_set_key((uint8_t*)ctx->rk);
	hal_cryp_aes_128_enc(data_in, data_out, 16);
	return 0;
}
static int hw_aes128_enc_x2(const rijndael_ctx_aes128 *ctx1, const rijndael_ctx_aes128 *ctx2, const uint8_t plainText1[16], const uint8_t plainText2[16], uint8_t cipherText1[16], uint8_t cipherText2[16])
{
	if(ctx1 == ctx2){
		hal_cryp_aes_128_set_key((uint8_t*)ctx1->rk);
		hal_cryp_aes_128_enc(plainText1, cipherText1, 16);
		hal_cryp_aes_128_enc(plainText2, cipherText2, 16);
	}
	else{
		hw_aes128_enc(ctx1, plainText1, cipherText1);
		hw_aes128_enc(ctx2, plainText2, cipherText2);
	}
	return 0;
}
static int hw_aes128_enc_x4(const rijndael_ctx_aes128 *ctx1, const rijndael_ctx_aes128 *ctx2, const rijndael_ctx_aes128 *ctx3, const rijndael_ctx_aes128 *ctx4,
                const uint8_t plainText1[16], const uint8_t plainText2[16], const uint8_t plainText3[16], const uint8_t plainText4[16],
                uint8_t cipherText1[16], uint8_t cipherText2[16], uint8_t cipherText3[16], uint8_t cipherText4[16])
{
	if((ctx1 == ctx2) && (ctx2 == ctx3) && (ctx3 == ctx4)){
		hal_cryp_aes_128_set_key((uint8_t*)ctx1->rk);
		hal_cryp_aes_128_enc(plainText1, cipherText1, 16);
		hal_cryp_aes_128_enc(plainText2, cipherText2, 16);
		hal_cryp_aes_128_enc(plainText3, cipherText3, 16);
		hal_cryp_aes_128_enc(plainText4, cipherText4, 16);
	}
	else{
		hw_aes128_enc(ctx1, plainText1, cipherText1);
		hw_aes128_enc(ctx2, plainText2, cipherText2);
		hw_aes128_enc(ctx3, plainText3, cipherText3);
		hw_aes128_enc(ctx4, plainText4, cipherText4);
	}
	return 0;
}
static int hw_aes128_enc_x8(const rijndael_ctx_aes128 *ctx1, const rijndael_ctx_aes128 *ctx2, const rijndael_ctx_aes128 *ctx3, const rijndael_ctx_aes128 *ctx4,
                  const rijndael_ctx_aes128 *ctx5, const rijndael_ctx_aes128 *ctx6, const rijndael_ctx_aes128 *ctx7, const rijndael_ctx_aes128 *ctx8,
                const uint8_t plainText1[16], const uint8_t plainText2[16], const uint8_t plainText3[16], const uint8_t plainText4[16],
                const uint8_t plainText5[16], const uint8_t plainText6[16], const uint8_t plainText7[16], const uint8_t plainText8[16],
                uint8_t cipherText1[16], uint8_t cipherText2[16], uint8_t cipherText3[16], uint8_t cipherText4[16],
                uint8_t cipherText5[16], uint8_t cipherText6[16], uint8_t cipherText7[16], uint8_t cipherText8[16])
{
	if((ctx1 == ctx2) && (ctx2 == ctx3) && (ctx3 == ctx4) && (ctx4 == ctx5) && (ctx5 == ctx6) && (ctx6 == ctx7) && (ctx7 == ctx8)){
		hal_cryp_aes_128_set_key((uint8_t*)ctx1->rk);
		hal_cryp_aes_128_enc(plainText1, cipherText1, 16);
		hal_cryp_aes_128_enc(plainText2, cipherText2, 16);
		hal_cryp_aes_128_enc(plainText3, cipherText3, 16);
		hal_cryp_aes_128_enc(plainText4, cipherText4, 16);
		hal_cryp_aes_128_enc(plainText5, cipherText5, 16);
		hal_cryp_aes_128_enc(plainText6, cipherText6, 16);
		hal_cryp_aes_128_enc(plainText7, cipherText7, 16);
		hal_cryp_aes_128_enc(plainText8, cipherText8, 16);
	}
	else{
		hw_aes128_enc(ctx1, plainText1, cipherText1);
		hw_aes128_enc(ctx2, plainText2, cipherText2);
		hw_aes128_enc(ctx3, plainText3, cipherText3);
		hw_aes128_enc(ctx4, plainText4, cipherText4);
		hw_aes128_enc(ctx5, plainText5, cipherText5);
		hw_aes128_enc(ctx6, plainText6, cipherText6);
		hw_aes128_enc(ctx7, plainText7, cipherText7);
		hw_aes128_enc(ctx8, plainText8, cipherText8);
	}
	return 0;
}
/****** AES-128 encryption override *****/
/***/
int aes128_table_enc(const rijndael_ctx_aes128 *ctx, const uint8_t data_in[16], uint8_t data_out[16])
{
	return hw_aes128_enc(ctx, data_in, data_out);
}
int aes128_table_enc_x2(const rijndael_ctx_aes128 *ctx1, const rijndael_ctx_aes128 *ctx2, const uint8_t plainText1[16], const uint8_t plainText2[16], uint8_t cipherText1[16], uint8_t cipherText2[16])
{
	return hw_aes128_enc_x2(ctx1, ctx2, plainText1, plainText2, cipherText1, cipherText2);
}
int aes128_table_enc_x4(const rijndael_ctx_aes128 *ctx1, const rijndael_ctx_aes128 *ctx2, const rijndael_ctx_aes128 *ctx3, const rijndael_ctx_aes128 *ctx4,
                const uint8_t plainText1[16], const uint8_t plainText2[16], const uint8_t plainText3[16], const uint8_t plainText4[16],
                uint8_t cipherText1[16], uint8_t cipherText2[16], uint8_t cipherText3[16], uint8_t cipherText4[16])
{
	return hw_aes128_enc_x4(ctx1, ctx2, ctx3, ctx4, plainText1, plainText2, plainText3, plainText4, cipherText1, cipherText2, cipherText3, cipherText4);
}
int aes128_table_enc_x8(const rijndael_ctx_aes128 *ctx1, const rijndael_ctx_aes128 *ctx2, const rijndael_ctx_aes128 *ctx3, const rijndael_ctx_aes128 *ctx4,
                  const rijndael_ctx_aes128 *ctx5, const rijndael_ctx_aes128 *ctx6, const rijndael_ctx_aes128 *ctx7, const rijndael_ctx_aes128 *ctx8,
                const uint8_t plainText1[16], const uint8_t plainText2[16], const uint8_t plainText3[16], const uint8_t plainText4[16],
                const uint8_t plainText5[16], const uint8_t plainText6[16], const uint8_t plainText7[16], const uint8_t plainText8[16],
                uint8_t cipherText1[16], uint8_t cipherText2[16], uint8_t cipherText3[16], uint8_t cipherText4[16],
                uint8_t cipherText5[16], uint8_t cipherText6[16], uint8_t cipherText7[16], uint8_t cipherText8[16])
{
	return hw_aes128_enc_x8(ctx1, ctx2, ctx3, ctx4, ctx5, ctx6, ctx7, ctx8,
			    plainText1, plainText2, plainText3, plainText4, plainText5, plainText6, plainText7, plainText8,
			    cipherText1, cipherText2, cipherText3, cipherText4, cipherText5, cipherText6, cipherText7, cipherText8);
}
/****/
int aes128_ct64_enc(const rijndael_ctx_aes128 *ctx, const uint8_t data_in[16], uint8_t data_out[16])
{
	return hw_aes128_enc(ctx, data_in, data_out);
}
int aes128_ct64_enc_x2(const rijndael_ctx_aes128 *ctx1, const rijndael_ctx_aes128 *ctx2, const uint8_t plainText1[16], const uint8_t plainText2[16], uint8_t cipherText1[16], uint8_t cipherText2[16])
{
	return hw_aes128_enc_x2(ctx1, ctx2, plainText1, plainText2, cipherText1, cipherText2);
}
int aes128_ct64_enc_x4(const rijndael_ctx_aes128 *ctx1, const rijndael_ctx_aes128 *ctx2, const rijndael_ctx_aes128 *ctx3, const rijndael_ctx_aes128 *ctx4,
                const uint8_t plainText1[16], const uint8_t plainText2[16], const uint8_t plainText3[16], const uint8_t plainText4[16],
                uint8_t cipherText1[16], uint8_t cipherText2[16], uint8_t cipherText3[16], uint8_t cipherText4[16])
{
	return hw_aes128_enc_x4(ctx1, ctx2, ctx3, ctx4, plainText1, plainText2, plainText3, plainText4, cipherText1, cipherText2, cipherText3, cipherText4);
}
int aes128_ct64_enc_x8(const rijndael_ctx_aes128 *ctx1, const rijndael_ctx_aes128 *ctx2, const rijndael_ctx_aes128 *ctx3, const rijndael_ctx_aes128 *ctx4,
                  const rijndael_ctx_aes128 *ctx5, const rijndael_ctx_aes128 *ctx6, const rijndael_ctx_aes128 *ctx7, const rijndael_ctx_aes128 *ctx8,
                const uint8_t plainText1[16], const uint8_t plainText2[16], const uint8_t plainText3[16], const uint8_t plainText4[16],
                const uint8_t plainText5[16], const uint8_t plainText6[16], const uint8_t plainText7[16], const uint8_t plainText8[16],
                uint8_t cipherText1[16], uint8_t cipherText2[16], uint8_t cipherText3[16], uint8_t cipherText4[16],
                uint8_t cipherText5[16], uint8_t cipherText6[16], uint8_t cipherText7[16], uint8_t cipherText8[16])
{
	return hw_aes128_enc_x8(ctx1, ctx2, ctx3, ctx4, ctx5, ctx6, ctx7, ctx8,
			    plainText1, plainText2, plainText3, plainText4, plainText5, plainText6, plainText7, plainText8,
			    cipherText1, cipherText2, cipherText3, cipherText4, cipherText5, cipherText6, cipherText7, cipherText8);
}
#endif

//==============================================
//==============================================
//==============================================
//==============================================
#define B_KEY_GENERATION 0
#define B_SIGN_ALGO 1
#define B_VERIFY_ALGO 2
#define NUMBER_OF_ALGO_BENCHES 3
#ifdef BENCHMARK
btimer_t timers[NUMBER_OF_BENCHES];

#ifdef BENCHMARK_CYCLES
#define display_timer(label,num) printf("   - " label ": %f ms (%f cycles)\r\n", btimer_get(&timers[num]), btimer_get_cycles(&timers[num]))
#else
#define display_timer(label,num) printf("   - " label ": %f ms\r\n", btimer_get(&timers[num]))
#endif
#endif

/* Get the static tables usage in SRAM with the linker script help */
extern uint32_t _embedded_sram_size;

void hexdump(const char *prefix, const unsigned char *in, unsigned int sz)
{
        unsigned int i;
        if(prefix != NULL){
                printf("%s", prefix);
        }
        for(i = 0; i < sz; i++){
                printf("%02x", (unsigned char)in[i]);
        }
        printf("\r\n");
}

/* We adapt the stack spraying depending on the board */
#if BOARD==stm32discovery
#define MAX_SPRAY_STACK 50000
#else
/* For the Nucleo board we can affor to spray more data */
#define MAX_SPRAY_STACK 400000
#endif
int main(int argc, char *argv[]){
	int ret;
	(void)argc;
	(void)argv;
	uint64_t t0, t1;
	uint32_t embedded_sram_size = (uint32_t)&_embedded_sram_size;
        btimer_t timers_algos[NUMBER_OF_ALGO_BENCHES];

	printf("=== Welcome to MQOM2 embedded tests on board %s\r\r\n", TOSTRING(CURRENT_BOARD));

	print_configuration();

#ifdef EMBEDDED_KAT_TESTS
#ifdef EMBEDDED_KAT_NUM_TESTS
	if(embedded_KAT_tests(EMBEDDED_KAT_NUM_TESTS)){
#else
	if(embedded_KAT_tests(1)){
#endif
		printf("[-] Error for embedded KAT tests ...\r\n");
		panic();
	}
#endif

        for(int j=0; j<NUMBER_OF_ALGO_BENCHES; j++) {
            btimer_init(&timers_algos[j]);
            btimer_count(&timers_algos[j]);
        }

#ifdef BENCHMARK
        for(int j=0; j<NUMBER_OF_BENCHES; j++) {
            btimer_init(&timers[j]);
        }
#endif
        uint8_t pk[CRYPTO_PUBLICKEYBYTES];
        uint8_t sk[CRYPTO_SECRETKEYBYTES];
	uint32_t stack_usage = 0;

	reset_alloc_usage();
	spray_stack(MAX_SPRAY_STACK);
        btimer_start(&timers_algos[B_KEY_GENERATION]);
	t0 = hal_get_cycles();
	ret = crypto_sign_keypair(pk, sk);
	t1 = hal_get_cycles();
        btimer_end(&timers_algos[B_KEY_GENERATION]);
	stack_usage = check_stack(MAX_SPRAY_STACK);
        if(ret) {
            printf("Failure: crypto_sign_keypair\r\n");
            panic();
        }
	printf("crypto_sign_keypair OK! Took %lld cycles, stack usage = %ld bytes, global tables usage = %ld bytes, sum = %ld bytes\r\r\n", t1-t0, stack_usage, embedded_sram_size, stack_usage + embedded_sram_size);
	print_alloc_usage("crypto_sign_keypair");

#ifdef BENCHMARK
        for(int num=0; num<NUMBER_OF_BENCHES; num++)
            btimer_count(&timers[num]);
#endif

        // Select the message
        #define MLEN 32
        uint8_t m[MLEN] = {1, 2, 3, 4};
        uint8_t m2[MLEN] = {0};
        unsigned long long m2len = 0;

        // Sign the message
        uint8_t sm[MLEN+CRYPTO_BYTES];
        unsigned long long smlen = 0;
	reset_alloc_usage();
	spray_stack(MAX_SPRAY_STACK);
        btimer_start(&timers_algos[B_SIGN_ALGO]);
	t0 = hal_get_cycles();
        ret = crypto_sign(sm, &smlen, m, MLEN, sk);
	t1 = hal_get_cycles();
        btimer_end(&timers_algos[B_SIGN_ALGO]);
	stack_usage = check_stack(MAX_SPRAY_STACK);
        if(ret) {
            printf("Failure: crypto_sign\r\n");
            panic();
        }
	printf("crypto_sign OK! Took %lld cycles, stack usage = %ld bytes, global tables usage = %ld bytes, sum = %ld bytes\r\r\n", t1-t0, stack_usage, embedded_sram_size, stack_usage + embedded_sram_size);
	print_alloc_usage("crypto_sign");

	reset_alloc_usage();
	spray_stack(MAX_SPRAY_STACK);
        btimer_start(&timers_algos[B_VERIFY_ALGO]);
	t0 = hal_get_cycles();
	ret = crypto_sign_open(m2, &m2len, sm, smlen, pk);
	t1 = hal_get_cycles();
        btimer_end(&timers_algos[B_VERIFY_ALGO]);
	stack_usage = check_stack(MAX_SPRAY_STACK);
        if(ret) {
            printf("Failure: crypto_sign_open\r\n");
            panic();
        }
	printf("crypto_sign_open OK! Took %lld cycles, stack usage = %ld bytes, global tables usage = %ld bytes, sum = %ld bytes\r\r\n", t1-t0, stack_usage, embedded_sram_size, stack_usage + embedded_sram_size);
	print_alloc_usage("crypto_sign_open");

        if(m2len != MLEN) {
            printf("Failure: message size does not match\r\r\n");
            panic();
        }
        for(int h=0; h<MLEN; h++){
            if(m[h] != m2[h]) {
                printf("Failure: message does not match (char %d)\r\n", h);
            	panic();
            }
        }
        // Display the 'nonce' to have the number of iterations of the PoW (extract it from the signature)
        uint8_t *_nonce = &sm[smlen-4];
	uint32_t nonce = ((uint32_t)_nonce[0]) | ((uint32_t)_nonce[1] << 8) | ((uint32_t)_nonce[2] << 16) | ((uint32_t)_nonce[3] << 24);
	printf("[+] PoW number of iterations: %ld\r\n", nonce);

    // Display Infos
    printf("===== SUMMARY =====\r\n");
    printf("Correctness: 1/1\r\n");
    printf("\r\n");

    printf("Timing in ms:\r\n");
    printf(" - Key Gen: %.2f ms (std=%.2f)\r\n",
        btimer_get(&timers_algos[B_KEY_GENERATION]),
        0.00
    );
    printf(" - Sign:    %.2f ms (std=%.2f)\r\n",
        btimer_get(&timers_algos[B_SIGN_ALGO]),
        0.00
    );
    printf(" - Verify:  %.2f ms (std=%.2f)\r\n",
        btimer_get(&timers_algos[B_VERIFY_ALGO]),
        0.00
    );
    printf("\r\n");

    printf("Communication cost:\r\n");
    printf(" - PK size: %ld B\r\n", CRYPTO_PUBLICKEYBYTES);
    printf(" - SK size: %ld B\r\n", CRYPTO_SECRETKEYBYTES);
    printf(" - Signature size (MAX): %ld B\r\n", CRYPTO_BYTES);
    printf(" - Signature size: %lld B (std=%.0f)\r\n", smlen, 0.00);
    printf("\r\n");

    #ifdef BENCHMARK_CYCLES
    printf("Timing in cycles:\r\n");
    printf(" - Key Gen: %.2f cycles\r\n", btimer_get_cycles(&timers_algos[B_KEY_GENERATION]));
    printf(" - Sign:    %.2f cycles\r\n", btimer_get_cycles(&timers_algos[B_SIGN_ALGO]));
    printf(" - Verify:  %.2f cycles\r\n", btimer_get_cycles(&timers_algos[B_VERIFY_ALGO]));
    printf("\r\n");
    #endif

    #ifdef BENCHMARK
    printf("\r\n===== DETAILED BENCHMARK =====\r\n");
    printf(" - Signing\r\n");
    display_timer("BLC.Commit", BS_BLC_COMMIT);
    display_timer("[BLC.Commit] Expand Trees", BS_BLC_EXPAND_TREE);
    display_timer("[BLC.Commit] Seed Commit", BS_BLC_SEED_COMMIT);
    display_timer("[BLC.Commit] PRG", BS_BLC_PRG);
    display_timer("[BLC.Commit] XOF", BS_BLC_XOF);
    display_timer("[BLC.Commit] Arithm", BS_BLC_ARITH);
    display_timer("PIOP.Compute", BS_PIOP_COMPUTE);
    display_timer("[PIOP.Compute] ExpandMQ", BS_PIOP_EXPAND_MQ);
    display_timer("[PIOP.Compute] Expand Batching Mat", BS_PIOP_EXPAND_BATCHING_MAT);
    display_timer("[PIOP.Compute] Matrix Mul Ext", BS_PIOP_MAT_MUL_EXT);
    display_timer("[PIOP.Compute] Compute t1", BS_PIOP_COMPUTE_T1);
    display_timer("[PIOP.Compute] Compute P_zi", BS_PIOP_COMPUTE_PZI);
    display_timer("[PIOP.Compute] Batch and Mask", BS_PIOP_BATCH_AND_MASK);
    display_timer("Sample Challenge", BS_SAMPLE_CHALLENGE);
    display_timer("BLC.Open", BS_BLC_OPEN);
    printf(" - Others\r\n");
    display_timer("Pin A", B_PIN_A);
    display_timer("Pin B", B_PIN_B);
    display_timer("Pin C", B_PIN_C);
    display_timer("Pin D", B_PIN_D);
    #endif

	printf("END SERIAL COMM\r\n");
	while(1){}

	return 0;
}
