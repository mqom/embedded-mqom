#ifndef __MQOM3_EMBEDDED_POW_COMMON_H__
#define __MQOM3_EMBEDDED_POW_COMMON_H__

#include <stdint.h>
#include <mqom3_parameters.h>
#include <sample_challenge_sign.h>

extern uint64_t hal_get_cycles(void);

/* Grinding proof-of-work: adjust a single measured Sign()/Sign_finalize()
 * cycle count to what it would have cost at the theoretically expected
 * number of grinding trials, instead of whatever this one random run's
 * nonce happened to need.
 *
 * Integer-only, no floats. MQOM2's embedded harness used a hardcoded,
 * unmeasured 11800-cycles-per-trial constant and (1 << MQOM3_PARAM_W) as the
 * trial ceiling - wrong for OT, where MQOM3_PARAM_GRIND_WTOT (the real
 * exponent) diverges from W by up to ~8 bits (e.g. cat3_gf16_short_ot: W=2
 * vs WTOT=10.0, a 128x error). This replaces both pieces:
 *   - MQOM3_PARAM_GRIND_MEAN_TRIALS (the per-variant parameters header,
 *     precomputed round(2^(WTOT-1))) is the correct theoretical average
 *     trial count.
 *   - the per-trial cost is measured directly on this board/build by
 *     re-calling SampleChallenge() ourselves, standalone, with the sig_id
 *     extracted from the signature that was just produced (see
 *     mqom3_pow_measure_grinding_cycles below) - not by instrumenting
 *     sign.c/sign_memopt.c/sign_pre.c or benchmark.h/timing.c at all: those
 *     stay completely untouched, and the timed Sign()/Sign_finalize()
 *     window this adjusts is measured with zero probe overhead (no
 *     timers[]/btimer_t machinery is linked in for this at all).
 *
 * Caveat carried over unchanged from the reference implementation's own
 * grinding-statistics tooling (benchmark/bench.c): "trials = nonce + 1"
 * is exact for the scalar grinding path, but the batched DeriveChallenge_x2/
 * x4/x8 paths step nonces in groups of 2/4/8 and return the first valid
 * index within a group, so it slightly over/undercounts actual AES-check
 * evaluations there - a pre-existing modeling approximation, not something
 * introduced here. */

/* Extract the grinding trial count (nonce + 1) from a raw signature buffer:
 * sig_base = sig_id[DIGEST_SIZE] | salt[SALT_SIZE] | nonce[4] | ...
 * sig_base must point at the *raw* signature start - crypto_sign's sm = m ||
 * sig skips the leading message, so pass sm + mlen there; crypto_sign_
 * finalize's sig has no message prefix, pass it directly. */
static inline uint32_t mqom3_pow_extract_trials(const uint8_t *sig_base) {
	const uint8_t *_nonce = &sig_base[MQOM3_PARAM_DIGEST_SIZE + MQOM3_PARAM_SALT_SIZE];
	uint32_t nonce = ((uint32_t)_nonce[0]) | ((uint32_t)_nonce[1] << 8)
	                | ((uint32_t)_nonce[2] << 16) | ((uint32_t)_nonce[3] << 24);
	return nonce + 1;
}

/* Standalone, autonomous re-measurement of the real grinding cost for one
 * signature. SampleChallenge() (sample_challenge_sign.h) is a pure,
 * deterministic function of sig_id: no external state, same sig_id always
 * finds the same accepted nonce via the same AES/XOF work. Calling it again
 * here with the sig_id extracted from a signature that was *already*
 * produced by a real crypto_sign()/crypto_sign_finalize() therefore
 * reproduces the exact same search, giving a faithful, zero-bias cost
 * measurement of whichever variant (x2/x4/x8 batched, or scalar) is
 * actually compiled in - SampleChallenge itself already dispatches to the
 * right one internally, so there is no need to replicate that selection
 * here. This call is made outside of, and after, any timed Sign() window,
 * so it never perturbs that measurement. */
static inline int64_t mqom3_pow_measure_grinding_cycles(const uint8_t sig_id[MQOM3_PARAM_DIGEST_SIZE]) {
	uint16_t i_star_scratch[MQOM3_PARAM_TAU];
	uint8_t nonce_scratch[4];
	uint64_t t0, t1;

	t0 = hal_get_cycles();
	(void)SampleChallenge(sig_id, i_star_scratch, nonce_scratch);
	t1 = hal_get_cycles();
	return (int64_t)(t1 - t0);
}

