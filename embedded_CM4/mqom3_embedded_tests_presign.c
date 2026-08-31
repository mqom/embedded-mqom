#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <math.h>
#include <api.h>
#include <sign_pre.h>
#include <benchmark/utils.h>
#include <benchmark.h>
#include <benchmark/timing.h>
#include "mqom3_embedded_pow_common.h"

#define STRINGIFY(x) #x
#define TOSTRING(x) STRINGIFY(x)

/* XXX:NOTE: only include the MQOM real API here because we might have "broke" the Rijndael
 * context to simplify stuff before */

__attribute__((weak)) int randombytes(unsigned char* x, unsigned long long xlen) {
    for(unsigned long long j=0; j<xlen; j++)
        x[j] = (uint8_t) rand();
    return 0;
}

extern uint64_t hal_get_cycles(void);
extern void panic(void);
        
extern void spray_stack(uint32_t max);
extern uint32_t check_stack(uint32_t max);

extern int embedded_KAT_tests(int num_tests);

//==============================================
//==============================================
//==============================================
//==============================================
#define B_KEY_GENERATION 0
#define B_SIGN_ALGO 1
#define B_VERIFY_ALGO 2
#define B_SIGN_PREPARE_ALGO 3
#define B_SIGN_FINALIZE_ALGO 4
#define NUMBER_OF_ALGO_BENCHES 5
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
/* External allocation */
extern long int alloc_peak_usage;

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

/* If no stack spraying is defind, default to conservative 50000 */
#ifndef MAX_SPRAY_STACK
#define MAX_SPRAY_STACK 50000
#endif


