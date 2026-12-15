# MQOM for embedded devices

The current repository provides a standalone firmware for STM32 (and QEMU, for hardware-free
testing) to reproduce the memory/speed profiles of **MQOM v3**, the round-3 NIST PQC submission.
We have used the `arm-none-eabi-gcc` toolchain in version `14.2.1`: please use it to reproduce
the results.

## Targets

Although MQOM3 could be compiled for any embedded target thanks to its portable C code,
we focus on this repository on the Cortex-M4 target with the possible usage of dedicated assembly
for AES-128 and Keccak. We provide a compilation for four possible targets:

- The [STM32F4Discovery](https://www.st.com/en/evaluation-tools/stm32f4discovery.html) board featuring
the STM32F407 MCU with 1MB of flash and 192kB of SRAM (split into non-contiguous 128kB of regular SRAM and
64kB of CCRAM, we hence only use 128kB in the current project as CCRAM additional usage is more convoluted).
The MCU supports up to 168MHz of frequency, but we use it only at 24MHz to get zero wait-state
with the flash (which is the usual benchmarking profile). For the serial communication, we use
**USART2** (`PA2` and `PA3` pins), and you will need a dedicated 3.3V UART TTL connector to connect the board to a PC.
`BOARD=stm32discovery`.

- The [STM32L4R5ZINucleo](https://www.st.com/en/evaluation-tools/nucleo-l4r5zi.html) board featuring
the STM32L4R5 MCU with 2MB of flash and 640kB of SRAM (split in three contiguous banks). The MCU supports
up to 120MHz of frequency, but we use it only at 16MHz to get zero wait-state
with the flash (which is the usual benchmarking profile). For the serial communication, we use
**LPUART1** which is wired to the micro-USB connector of the board, usually appearing as `/dev/ttyACM1` on Linux hosts.
`BOARD=nucleol4r5zi`.

- The [LEIA board](https://h2lab.github.io/smartleia.github.io/target.html) (STM32F437) - the only target
with an AES-128 hardware accelerator (a CRYP peripheral), used by the **Hardware** profile
(see the "MQOM3 profiles" section below). Every other profile runs on it too (same Cortex-M4 core),
just without the hardware-AES benefit. `BOARD=leia`.

- **QEMU** (`mps2-an386` machine model), for hardware-free local testing: builds and runs identically
to a real board (`make ... qemu` instead of flashing), with two caveats - no calibrated cycle counter
(`Took N cycles` lines read `0`; wall-clock `ms` timings and memory/stack figures are still real and
board-independent), and no hardware-AES accelerator (so the Hardware profile can be build-verified
there but not meaningfully run). `BOARD=qemu_mps2`.

See [tools/reproduce_variant.py](tools/reproduce_variant.py) for a script that automates building,
running (QEMU or a real board), and tabulating results across all profiles - see its own section below.

## Compilation

The first step before compiling is to fetch the MQOM upstream source code with:

```sh
$ make fetch_mqom_git
```

Every MQOM3 build requires an explicit `MQOM3_VARIANT` (there is no default) - the security category,
base field, memory/speed tradeoff, and BLC scheme, e.g. `cat1_gf16_fast_ct` (see "Scheme Variant Naming"
in the upstream `project_mqom/mqom3_ref/README.md` for the naming convention) - plus a set of
`MQOM3_OPTIONS` compile flags selecting the actual profile (LUT / Balanced / memopt / Hardware).
The simplest working example, on QEMU (no hardware needed):

```sh
$ make clean && BOARD=qemu_mps2 MQOM3_VARIANT=cat1_gf16_fast_ct MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 USE_GF256_TABLE_LOG_EXP=1 RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=1 NON_CONSTANT_TIME_LUT=1 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=5 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 BLC_SEEDCOMMIT_CACHE=1 BLC_SEEDEXPAND_CACHE=1 RIJNDAEL_OPT_ARMV7M=1" make firmware
```

Replace `BOARD=qemu_mps2` with `BOARD=nucleol4r5zi`, `BOARD=stm32discovery`, or `BOARD=leia` to target
real hardware instead. The firmware (`ELF` and `bin`) is produced in the [embedded_CM4](embedded_CM4)
folder as `main.elf` / `main.bin`.

**Note:** `MQOM3_VARIANT` must be passed as a top-level `make` argument (underscored,
e.g. `cat1_gf16_fast_ct`), not nested hyphenated inside `MQOM3_OPTIONS`, which is
not MQOM3's convention.

## Advanced compilation and options

The full LUT / Balanced / memopt / Hardware profile compile lines, for every (category, field,
speed tradeoff, BLC scheme) combination we've verified, are documented exhaustively in the
"MQOM3 profiles" section below - that's the place to look for a ready-to-use, tested `MQOM3_OPTIONS`
string. This section just explains the mechanism.

`MQOM3_OPTIONS` is a space-separated list of `FLAG=value` toggles forwarded as `-D` defines to the
compiler; every toggle documented in the upstream `project_mqom/mqom3_ref/README.md` is accessible
this way. `MQOM3_VARIANT` selects the scheme instance and follows `cat{1,3,5}_gf{2,16}_{fast,short,shorter}_{ct,ot}`
(hyphens become underscores relative to the spec's own naming) - e.g. swapping `cat1_gf16_fast_ct` for
`cat5_gf16_short_ot` in any of the compile lines below switches security category, speed/size tradeoff,
and BLC scheme in one go; the flag set otherwise stays the same (verified: the memory/speed profile
flags are category-independent, only the variant string changes - see "Other security categories" in
the "MQOM3 profiles" section).

**NOTE:** Beware that depending on the variant and options you select for MQOM3 compilation, the memory
usage might exceed the board SRAM, in which case the firmware will usually **silently fail** at runtime
because of a stack overflow. This is especially true for the STM32F4Discovery board that is limited to
128kB of SRAM. Please select your compilation options with care - or use `BOARD=qemu_mps2` first, which
reports real stack/memory usage without any hardware risk.

### Typical output

Running the compile line above (`BOARD=qemu_mps2`, `cat1_gf16_fast_ct`, LUT profile) via
`QEMU_LOG=/tmp/x.log QEMU_TIMEOUT=20 make BOARD=qemu_mps2 qemu` gives:

```sh
[+] HAL setup done for qemu_mps2 (clock CLOCK_BENCHMARK)
=== Welcome to MQOM3 embedded tests on board qemu_mps2
===== SCHEME CONFIG =====
[API] Algo Name: MQOM3-L1-gf16-fast-ct
[API] Algo Version: 1.00
Instruction Sets: [Platform = ARM (32-bit)]
Configuration elements:
  Keccak implementation: armv7m
  Keygen: memopt
  Verify: default
  PIOP: bitslice (see below for specific implementation type)
    PIOP cache OFF
  BLC: memopt
    BLC_NB_LEAF_SEEDS_IN_PARALLEL 32
    SeedExpand cache ON
    SeedCommit cache ON
    BLC_NO_FAST_FOLDING OFF
    SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG 5
    GGMTREE_NB_ENC_CTX_IN_MEMORY 1
  Rijndael implementation: Rijndael table (usually NON constant time, constant time on embedded platforms without cache to SRAM) (Variant ASM optimized for ARMv7M micro-architecture)
  Rijndael public implementation: Rijndael pub table
  Fields implementation: Fields ref implementation with (constant time on embedded platforms without cache to SRAM) log/exp GF(256) mult tables (pure C)
  Fields bitslice implementation: Fields bitsliced composite (public jump)
  MISC options:
    - USE_ENC_X8: OFF
    - USE_XOF_X4: OFF
    - BLC_SEEDEXPAND_CACHE: ON
    - USE_ENC_CTX_CLEANSING: OFF
Debug: On
crypto_sign_keypair OK! Took 0 cycles, stack usage = 1080 bytes, global tables usage = 2048 bytes, sum = 3128 bytes
[+] Malloc stats crypto_sign_keypair: Peak Usage is 0 bytes
  => crypto_sign_keypair total mem usage: 3128
crypto_sign OK! Took 0 cycles, stack usage = 9124 bytes, global tables usage = 2048 bytes, sum = 11172 bytes
[+] Malloc stats crypto_sign: Peak Usage is 0 bytes
  => crypto_sign total mem usage: 11172
  => crypto_sign PoW adjusted cycles = 0 (PoW is 78 iterations)
crypto_sign_open OK! Took 0 cycles, stack usage = 9708 bytes, global tables usage = 2048 bytes, sum = 11756 bytes
[+] Malloc stats crypto_sign_open: Peak Usage is 0 bytes
  => crypto_sign_open total mem usage: 11756
[+] PoW number of iterations: 78
===== SUMMARY =====
Correctness: 1/1

Timing in ms:
 - Key Gen: 10.00 ms (std=0.00)
 - Sign:    80.00 ms (std=0.00)
 - Verify:  70.00 ms (std=0.00)

Communication cost:
 - PK size: 60 B
 - SK size: 88 B
 - Signature size (MAX): 3248 B
 - Signature size: 3280 B (std=0)

Timing in cycles:
 - Key Gen: 0.00 cycles
 - Sign:    0.00 cycles
 - Verify:  0.00 cycles

END SERIAL COMM
```

("Took 0 cycles" / "0.00 cycles" throughout: QEMU has no calibrated cycle counter, so raw `DWT_CYCCNT`
reads always come back 0 - this is a QEMU-only artifact, not a real measurement. Stack/memory usage
and the `ms` wall-clock timings are real and board-independent; a real board additionally gives real,
non-zero cycle counts.)

The `PoW adjusted cycles` line estimates what `Sign()` would have cost at the theoretically expected
number of grinding trials instead of whatever this one random run's nonce happened to need, using an
integer-only per-build measurement (no floats) - see `embedded_CM4/mqom3_embedded_pow_common.h` for
the detail; `[+] PoW number of iterations: N` is the raw trial count actually observed.

### Detailed per-phase benchmarks (`BENCHMARK=1`)

Adding `BENCHMARK=1` activates fine-grained cycle/time probes throughout BLC and PIOP (this also
implies `BENCHMARK_CYCLES`). It goes inside `MQOM3_OPTIONS` like any other toggle: the Makefile
expands that variable as environment assignments in front of the upstream `make`, which reads a
plain `ifeq ($(BENCHMARK),1)`. This is what `tools/reproduce_variant.py --sign-breakdown` does:

```sh
$ make clean && BOARD=qemu_mps2 MQOM3_VARIANT=cat1_gf16_fast_ct MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 USE_GF256_TABLE_LOG_EXP=1 RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=1 NON_CONSTANT_TIME_LUT=1 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=5 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 BLC_SEEDCOMMIT_CACHE=1 BLC_SEEDEXPAND_CACHE=1 RIJNDAEL_OPT_ARMV7M=1 BENCHMARK=1" make firmware
```

This appends a per-phase breakdown to the summary (again from a `BOARD=qemu_mps2` run, hence the `0`
cycle columns - a real board fills those in too):

```sh
 - Signing
   - BLC.Commit: 40.000000 ms (0.000000 cycles)
   - [BLC.Commit] Expand Trees: 10.000000 ms (0.000000 cycles)
   - [BLC.Commit] Seed Commit: 0.000000 ms (0.000000 cycles)
   - [BLC.Commit] PRG: 0.000000 ms (0.000000 cycles)
   - [BLC.Commit] XOF: 0.000000 ms (0.000000 cycles)
   - [BLC.Commit] Arithm: 30.000000 ms (0.000000 cycles)
   - PIOP.Compute: 20.000000 ms (0.000000 cycles)
   - [PIOP.Compute] ExpandMQ: 0.000000 ms (0.000000 cycles)
   - [PIOP.Compute] Expand Batching Mat: 0.000000 ms (0.000000 cycles)
   - [PIOP.Compute] Matrix Mul Ext: 0.000000 ms (0.000000 cycles)
   - [PIOP.Compute] Compute t1: 0.000000 ms (0.000000 cycles)
   - [PIOP.Compute] Compute P_zi: 0.000000 ms (0.000000 cycles)
   - [PIOP.Compute] Batch and Mask: 0.000000 ms (0.000000 cycles)
   - Sample Challenge: 0.000000 ms (0.000000 cycles)
   - BLC.Open: 0.000000 ms (0.000000 cycles)
 - Others
   - Pin A: 0.000000 ms (0.000000 cycles)
   - Pin B: 0.000000 ms (0.000000 cycles)
   - Pin C: 0.000000 ms (0.000000 cycles)
   - Pin D: 0.000000 ms (0.000000 cycles)
```

One can notice a slight difference in Sign timings when compared to the version without details: this
is due to the small overhead induced by the measurement probes in the code. The "Sample Challenge"
probe here is the same one the `PoW adjusted cycles` line above reads from
(`timers[BS_SAMPLE_CHALLENGE]`) - `BENCHMARK=1` is a superset, activating every phase probe plus this
verbose (float-based) printout, rather than just that one.

### Checking KATs

Since the regular way of checking KATs (Known Answer Tests) is not compatible with embedded platforms,
we have included the KATs as embedded headers in [KAT_ref_tests/](KAT_ref_tests/). It is possible to
check these self-tests in the firmware with the following addition to `EXTRA_CFLAGS`:

```sh
$ make clean && BOARD=qemu_mps2 MQOM3_VARIANT=cat1_gf16_fast_ct MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 USE_GF256_TABLE_LOG_EXP=1 RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=1 NON_CONSTANT_TIME_LUT=1 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=5 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 BLC_SEEDCOMMIT_CACHE=1 BLC_SEEDEXPAND_CACHE=1 RIJNDAEL_OPT_ARMV7M=1" EXTRA_CFLAGS="-DEMBEDDED_KAT_TESTS -DEMBEDDED_KAT_NUM_TESTS=1" make firmware
```

The following lines then appear in the console output:
```sh
===== Embedded KAT tests for cat1_gf16_fast_ct (1 tests)
[+] OK: all tests passed ... (1) for cat1_gf16_fast_ct
```

The `-DEMBEDDED_KAT_NUM_TESTS=1` can be increased up to 100 (the number of NIST KATs), but beware that
executing all these test vectors can be very slow! `tools/reproduce_variant.py`'s `--kat`/`--kat-count`
options automate exactly this (see below) - preferred over hand-editing `EXTRA_CFLAGS` for routine use.

## MQOM3 profiles (LUT / Balanced / memopt, CT / OT)

This section documents three memory/speed trade-off profiles - **LUT** (fastest, table-based Rijndael/GF(256)),
**Balanced** (bitsliced Rijndael, still speed-oriented), and **memopt** (`SIGN_MEMOPT=1
VERIFY_MEMOPT=1`, batched per-execution processing, smallest memory footprint) - each
reproduced for both the **CT** (Correlated Trees) and **OT** (One Tree) BLC variants, and
both the **Fast** and **Short** tradeoffs of `cat1-gf16`. OT is additionally split into an
unbatched pass over the shared large tree (`-1`, `BLC_OT_BATCH_SIZE` left at its default,
i.e. the whole `TAU`) and a batched pass (`-2`) that trades a second tree traversal for a
smaller peak. The batch size is not a constant: the script computes `ceil(tau / 2)` per
variant, since `tau` grows with the security category and a fixed value would mean a
different number of passes at cat1, cat3 and cat5. That gives **9** (Fast) and **6**
(Short) at cat1 - the values used in the compile lines below - then 13/10 at cat3 and
18/13 at cat5.

The LUT profile indexes tables with secret data (`RIJNDAEL_TABLE=1`, `USE_GF256_TABLE_LOG_EXP=1`):
it is only constant time on platforms with constant-time accesses to the SRAM (no cache nor
prefetcher), with the tables in SRAM. MQOM3 refuses to build such table-based implementations on
secret data unless `NON_CONSTANT_TIME_LUT=1` explicitly accepts this - its compile lines below
carry it - and then always emits a `#warning`.

OT Balanced (both `-1` and `-2`) additionally carries `LARGE_GGM_TREE_INCR_BATCH=1`: it
batches 2 independently-keyed large-tree nodes per derivation step (1 x2 AES call instead of
2 separate ones), board-measured at -6% to -26% on Sign/Verify cycles for +0.3-0.9 KB stack
(see `project_mqom/mqom3_ref/README.md`'s OT-specific tuning section for the flag itself).
LUT and memopt deliberately do **not** set it: LUT is table-based Rijndael (no batching win,
board-measured ~0%), and memopt's baseline footprint is small enough that the same absolute
overhead costs it 12-29% relative - not worth it for a profile whose whole point is minimal
memory.

Replace `BOARD=nucleol4r5zi` with `BOARD=stm32discovery` for the other physical target, or
with `BOARD=qemu_mps2` to dry-run locally without hardware (`make firmware` then
`QEMU_TIMEOUT=90 make qemu`; look for the `total mem usage`/`Correctness` lines in the
output). The compile lines below already include every flag needed for correctness on OT
(`BLC_NO_FAST_FOLDING=1`/`BLC_NB_LEAF_SEEDS_IN_PARALLEL` are tuned per profile - see
`project_mqom/mqom3_ref/README.md`'s "Memory optimization" section for what each flag does).

Each table below reports KeyGen/Sign/Verify memory usage and cycle counts, measured **on real
hardware**: the 54 cat1/cat3/cat5 Fast/Short profiles on a `nucleol4r5zi` (54/54 runs
completed, no failure), via

```sh
$ python3 tools/reproduce_variant.py --board nucleol4r5zi --port /dev/ttyACM0 \
      --filter fast --filter short --output markdown
```

Cycles are core cycles at the **benchmark clock** (`CLOCK_BENCHMARK`, 16 MHz on this board):
the firmware runs straight off the internal oscillator with zero flash wait states, so the
counts reflect the core alone and are not polluted by memory stalls. Building with
`--clock fast` engages the PLL (16 -> 120 MHz) and finishes runs several times sooner, but
reintroduces those wait states - figures obtained that way are *not* comparable to the ones
below. Memory is in kB (decimal), no longer in bytes as in earlier revisions of this
document.

Rows marked ★
rely on lookup tables indexed by secret entries, and are therefore not constant-time.

### CT — Fast

- LUT:
```sh
$ make clean && BOARD=nucleol4r5zi MQOM3_VARIANT=cat1_gf16_fast_ct MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 USE_GF256_TABLE_LOG_EXP=1 RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=1 NON_CONSTANT_TIME_LUT=1 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=5 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 BLC_SEEDCOMMIT_CACHE=1 BLC_SEEDEXPAND_CACHE=1 RIJNDAEL_OPT_ARMV7M=1" make firmware
```
- Balanced:
```sh
$ make clean && BOARD=nucleol4r5zi MQOM3_VARIANT=cat1_gf16_fast_ct MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 GGMTREE_NB_ENC_CTX_IN_MEMORY=0 SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=5 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 BLC_SEEDCOMMIT_CACHE=1 BLC_SEEDEXPAND_CACHE=1 RIJNDAEL_OPT_ARMV7M=1" make firmware
```
- memopt:
```sh
$ make clean && BOARD=nucleol4r5zi MQOM3_VARIANT=cat1_gf16_fast_ct MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 PIOP_BITSLICE=0 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 GGMTREE_NB_ENC_CTX_IN_MEMORY=0 SIGN_MEMOPT=1 VERIFY_MEMOPT=1 PRG_ONE_RIJNDAEL_CTX=1 SEED_COMMIT_MEMOPT=1 PIOP_NB_PARALLEL_REPETITIONS_SIGN=6 PIOP_NB_PARALLEL_REPETITIONS_VERIFY=4 RIJNDAEL_TABLE_FORCE_IN_FLASH=1 SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=4 BLC_NB_LEAF_SEEDS_IN_PARALLEL=8 RIJNDAEL_OPT_ARMV7M=1" make firmware
```

| Profile | KeyGen (kB) | Sign (kB) | Verify (kB) | KGen (Mc) | Sign (Mc) | Verify (Mc) |
|---|---:|---:|---:|---:|---:|---:|
| LUT ★ | 3.24 | 12.18 | 10.91 | 9.10 | 56.81 | 54.37 |
| Balanced | 2.22 | 11.15 | 9.89 | 7.75 | 79.22 | 54.16 |
| memopt | 1.19 | 6.40 | 4.42 | 7.74 | 116.88 | 90.24 |

Signature size: 3316 B.

### CT — Short

Same three profiles, `MQOM3_VARIANT=cat1-gf16-short-ct`, `SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=7`,
`BLC_NB_LEAF_SEEDS_IN_PARALLEL=64` (LUT/Balanced only - memopt keeps `=8`):

- LUT:
```sh
$ make clean && BOARD=nucleol4r5zi MQOM3_VARIANT=cat1_gf16_short_ct MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 USE_GF256_TABLE_LOG_EXP=1 RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=1 NON_CONSTANT_TIME_LUT=1 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=7 BLC_NB_LEAF_SEEDS_IN_PARALLEL=64 BLC_SEEDCOMMIT_CACHE=1 BLC_SEEDEXPAND_CACHE=1 RIJNDAEL_OPT_ARMV7M=1" make firmware
```
- Balanced:
```sh
$ make clean && BOARD=nucleol4r5zi MQOM3_VARIANT=cat1_gf16_short_ct MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=7 BLC_NB_LEAF_SEEDS_IN_PARALLEL=64 BLC_SEEDCOMMIT_CACHE=1 BLC_SEEDEXPAND_CACHE=1 RIJNDAEL_OPT_ARMV7M=1" make firmware
```
- memopt:
```sh
$ make clean && BOARD=nucleol4r5zi MQOM3_VARIANT=cat1_gf16_short_ct MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 PIOP_BITSLICE=0 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 GGMTREE_NB_ENC_CTX_IN_MEMORY=0 SIGN_MEMOPT=1 VERIFY_MEMOPT=1 PRG_ONE_RIJNDAEL_CTX=1 SEED_COMMIT_MEMOPT=1 PIOP_NB_PARALLEL_REPETITIONS_SIGN=6 PIOP_NB_PARALLEL_REPETITIONS_VERIFY=4 RIJNDAEL_TABLE_FORCE_IN_FLASH=1 SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=4 BLC_NB_LEAF_SEEDS_IN_PARALLEL=8 RIJNDAEL_OPT_ARMV7M=1" make firmware
```

| Profile | KeyGen (kB) | Sign (kB) | Verify (kB) | KGen (Mc) | Sign (Mc) | Verify (Mc) |
|---|---:|---:|---:|---:|---:|---:|
| LUT ★ | 3.38 | 16.47 | 16.24 | 7.47 | 213.28 | 210.41 |
| Balanced | 2.37 | 16.35 | 15.28 | 6.42 | 327.39 | 210.02 |
| memopt | 1.34 | 6.52 | 4.61 | 6.41 | 406.10 | 232.33 |

Signature size: 2932 B.

### OT — Fast, unbatched ("-1", `BLC_OT_BATCH_SIZE` default = `TAU`)

- LUT-1:
```sh
$ make clean && BOARD=nucleol4r5zi MQOM3_VARIANT=cat1_gf16_fast_ot MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 USE_GF256_TABLE_LOG_EXP=1 RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=1 NON_CONSTANT_TIME_LUT=1 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 RIJNDAEL_OPT_ARMV7M=1" make firmware
```
- Bal-1:
```sh
$ make clean && BOARD=nucleol4r5zi MQOM3_VARIANT=cat1_gf16_fast_ot MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 RIJNDAEL_OPT_ARMV7M=1 LARGE_GGM_TREE_INCR_BATCH=1" make firmware
```
- Mem-1 (memopt):
```sh
$ make clean && BOARD=nucleol4r5zi MQOM3_VARIANT=cat1_gf16_fast_ot MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 PIOP_BITSLICE=0 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 SIGN_MEMOPT=1 VERIFY_MEMOPT=1 PRG_ONE_RIJNDAEL_CTX=1 SEED_COMMIT_MEMOPT=1 RIJNDAEL_TABLE_FORCE_IN_FLASH=1 RIJNDAEL_OPT_ARMV7M=1 BLC_NO_FAST_FOLDING=1 BLC_NB_LEAF_SEEDS_IN_PARALLEL=2 GGMTREE_NB_ENC_CTX_IN_MEMORY=0 PIOP_NB_PARALLEL_REPETITIONS_VERIFY=4" make firmware
```

| Profile | KeyGen (kB) | Sign (kB) | Verify (kB) | KGen (Mc) | Sign (Mc) | Verify (Mc) |
|---|---:|---:|---:|---:|---:|---:|
| LUT-1 ★ | 3.24 | 30.89 | 30.34 | 9.10 | 61.07 | 56.84 |
| Bal-1 | 2.22 | 30.74 | 29.32 | 7.75 | 87.07 | 56.61 |
| Mem-1 (memopt) | 1.19 | 13.79 | 13.65 | 7.74 | 146.87 | 102.19 |

Signature size: 3316 B.

### OT — Fast, batched ("-2", `BLC_OT_BATCH_SIZE=9`)

Same three compile lines as OT-Fast-1 above, with `BLC_OT_BATCH_SIZE=9` appended to
`MQOM3_OPTIONS`. The memopt profile additionally sets `PIOP_NB_PARALLEL_REPETITIONS_SIGN=6`,
which OT-1 deliberately leaves at its `TAU` default: batching the BLC window is what makes a
smaller PIOP sub-batch worth its extra recomputation. So for memopt:
`... BLC_NO_FAST_FOLDING=1 BLC_NB_LEAF_SEEDS_IN_PARALLEL=2 GGMTREE_NB_ENC_CTX_IN_MEMORY=0
PIOP_NB_PARALLEL_REPETITIONS_SIGN=6 PIOP_NB_PARALLEL_REPETITIONS_VERIFY=4
BLC_OT_BATCH_SIZE=9`.

| Profile | KeyGen (kB) | Sign (kB) | Verify (kB) | KGen (Mc) | Sign (Mc) | Verify (Mc) |
|---|---:|---:|---:|---:|---:|---:|
| LUT-2 ★ | 3.24 | 20.30 | 20.58 | 9.10 | 67.60 | 62.57 |
| Bal-2 | 2.22 | 20.44 | 19.49 | 7.75 | 101.26 | 62.29 |
| Mem-2 (memopt) | 1.19 | 9.81 | 9.00 | 7.74 | 198.16 | 108.70 |

Signature size: 3316 B.

### OT — Short, unbatched ("-1")

- LUT-1:
```sh
$ make clean && BOARD=nucleol4r5zi MQOM3_VARIANT=cat1_gf16_short_ot MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 USE_GF256_TABLE_LOG_EXP=1 RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=1 NON_CONSTANT_TIME_LUT=1 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 RIJNDAEL_OPT_ARMV7M=1" make firmware
```
- Bal-1:
```sh
$ make clean && BOARD=nucleol4r5zi MQOM3_VARIANT=cat1_gf16_short_ot MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 RIJNDAEL_OPT_ARMV7M=1 LARGE_GGM_TREE_INCR_BATCH=1" make firmware
```
- Mem-1 (memopt):
```sh
$ make clean && BOARD=nucleol4r5zi MQOM3_VARIANT=cat1_gf16_short_ot MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 PIOP_BITSLICE=0 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 SIGN_MEMOPT=1 VERIFY_MEMOPT=1 PRG_ONE_RIJNDAEL_CTX=1 SEED_COMMIT_MEMOPT=1 RIJNDAEL_TABLE_FORCE_IN_FLASH=1 RIJNDAEL_OPT_ARMV7M=1 BLC_NO_FAST_FOLDING=1 BLC_NB_LEAF_SEEDS_IN_PARALLEL=2 GGMTREE_NB_ENC_CTX_IN_MEMORY=0 PIOP_NB_PARALLEL_REPETITIONS_VERIFY=4" make firmware
```

Note that LUT-1/Bal-1 use `BLC_NB_LEAF_SEEDS_IN_PARALLEL=32` here too, **not** `64`: doubling
it for the Short tier (mirroring what CT does) inflates the per-execution large-tree pass
instead of shrinking with `TAU` the way it naturally does at `=32` (see the memory
investigation notes for the full explanation) - `32` is the correct, verified choice for OT
specifically, on both tiers.

| Profile | KeyGen (kB) | Sign (kB) | Verify (kB) | KGen (Mc) | Sign (Mc) | Verify (Mc) |
|---|---:|---:|---:|---:|---:|---:|
| LUT-1 ★ | 3.38 | 26.42 | 25.82 | 7.47 | 232.82 | 224.82 |
| Bal-1 | 2.37 | 26.50 | 24.78 | 6.42 | 377.50 | 224.51 |
| Mem-1 (memopt) | 1.34 | 11.54 | 11.20 | 6.42 | 692.21 | 339.65 |

Signature size: 2932 B.

### OT — Short, batched ("-2", `BLC_OT_BATCH_SIZE=6`)

Same three compile lines as OT-Short-1 above, with `BLC_OT_BATCH_SIZE=6` appended to
`MQOM3_OPTIONS` for LUT and Balanced. The memopt profile additionally sets
`PIOP_NB_PARALLEL_REPETITIONS_SIGN=6`, as in OT-Fast-2 above, and its tail reads
`... BLC_NO_FAST_FOLDING=1 BLC_NB_LEAF_SEEDS_IN_PARALLEL=2 GGMTREE_NB_ENC_CTX_IN_MEMORY=0
PIOP_NB_PARALLEL_REPETITIONS_SIGN=6 PIOP_NB_PARALLEL_REPETITIONS_VERIFY=4
BLC_OT_BATCH_SIZE=6`.

| Profile | KeyGen (kB) | Sign (kB) | Verify (kB) | KGen (Mc) | Sign (Mc) | Verify (Mc) |
|---|---:|---:|---:|---:|---:|---:|
| LUT-2 ★ | 3.38 | 17.50 | 17.64 | 7.47 | 269.69 | 257.19 |
| Bal-2 | 2.37 | 17.68 | 16.51 | 6.42 | 457.41 | 256.92 |
| Mem-2 (memopt) | 1.34 | 8.16 | 7.43 | 6.42 | 841.78 | 377.12 |

Signature size: 2932 B.

### Hardware (`BOARD=leia`, AES-128 hardware accelerator)

The [LEIA board](https://h2lab.github.io/smartleia.github.io/target.html) (STM32F437) has an AES-128 CRYP
peripheral; the `RIJNDAEL_EXTERNAL=1` backend routes Rijndael calls to it instead of the software table/
bitslice implementations. Available on **cat1 only**: cat3/cat5 use larger Rijndael-192/256, which the
accelerator (AES-128-only) can't handle. The profile is the Balanced one with the Rijndael backend
switched over (RIJNDAEL_BITSLICE/TABLE -> 0, RIJNDAEL_EXTERNAL -> 1, USE_ENC_CTX_CLEANSING -> 1,
GGMTREE_NB_ENC_CTX_IN_MEMORY raised to 3, memopt-style knobs explicitly kept off, same leaf-parallelism as
LUT/Balanced) - compile-verified for all 6 profiles below (`BOARD=leia`, links cleanly). No
`EXTRA_CFLAGS="-DEXTERNAL_COMMON_OVERRIDE ..."` is needed: `embedded_CM4/mqom3_embedded_aes_hw_override.c`
self-activates from `BOARD_HAS_HW_AES` (auto-set by `BOARD=leia`) + `RIJNDAEL_EXTERNAL=1`.

#### CT — Fast / Short

- Fast:
```sh
$ make clean && BOARD=leia MQOM3_VARIANT=cat1_gf16_fast_ct MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=1 USE_ENC_CTX_CLEANSING=1 USE_ENC_X8=0 USE_XOF_X4=0 GGMTREE_NB_ENC_CTX_IN_MEMORY=3 SIGN_MEMOPT=0 VERIFY_MEMOPT=0 PRG_ONE_RIJNDAEL_CTX=0 SEED_COMMIT_MEMOPT=0 RIJNDAEL_TABLE_FORCE_IN_FLASH=1 SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=5 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 RIJNDAEL_OPT_ARMV7M=1" make firmware
```
- Short: replace `MQOM3_VARIANT=cat1_gf16_fast_ct` with `cat1_gf16_short_ct`, and
  `SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=5 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32` with `=7`/`=64`.

| Profile | KeyGen (kB) | Sign (kB) | Verify (kB) | KGen (Mc) | Sign (Mc) | Verify (Mc) |
|---|---:|---:|---:|---:|---:|---:|
| Fast † | 0.99 | 9.70 | 8.82 | 6.27 | 46.85 | 44.76 |
| Short † | 1.14 | 14.76 | 13.99 | 5.01 | 161.29 | 158.47 |

Signature size: 3316 B (Fast), 2932 B (Short).

#### OT — Fast / Short, unbatched (-1) and batched (-2)

- Fast, unbatched:
```sh
$ make clean && BOARD=leia MQOM3_VARIANT=cat1_gf16_fast_ot MQOM3_OPTIONS="USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=1 USE_ENC_CTX_CLEANSING=1 USE_ENC_X8=0 USE_XOF_X4=0 SIGN_MEMOPT=0 VERIFY_MEMOPT=0 PRG_ONE_RIJNDAEL_CTX=0 SEED_COMMIT_MEMOPT=0 RIJNDAEL_TABLE_FORCE_IN_FLASH=1 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 RIJNDAEL_OPT_ARMV7M=1" make firmware
```
- Fast, batched: same as above with `BLC_OT_BATCH_SIZE=9` appended.
- Short (unbatched/batched): replace `MQOM3_VARIANT=cat1_gf16_fast_ot` with `cat1_gf16_short_ot` (leaf-
  parallelism `=32` stays the same on both tiers for OT, unlike CT); batched uses `BLC_OT_BATCH_SIZE=6`.

| Profile | KeyGen (kB) | Sign (kB) | Verify (kB) | KGen (Mc) | Sign (Mc) | Verify (Mc) |
|---|---:|---:|---:|---:|---:|---:|
| Hard-1 Fast † | 0.99 | 27.93 | 27.94 | 6.27 | 48.85 | 45.56 |
| Hard-2 Fast † | 0.99 | 17.43 | 18.10 | 6.27 | 53.21 | 49.29 |
| Hard-1 Short † | 1.14 | 23.65 | 23.33 | 5.01 | 170.35 | 163.98 |
| Hard-2 Short † | 1.14 | 14.98 | 15.06 | 5.01 | 197.85 | 187.71 |

Signature size: 3316 B (Fast), 2932 B (Short).

† Uses the AES-128 hardware accelerator, available on the LEIA board only. Measured on the
board itself (6/6 runs completed), at its own benchmark clock of **21 MHz** - so the cycle
counts here are directly comparable to the `nucleol4r5zi` ones above (both are zero-wait-state
core cycles), but the wall-clock times are not.

### Other security categories (cat3, cat5)

`tools/reproduce_variant.py` (see below) also supports **cat3** and **cat5** via `--filter cat3`/`--filter
cat5`: the same LUT/Balanced/memopt option strings documented above are category-independent (verified by
QEMU-building cat3/cat5 with cat1's exact flags - correctness passes unchanged); only the
`MQOM3_VARIANT` cat prefix changes (e.g. `cat3_gf16_fast_ct`, `cat5_gf16_short_ot`) - with the one
exception of `BLC_OT_BATCH_SIZE` on the OT-2 rows, which is `ceil(tau / 2)` and therefore 13/10 at
cat3 and 18/13 at cat5 rather than the 9/6 spelled out for cat1. The Hardware profile
stays cat1-only (see above). Not individually documented here as compile lines (54 combinations) - use the
script's `--list-variants`/`--list-filters` to explore them.

The figures below come from the same `nucleol4r5zi` campaign as the cat1 tables, same 16 MHz
benchmark clock.

#### cat3 (signature 7564 B Fast, 6556 B Short for CT; 7660 / 6556 B for OT)

| Profile | KeyGen (kB) | Sign (kB) | Verify (kB) | KGen (Mc) | Sign (Mc) | Verify (Mc) |
|---|---:|---:|---:|---:|---:|---:|
| CT Fast, LUT ★ | 7.74 | 24.31 | 21.40 | 57.94 | 311.07 | 300.12 |
| CT Fast, Balanced | 6.71 | 24.30 | 20.32 | 53.47 | 505.82 | 299.73 |
| CT Fast, memopt | 2.36 | 11.24 | 7.58 | 54.21 | 858.04 | 678.52 |
| CT Short, LUT ★ | 7.94 | 30.23 | 27.74 | 52.20 | 1255.23 | 1228.04 |
| CT Short, Balanced | 6.93 | 31.28 | 28.31 | 48.68 | 2267.16 | 1227.62 |
| CT Short, memopt | 2.58 | 11.52 | 8.33 | 49.40 | 2737.81 | 1542.33 |
| OT-1 Fast, LUT ★ | 7.74 | 61.74 | 62.44 | 57.94 | 328.44 | 310.65 |
| OT-1 Fast, Balanced | 6.71 | 61.81 | 61.42 | 53.47 | 545.71 | 309.86 |
| OT-1 Fast, memopt | 2.36 | 25.28 | 25.14 | 54.20 | 817.05 | 721.95 |
| OT-1 Short, LUT ★ | 7.94 | 54.10 | 54.78 | 52.20 | 1392.09 | 1360.80 |
| OT-1 Short, Balanced | 6.93 | 54.89 | 54.09 | 48.68 | 2643.55 | 1358.94 |
| OT-1 Short, memopt | 2.58 | 21.78 | 21.72 | 49.40 | 3955.10 | 1946.00 |
| OT-2 Fast, LUT ★ | 7.74 | 41.21 | 41.42 | 57.94 | 369.60 | 348.78 |
| OT-2 Fast, Balanced | 6.71 | 42.79 | 40.42 | 53.47 | 644.65 | 347.88 |
| OT-2 Fast, memopt | 2.36 | 18.88 | 16.38 | 54.21 | 1265.37 | 810.50 |
| OT-2 Short, LUT ★ | 7.94 | 38.62 | 38.75 | 52.20 | 1633.13 | 1587.79 |
| OT-2 Short, Balanced | 6.93 | 40.26 | 37.66 | 48.68 | 3221.83 | 1585.38 |
| OT-2 Short, memopt | 2.58 | 17.07 | 14.87 | 49.40 | 5023.80 | 2224.63 |

#### cat5 (signature 13540 B Fast, 12100 B Short for CT; 13380 / 11716 B for OT)

| Profile | KeyGen (kB) | Sign (kB) | Verify (kB) | KGen (Mc) | Sign (Mc) | Verify (Mc) |
|---|---:|---:|---:|---:|---:|---:|
| CT Fast, LUT ★ | 7.32 | 32.89 | 29.04 | 107.95 | 544.07 | 515.78 |
| CT Fast, Balanced | 6.30 | 32.35 | 28.46 | 96.56 | 818.23 | 526.09 |
| CT Fast, memopt | 1.94 | 13.81 | 8.48 | 97.86 | 1615.29 | 1469.72 |
| CT Short, LUT ★ | 7.58 | 40.14 | 36.84 | 97.14 | 1891.86 | 1876.18 |
| CT Short, Balanced | 6.58 | 41.58 | 38.34 | 88.51 | 3297.88 | 1874.01 |
| CT Short, memopt | 2.22 | 13.56 | 8.78 | 89.76 | 4393.15 | 2751.51 |
| OT-1 Fast, LUT ★ | 7.32 | 105.08 | 105.01 | 107.95 | 588.64 | 550.71 |
| OT-1 Fast, Balanced | 6.30 | 106.03 | 103.98 | 96.56 | 905.81 | 558.69 |
| OT-1 Fast, memopt | 1.94 | 40.50 | 41.04 | 97.87 | 1388.94 | 1540.01 |
| OT-1 Short, LUT ★ | 7.58 | 88.31 | 87.44 | 97.14 | 2012.96 | 1969.20 |
| OT-1 Short, Balanced | 6.58 | 89.42 | 86.41 | 88.51 | 3663.33 | 1966.63 |
| OT-1 Short, memopt | 2.22 | 33.50 | 33.20 | 89.76 | 5624.81 | 3248.46 |
| OT-2 Fast, LUT ★ | 7.32 | 64.50 | 65.19 | 107.96 | 643.72 | 602.24 |
| OT-2 Fast, Balanced | 6.30 | 66.26 | 64.18 | 96.56 | 1041.23 | 610.24 |
| OT-2 Fast, memopt | 1.94 | 27.58 | 24.12 | 97.87 | 2133.13 | 1695.58 |
| OT-2 Short, LUT ★ | 7.58 | 57.20 | 57.47 | 97.14 | 2317.82 | 2260.26 |
| OT-2 Short, Balanced | 6.58 | 59.02 | 56.38 | 88.51 | 4415.80 | 2258.00 |
| OT-2 Short, memopt | 2.22 | 23.58 | 20.61 | 89.75 | 7210.23 | 3542.48 |

Note that the `shorter` (GF(2)) family is **not** covered by this campaign, which filtered on
`--filter fast --filter short`; re-run with `--filter shorter` to add it.

## Flashing the firmware on the boards

- For STM32F4Discovery: when the `stlink` tool is used (and properly configured for access to USB), execute:
```sh
$ BOARD=stm32discovery make flash
```
When `openocd` tool is used (and properly configured for access to USB), execute:
```sh
$ BOARD=stm32discovery make ocd_flash
```

- For STM32L4R5ZINucleo: when the `stlink` tool is used (and properly configured for access to USB), execute:
```sh
$ BOARD=nucleol4r5zi make flash
```
When `openocd` tool is used (and properly configured for access to USB), execute:
```sh
$ BOARD=nucleol4r5zi make ocd_flash
```

## Reproducing the MQOM3 tables (`tools/reproduce_variant.py`)

Every MQOM3 table in this document was produced by `tools/reproduce_variant.py`, which builds each
profile, runs it, parses the UART output and formats the result. The compile lines quoted above are
the option strings this script emits, so the two cannot drift apart. Simplest run, no hardware:

```sh
$ python3 tools/reproduce_variant.py --board qemu_mps2
```

**Target and transport**
* `--board {qemu_mps2,nucleol4r5zi,stm32discovery,leia}` - `qemu_mps2` (default) needs no hardware;
  the others need `--port`. `leia` is the STM32F437 with its AES-128 accelerator and only runs the
  Hardware profiles;
* `--port PORT` - UART device, real boards only; `--verbose` echoes each serial line;
* `--timeout N` - run timeout in seconds. Default 90 for QEMU; for real boards 800 at cat1, x3 at
  cat3 and x6 at cat5. Passing a value disables that scaling and applies it everywhere;
* `--no-compile` / `--no-flash` - skip the build, resp. the flashing step;
* `--clock {benchmark,fast}` - `benchmark` (default) runs off the internal oscillator with zero
  flash wait states, which is what the tables above use. `fast` engages the PLL (16 -> 120 MHz on
  `nucleol4r5zi`, -> 168 MHz on the others) and finishes much sooner, but reintroduces those wait
  states, so the cycle columns are then *not* comparable to those tables. No effect on `qemu_mps2`,
  whose clock is fixed.

**Choosing what runs**
* `--filter TAG` (repeatable) - tags are `ct`/`ot`, `fast`/`short`/`shorter`, `lut`/`balanced`/
  `memopt`/`hardware`, `batch1`/`batch2`, `cat1`/`cat3`/`cat5`. Same-dimension tags OR, different
  dimensions AND. `--list-filters` prints them all;
* `--variant NAME` (repeatable) - match on leading name components, so `cat5` takes every cat5
  variant and `cat5_gf2_shorter_ot` just that one. Hyphens and underscores are interchangeable.
  ANDed with the tag filters - a contradiction between the two is reported as an error rather
  than silently yielding nothing; `--list-variants` prints the names;
* `--extra-options "FLAGS"` - appended after each profile's own `MQOM3_OPTIONS`. `make` keeps the
  last assignment, so this genuinely overrides a flag the profile already sets, rather than only
  adding new ones - unlike exporting `MQOM3_OPTIONS` yourself, which the script always shadows with
  the profile's own string. Applies to every run of the invocation, not per profile.

**What gets measured and shown**
* `--harness {default,presign,stream}` - `default` times KeyGen/Sign/Verify, `presign` splits
  signing into prepare/finalize, `stream` times the streamed verification API step by step. Each
  harness has its own result columns;
* `--kat` / `--kat-count N` - build with the embedded KAT self-test (`-DEMBEDDED_KAT_TESTS`) and
  check the UART output for `[+] OK: all tests passed` (2 vectors by default, capped at 100, the
  number of NIST vectors - large counts are slow);
* `--grinding-stats N` - sample the proof-of-work cost N times on-device, with a fresh random
  `sig_id` per sample and independently of any full `crypto_sign()` call, and report mean and
  standard deviation in Megacycles. Subject to the same QEMU cycle-counter caveat as the other
  cycle columns;
* `--sign-breakdown` - adds `BENCHMARK=1` and prints a per-post cycle breakdown of signing. The
  probes cost real cycles, so its totals will not match the main table. Signing only: upstream has
  no verification probes;
* `--stack-posts` - compiles with `-fstack-usage` and prints cumulative static stack per module
  (PIOP / BLC / GGM / XOF / Rijndael), for both signing and verification. Useful before tuning the
  batch parameters;
* `--output {markdown,latex,both}` (repeatable) - also print the tables in that format, in the
  specification's style: one table per profile, rows grouped by security category, with a Batching
  column giving the number of OT tree passes (`-` for CT). Stdout only, nothing is ever written to
  disk;
* `--show-mqom2`, `--show-correctness` add columns; `--no-cycles` and `--show-qemu-cycles` are
  mutually exclusive and control the cycle columns, hidden by default under QEMU which has no
  calibrated cycle counter. `--show-correctness` combines with `--kat`: a run whose KAT failed
  before the sign/verify loop could run shows `N/A (KAT failed)` rather than a bare `N/A`.

Pressing `Ctrl+C` during a real-board campaign dumps the results gathered so far as Markdown,
without interrupting the run; a second `Ctrl+C` within 1.5 s really stops it. (The script's own
`--help` still advertises a `D` hotkey - that is stale: the dump is wired to `SIGINT`, and no
key is read from stdin anywhere.) Requires `pyserial` for real boards; run from the repository
root.