/* Adjust measured_cycles (the full Sign()/Sign_finalize() cost) to what it
 * would cost at MQOM3_PARAM_GRIND_MEAN_TRIALS trials instead of
 * actual_trials, using this run's own directly-measured per-trial cost
 * (mqom3_pow_measure_grinding_cycles(sig_id) / actual_trials). Multiplies
 * before dividing to minimize rounding error. sig_id must be the sig_id of
 * the same signature actual_trials was extracted from. */
static inline int64_t mqom3_pow_adjusted_cycles(int64_t measured_cycles, const uint8_t sig_id[MQOM3_PARAM_DIGEST_SIZE], uint32_t actual_trials) {
	int64_t grinding_cycles, mean_trials, delta_trials, delta_cycles;
	if (actual_trials == 0) {
		return measured_cycles;
	}
	grinding_cycles = mqom3_pow_measure_grinding_cycles(sig_id);
	mean_trials = (int64_t)MQOM3_PARAM_GRIND_MEAN_TRIALS;
	delta_trials = mean_trials - (int64_t)actual_trials;
	delta_cycles = (delta_trials * grinding_cycles) / (int64_t)actual_trials;
	return measured_cycles + delta_cycles;
}

#ifdef GRINDING_STATS_ITERS

extern int randombytes(unsigned char *x, unsigned long long xlen);

/* 64-bit integer square root (binary digit-by-digit method), no floats/libm.
 * v fits in 63 bits here (a sum-of-squares of grinding cycle counts, see
 * mqom3_grinding_stats below), so the top bit of a uint64_t is never
 * touched and the "bit" starting point is safe. */
static inline uint64_t mqom3_isqrt_u64(uint64_t v) {
	uint64_t res = 0;
	uint64_t bit = (uint64_t)1 << 62;
	while (bit > v) {
		bit >>= 2;
	}
	while (bit != 0) {
		if (v >= res + bit) {
			v -= res + bit;
			res = (res >> 1) + bit;
		} else {
			res >>= 1;
		}
		bit >>= 2;
	}
	return res;
}

/* Grinding cost statistics (mean + standard deviation over n_samples),
 * entirely decoupled from a full Sign(): SampleChallenge() is a pure
 * function of sig_id alone (see mqom3_pow_measure_grinding_cycles above),
 * with no dependency on any key material, so sampling n_samples fresh
 * random sig_id values via randombytes() and timing each one gives a
 * faithful, real distribution of grinding cost without paying for
 * n_samples full BLC/PIOP signing rounds (sig_id is itself a hash digest
 * in real signing - statistically as good as randombytes() output for
 * driving the grinding search). Population variance + integer sqrt, no
 * floats. Assumes a single sample's cycle count comfortably fits in 31
 * bits (so its square fits in 62) and n_samples is modest enough that the
 * running sums stay well under 2^63 - true of any realistic embedded
 * grinding cost (low millions of cycles at most) and sample count. */
static inline void mqom3_grinding_stats(uint32_t n_samples, int64_t *out_mean, int64_t *out_stddev) {
	uint8_t sig_id[MQOM3_PARAM_DIGEST_SIZE];
	int64_t sum = 0;
	int64_t sum_sq = 0;
	int64_t mean, variance;
	uint32_t i;

	for (i = 0; i < n_samples; i++) {
		int64_t c;
		(void)randombytes(sig_id, sizeof(sig_id));
		c = mqom3_pow_measure_grinding_cycles(sig_id);
		sum += c;
		sum_sq += c * c;
	}
	mean = sum / (int64_t)n_samples;
	variance = (sum_sq / (int64_t)n_samples) - (mean * mean);
	if (variance < 0) {
		/* Integer-division rounding can push this slightly negative for
		 * near-constant samples; that is noise around a true variance of
		 * ~0, not a real negative variance. */
		variance = 0;
	}
	*out_mean = mean;
	*out_stddev = (int64_t)mqom3_isqrt_u64((uint64_t)variance);
}

#endif /* GRINDING_STATS_ITERS */

#endif /* __MQOM3_EMBEDDED_POW_COMMON_H__ */