int main(int argc, char *argv[]){
        int ret;
        (void)argc;
        (void)argv;
        uint64_t t0, t1;
        uint32_t embedded_sram_size = (uint32_t)&_embedded_sram_size;
        btimer_t timers_algos[NUMBER_OF_ALGO_BENCHES];
        srand(0);

        printf("=== Welcome to MQOM3 embedded tests on board %s\r\r\n", TOSTRING(CURRENT_BOARD));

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
        if(stack_usage >= (uint32_t)MAX_SPRAY_STACK){
                printf("!!!!!! WARNING: stack usage %ld exceeds MAX_SPRAY_STACK = %ld, meaning measurement is lower bound ...\r\n", stack_usage, (uint32_t)MAX_SPRAY_STACK);
        }
        printf("crypto_sign_keypair OK! Took %lld cycles, stack usage = %ld bytes, global tables usage = %ld bytes, sum = %ld bytes\r\r\n", t1-t0, stack_usage, embedded_sram_size, stack_usage + embedded_sram_size);
        print_alloc_usage("crypto_sign_keypair");
        printf("  => crypto_sign_keypair total mem usage: %ld\r\n", stack_usage + embedded_sram_size + alloc_peak_usage);

#ifdef BENCHMARK
        for(int num=0; num<NUMBER_OF_BENCHES; num++)
            btimer_count(&timers[num]);
#endif

        // Select the message
        #define MLEN 32
        uint8_t m[MLEN] = {1, 2, 3, 4};
        uint8_t m2[MLEN] = {0};
        unsigned long long m2len = 0;

        // Sign the message. crypto_sign_finalize() (unlike crypto_sign()) writes
        // the *raw* signature alone into sig[MQOM3_SIG_SIZE] with siglen ==
        // MQOM3_SIG_SIZE - it does NOT prepend the message the way crypto_sign()'s
        // sm = m || sig does. sm/smlen (m || sig, NIST convention) is built
        // manually below, right before the crypto_sign_open() call that needs it.
        uint8_t sig[CRYPTO_BYTES];
        unsigned long long siglen = 0;

        // Prepare the signature
        uint8_t presig[MQOM3_PRESIG_SIZE];
        reset_alloc_usage();
        spray_stack(MAX_SPRAY_STACK);
        btimer_start(&timers_algos[B_SIGN_PREPARE_ALGO]);
        t0 = hal_get_cycles();
        ret = crypto_sign_prepare(presig, sk);
        t1 = hal_get_cycles();
        btimer_end(&timers_algos[B_SIGN_PREPARE_ALGO]);
        stack_usage = check_stack(MAX_SPRAY_STACK);
        btimer_count(&timers_algos[B_SIGN_PREPARE_ALGO]);
        if (ret) {
                printf("Failure: crypto_sign_prepare\r\n");
                panic();
        }
        if(stack_usage >= (uint32_t)MAX_SPRAY_STACK){
                printf("!!!!!! WARNING: stack usage %ld exceeds MAX_SPRAY_STACK = %ld, meaning measurement is lower bound ...\r\n", stack_usage, (uint32_t)MAX_SPRAY_STACK);
        }
        printf("crypto_sign_prepare OK! Took %lld cycles, stack usage = %ld bytes, global tables usage = %ld bytes, sum = %ld bytes\r\r\n", t1-t0, stack_usage, embedded_sram_size, stack_usage + embedded_sram_size);
        print_alloc_usage("crypto_sign_prepare");
        printf("  => crypto_sign_prepare total mem usage: %ld\r\n", stack_usage + embedded_sram_size + alloc_peak_usage);

        // Finalize the signature
        reset_alloc_usage();
        spray_stack(MAX_SPRAY_STACK);
        btimer_start(&timers_algos[B_SIGN_FINALIZE_ALGO]);
        t0 = hal_get_cycles();
        ret = crypto_sign_finalize(sig, &siglen, m, MLEN, sk, presig);
        t1 = hal_get_cycles();
        btimer_end(&timers_algos[B_SIGN_FINALIZE_ALGO]);
        stack_usage = check_stack(MAX_SPRAY_STACK);
        btimer_count(&timers_algos[B_SIGN_FINALIZE_ALGO]);
        if (ret) {
                printf("Failure: crypto_sign_finalize\r\n");
                panic();
        }
        if(stack_usage >= (uint32_t)MAX_SPRAY_STACK){
                printf("!!!!!! WARNING: stack usage %ld exceeds MAX_SPRAY_STACK = %ld, meaning measurement is lower bound ...\r\n", stack_usage, (uint32_t)MAX_SPRAY_STACK);
        }
        printf("crypto_sign_finalize OK! Took %lld cycles, stack usage = %ld bytes, global tables usage = %ld bytes, sum = %ld bytes\r\r\n", t1-t0, stack_usage, embedded_sram_size, stack_usage + embedded_sram_size);
        print_alloc_usage("crypto_sign_finalize");
        printf("  => crypto_sign_finalize total mem usage: %ld\r\n", stack_usage + embedded_sram_size + alloc_peak_usage);

        /* In MQOM3, sig = sig_id (DIGEST_SIZE) | salt (SALT_SIZE) | nonce (4 bytes) | ... */
        uint32_t nonce = mqom3_pow_extract_trials(sig);
        int64_t pow_adjusted = mqom3_pow_adjusted_cycles((int64_t)(t1 - t0), sig, nonce);
        printf("  => crypto_sign PoW adjusted cycles = %lld (PoW is %ld iterations)\r\n", (long long)pow_adjusted, (long)nonce);

        // Build sm = m || sig (NIST convention) for the standard crypto_sign_open()
        uint8_t sm[MLEN + CRYPTO_BYTES];
        memcpy(sm, m, MLEN);
        memcpy(sm + MLEN, sig, (size_t)siglen);
        unsigned long long smlen = MLEN + siglen;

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
        if(stack_usage >= (uint32_t)MAX_SPRAY_STACK){
                printf("!!!!!! WARNING: stack usage %ld exceeds MAX_SPRAY_STACK = %ld, meaning measurement is lower bound ...\r\n", stack_usage, (uint32_t)MAX_SPRAY_STACK);
        }
        printf("crypto_sign_open OK! Took %lld cycles, stack usage = %ld bytes, global tables usage = %ld bytes, sum = %ld bytes\r\r\n", t1-t0, stack_usage, embedded_sram_size, stack_usage + embedded_sram_size);
        print_alloc_usage("crypto_sign_open");
        printf("  => crypto_sign_open total mem usage: %ld\r\n", stack_usage + embedded_sram_size + alloc_peak_usage);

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
        printf("[+] PoW number of iterations: %ld\r\n", nonce);

    // Display Infos
    printf("===== SUMMARY =====\r\n");
    printf("Correctness: 1/1\r\n");
    printf("\r\n");
    printf("SIZE of SIGNATURE: %ld, SIZE of PRESIGNATURE: %ld\r\n", CRYPTO_BYTES, (long)MQOM3_PRESIG_SIZE);

#ifdef GRINDING_STATS_ITERS
        {
            int64_t grind_mean, grind_stddev;
            mqom3_grinding_stats(GRINDING_STATS_ITERS, &grind_mean, &grind_stddev);
            printf("[+] Grinding stats (N=%d): mean=%lld cycles, stddev=%lld cycles\r\n",
                   (int)GRINDING_STATS_ITERS, (long long)grind_mean, (long long)grind_stddev);
        }
#endif

        printf("END SERIAL COMM\r\n");
        while(1){}

        return 0;
}
