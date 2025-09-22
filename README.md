# MQOM for embedded devices

The current repository aims at providing a standalone firmware for STM32 to reproduce
the results provided in MQOM specifications in version 2.1, in Section 3.4.2.
We have used the `arm-none-eabi-gcc` toolchain in version `14.2.1`: please use it to
reproduce the results.

## Targets

Although MQOM could be compiled for any embedded target thanks to its portable C code,
we focus on this repository on the Cortex-M4 target with the possible usage of dedicated assembly
for AES-128 and Keccak. We provide a compilation for two possible targets with different memory
profiles:

- The [STM32F4Discovery](https://www.st.com/en/evaluation-tools/stm32f4discovery.html) board featuring
the STM32F407 MCU with 1MB of flash and 192kB of SRAM (split into non-contiguous 128kB of regular SRAM and
64kB of CCRAM, we hence only use 128kB in the current project as CCRAM additional usage is more convoluted).
The MCU supports up to 168MHz of frequency, but we use it only at 24MHz to get zero wait-state
with the flash (which is the usual benchmarking profile). For the serial communication, we use
**USART2** (`PA2` and `PA3` pins), and you will need a dedicated 3.3V UART TTL connector to connect the board to a PC.

- The [STM32L4R5ZINucleo](https://www.st.com/en/evaluation-tools/nucleo-l4r5zi.html) board featuring
the STM32L4R5 MCU with 2MB of flash and 640kB of SRAM (split in three contiguous banks). The MCU supports
up to 120MHz of frequency, but we use it only at 16MHz to get zero wait-state
with the flash (which is the usual benchmarking profile). For the serial communication, we use
**LPUART1** which is wired to the micro-USB connector of the board, usually appearing as `/dev/ttyACM1` on Linux hosts.

## Compilation

The first step before compiling is to fetch the MQOM upstream source code with:

```sh
$ make fetch_mqom_git
```

Then, compiling the firmware for the STM32L4R5ZINucleo board is as simple as:

```sh
$ make clean && BOARD=nucleol4r5zi make firmware
```

Compiling for the STM32F4Discovery board is as simple as:

```sh
$ make clean && BOARD=stm32discovery make firmware
```

By default, the compilation is performed for the `cat1-gf16-fast-r5` variant of MQOM, but this can be easily modified (see the next section):
the produced firmware will reproduce Table 11 performance figures from the v2.1 specifications.
The firmware (`ELF` and `bin`) is produced in the [embedded_CM4](embedded_CM4) folder as `main.elf` / `main.bin`.

## Advanced compilation and options

All the toggles present in the MQOM implementation should be accessible during compilation. By default, the `Makefile`
activates:

```sh
MQOM2_OPTIONS?=MQOM2_VARIANT=cat1-gf16-fast-r3 USE_PRG_CACHE=0 USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_OPT_ARMV7M=1 RIJNDAEL_TABLE=1 USE_GF256_TABLE_LOG_EXP=1
```

This reads:
- Compile the `cat1-gf16-fast-r5` variant of MQOM.
- Use memory optimized PIOP, BLC and Keygen as we want to use the less possible SRAM.
- Also deactivate the PRG and PIOP caches as we want to save memory.
- Use the Rijndael table based implementation with `RIJNDAEL_TABLE=1`, and activate the dedicated ASM optimization for Cortex-M5 using `RIJNDAEL_OPT_ARMV7M=1` (this last option is only active of `cat1` though, and there is
a fall back to slower pure C implementation for other security levels).
- Use the log/exp table based multiplication for the GF(256) field (instead of the much slower reference implementation).

If one wants to compile with the same options but for say `cat5-gf2-short-r3`, this is the compilation line to use for the STM32L4R5ZINucleo board:

```sh
$ make clean && BOARD=nucleol4r5zi MQOM2_OPTIONS="MQOM2_VARIANT=cat5-gf2-short-r3 USE_PRG_CACHE=0 USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_OPT_ARMV7M=1 RIJNDAEL_TABLE=1 USE_GF256_TABLE_LOG_EXP=1" make firmware
```

Compiling the firmware to reproduce Table 12 from the v2.1 specification (i.e. using a larger 65kB multiplication table for GF(256) in SRAM) can be done with:
```sh
$ make clean && BOARD=nucleol4r5zi MQOM2_OPTIONS="MQOM2_VARIANT=cat1-gf16-fast-r3 USE_PRG_CACHE=0 USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_OPT_ARMV7M=1 RIJNDAEL_TABLE=1 USE_GF256_TABLE_MULT=1 GF256_MULT_TABLE_SRAM=1" make firmware
```
Note that `GF256_MULT_TABLE_SRAM=1` is present to enforce constant time, because by default the table is in flash (because it is quite large), yielding non-constant time accesses.


Finally, compiling the firmware to reproduce Table 13 from the v2.1 specification (i.e. conservative constant time for Cortex-M4 using "fixsliced" AES and SWAR SIMD for GF(256) multiplication) is done with:
```sh
$ make clean && BOARD=nucleol4r5zi MQOM2_OPTIONS="MQOM2_VARIANT=cat1-gf16-fast-r3 USE_PRG_CACHE=0 USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_OPT_ARMV7M=1" make firmware
```

In this last compilation case, we have removed all toggles regarding Rijndael and GF(256) since the "default" implementation is the conservative constant time. We have kept `RIJNDAEL_OPT_ARMV7M=1` to activate the ARM Cortex-M4 assembly
for AES-128.

The typical output of the previous compilation line on the serial console will be:


```sh
[+] Waiting for the user to press on 'g' to go ...
'g' received, go!
=== Welcome to MQOM2 embedded tests on board nucleol4r5zi
===== SCHEME CONFIG =====
[API] Algo Name: MQOM2-L1-gf16-fast-r3
[API] Algo Version: 1.00
Instruction Sets:
Configuration elements:
  Keygen: memopt
  PIOP: memopt
  BLC: memopt
    BLC_NB_SEED_COMMITMENTS_PER_HASH_UPDATE 1 (default)
    GGMTREE_NB_ENC_CTX_IN_MEMORY 1 (default)
  PRG cache OFF
  PIOP cache OFF
  Rijndael implementation: Rijndael bitslice (constant time) (Variant ASM optimized for ARMv7M micro-architecture)
  Fields implementation: Fields ref implementation (pure C)
Debug: On
crypto_sign_keypair OK! Took 21804185 cycles, stack usage = 2184 bytes, global tables usage = 1024 bytes, sum = 3208 bytes
[+] Malloc stats crypto_sign_keypair: Peak Usage is 0 bytes
crypto_sign OK! Took 163037356 cycles, stack usage = 12200 bytes, global tables usage = 1024 bytes, sum = 13224 bytes
[+] Malloc stats crypto_sign: Peak Usage is 0 bytes
crypto_sign_open OK! Took 147155491 cycles, stack usage = 11336 bytes, global tables usage = 1024 bytes, sum = 12360 bytes
[+] Malloc stats crypto_sign_open: Peak Usage is 0 bytes
[+] PoW number of iterations: 732
===== SUMMARY =====
Correctness: 1/1

Timing in ms:
 - Key Gen: 1370.00 ms (std=0.00)
 - Sign:    10190.00 ms (std=0.00)
 - Verify:  9200.00 ms (std=0.00)

Communication cost:
 - PK size: 60 B
 - SK size: 88 B
 - Signature size (MAX): 3484 B
 - Signature size: 3516 B (std=0)

END SERIAL COMM
```

As we can see, we have the confirmation that `MQOM2-L1-gf16-fast-r3` is indeed running, and we have the various options detailed (memopt variants for PIOP, BLC, Keygen, Rijndael and fields implementations, etc.).
We also have information about the number of cycles taken by Keygen, Sign and Verify, as well as their memory consumption (in terms of stack, global variables and dynamic allocation).
As for the regular MQOM, it is possible to fetch more detailed benchmarks for the signature with the `BENCHMARK=1` toggle:

```sh
$ make clean && BOARD=nucleol4r5zi MQOM2_OPTIONS="MQOM2_VARIANT=cat1-gf16-fast-r3 USE_PRG_CACHE=0 USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_OPT_ARMV7M=1" BENCHMARK=1 make firmware
```


The result will be the following:

```sh
...
===== SUMMARY =====
Correctness: 1/1

Timing in ms:
 - Key Gen: 1370.00 ms (std=0.00)
 - Sign:    11180.00 ms (std=0.00)
 - Verify:  9200.00 ms (std=0.00)

Communication cost:
 - PK size: 60 B
 - SK size: 88 B
 - Signature size (MAX): 3484 B
 - Signature size: 3516 B (std=0)

Timing in cycles:
 - Key Gen: 21805341.00 cycles
 - Sign:    178774631.00 cycles
 - Verify:  147165737.00 cycles


 - Signing
   - BLC.Commit: 7520.000000 ms (120395028.000000 cycles)
   - [BLC.Commit] Expand Trees: 1540.000000 ms (24837667.000000 cycles)
   - [BLC.Commit] Seed Commit: 1500.000000 ms (23929507.000000 cycles)
   - [BLC.Commit] PRG: 3080.000000 ms (51154766.000000 cycles)
   - [BLC.Commit] XOF: 670.000000 ms (12090096.000000 cycles)
   - [BLC.Commit] Arithm: 120.000000 ms (3081654.000000 cycles)
   - PIOP.Compute: 3060.000000 ms (48894589.000000 cycles)
   - [PIOP.Compute] ExpandMQ: 1140.000000 ms (18191668.000000 cycles)
   - [PIOP.Compute] Expand Batching Mat: 0.000000 ms (359.000000 cycles)
   - [PIOP.Compute] Matrix Mul Ext: 1280.000000 ms (21657417.000000 cycles)
   - [PIOP.Compute] Compute t1: 310.000000 ms (4294622.000000 cycles)
   - [PIOP.Compute] Compute P_zi: 230.000000 ms (3585960.000000 cycles)
   - [PIOP.Compute] Batch and Mask: 0.000000 ms (7803.000000 cycles)
   - Sample Challenge: 520.000000 ms (8412339.000000 cycles)
   - BLC.Open: 50.000000 ms (746989.000000 cycles)
 - Others
   - Pin A: 0.000000 ms (0.000000 cycles)
   - Pin B: 0.000000 ms (0.000000 cycles)
   - Pin C: 0.000000 ms (0.000000 cycles)
   - Pin D: 0.000000 ms (0.000000 cycles)
```
One can notice a slight difference in Sign timings when compared to the version without details: this is due to the small
overhead induced by the measurement probes in the code.

Finally, if you want to check KATs (Known Answer Tests), and since the regular way of checking them is not
compatible with embedded platforms, we have included the KATs as embedded headers in [KAT_ref_tests/](KAT_ref_tests/).
It it possible to check these self-tests in the firmware with the following addition to the `EXTRA_CFLAGS`:

```sh
$ make clean && BOARD=nucleol4r5zi MQOM2_OPTIONS="MQOM2_VARIANT=cat1-gf16-fast-r3 USE_PRG_CACHE=0 USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_OPT_ARMV7M=1"  EXTRA_CFLAGS="-DEMBEDDED_KAT_TESTS -DEMBEDDED_KAT_NUM_TESTS=1" make firmware
```

The following line should then appear in the console output:
```sh
...
===== Embedded KAT tests for cat1_gf16_fast_r3 (1 tests)
[+] OK: all tests passed ... (1) for cat1_gf16_fast_r3
...
```

The `-DEMBEDDED_KAT_NUM_TESTS=1` can be increased up to 100 (the number of NIST KATs), but beware that executing all these test vectors can be very slow!

**NOTE:** Beware that depending on the variant and options you select for MQOM compilation, the memory usage might exceed the board SRAM, in which case
the firmware will usually **silently fail** at runtime because of a stack overflow. This is especially true for the STM32F4Discovery board that
is limited to 128kB of SRAM. Please select your compilation options with care.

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

## Using the Python script to reproduce

In order to automate the benchmarks and reproduce the elements from the specifications in v2.1, we also provide a dedicated
[Python script](bench_embedded.py) to be used with its [configuration file](embedded.conf) that contains the three profiles
(using large and log tables for GF(256), constant time, etc.). This script will automate benchmarks through the serial port
and store them in three `json` files that can be parsed to get cycles and memory usage for all the variants.
To execute it:

```sh
$ python3 bench_embedded.py bench -c embedded.conf all
```

**NOTE**: this script expects the `python-serial` package to be installed, and `st-utils` to be located in
the execution `PATH` for automatically flashing the board. Please ensure their proper installation beforehand.

In order to read the results, you can use any `json` parser, for instance:

```sh
$ jq < Nucleo_rijndaeltableasm_gf256logexptable_memopt.json
[
  {
    "path": "Nucleo_rijndaeltableasm_gf256logexptable_memopt",
    "name": "MQOM2-L1-gf2-short-r3",
    "version": 1.0,
    "instruction_sets": "",
    "compilation": "MQOM2_OPTIONS='RIJNDAEL_OPT_ARMV7M=1 USE_GF256_TABLE_MULT=0 GF256_MULT_TABLE_SRAM=0 USE_GF256_TABLE_LOG_EXP=1 USE_PRG_CACHE=0 USE_PIOP_CACHE=0 MEMORY_EFFICIENT_KEYGEN=1 MEMORY_EFFICIENT_PIOP=1 MEMORY_EFFICIENT_BLC=1 RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=1 NO_FIELDS_REF_SWAR_OPT=0' EXTRA_CFLAGS='-DBENCHMARK_CYCLES=1'",
    "debug": "On",
    "correctness": 1,
    "keygen": [
      1320.0,
      0.0
    ],
    "sign": [
      19450.0,
      0.0
    ],
    "verif": [
      19480.0,
      0.0
    ],
    "pk_size": 52,
    "sk_size": 72,
    "sig_size_max": 2868,
    "sig_size": [
      2900,
      0
    ],
    "keygen_mem_stack_usage": 1928,
    "keygen_mem_global_usage": 6456,
    "keygen_mem_alloc_usage": 0,
    "sign_mem_stack_usage": 11592,
    "sign_mem_global_usage": 6456,
    "sign_mem_alloc_usage": 0,
    "verif_mem_stack_usage": 11008,
    "verif_mem_global_usage": 6456,
    "verif_mem_alloc_usage": 0,
    "PoW_iterations": 43,
    "timestamp": 1757755139.040064,
...
```

By default, the script supposes that the STM32L4R5ZINucleo board is plugged in on `/dev/ttyACM0` with a baudrate of 38400. You
can modify this behavior with the `-b` toggle to modify the board, `-s` toggle to modify the serial port, `--baud-rate` toggle to
change the baud rate. For example, switching to the STM32F4Discovery board on serial `/dev/ttyUSB1` would be:

```sh
$ python3 bench_embedded.py bench -b stm32discovery -s /dev/ttyUSB1 -c embedded.conf all
```

It is also possible to select specific variants or categories of variants. This is summarized by the help:

```sh
$ python3 bench_embedded.py bench -h
usage: bench_embedded.py bench [-h] [--verbose] [--compile-only] [-b B_BOARD] [-c B_CONF_FILE] [-o B_TO_CONF_FOLDER] [-s B_SERIAL] [--baud-rate B_BAUDRATE] [--erase]
                               {all,cat1,cat1_gf2,cat1_gf2_short,cat1_gf2_short_r3,cat1_gf2_short_r5,cat1_gf2_fast,cat1_gf2_fast_r3,cat1_gf2_fast_r5,cat1_gf16,cat1_gf16_short,cat1_gf16_short_r3,cat1_gf16_short_r5,cat1_gf16_fast,cat1_gf16_fast_r3,cat1_gf16_fast_r5,cat1_gf256,cat1_gf256_short,cat1_gf256_short_r3,cat1_gf256_short_r5,cat1_gf256_fast,cat1_gf256_fast_r3,cat1_gf256_fast_r5,cat3,cat3_gf2,cat3_gf2_short,cat3_gf2_short_r3,cat3_gf2_short_r5,cat3_gf2_fast,cat3_gf2_fast_r3,cat3_gf2_fast_r5,cat3_gf16,cat3_gf16_short,cat3_gf16_short_r3,cat3_gf16_short_r5,cat3_gf16_fast,cat3_gf16_fast_r3,cat3_gf16_fast_r5,cat3_gf256,cat3_gf256_short,cat3_gf256_short_r3,cat3_gf256_short_r5,cat3_gf256_fast,cat3_gf256_fast_r3,cat3_gf256_fast_r5,cat5,cat5_gf2,cat5_gf2_short,cat5_gf2_short_r3,cat5_gf2_short_r5,cat5_gf2_fast,cat5_gf2_fast_r3,cat5_gf2_fast_r5,cat5_gf16,cat5_gf16_short,cat5_gf16_short_r3,cat5_gf16_short_r5,cat5_gf16_fast,cat5_gf16_fast_r3,cat5_gf16_fast_r5,cat5_gf256,cat5_gf256_short,cat5_gf256_short_r3,cat5_gf256_short_r5,cat5_gf256_fast,cat5_gf256_fast_r3,cat5_gf256_fast_r5} [{all,cat1,cat1_gf2,cat1_gf2_short,cat1_gf2_short_r3,cat1_gf2_short_r5,cat1_gf2_fast,cat1_gf2_fast_r3,cat1_gf2_fast_r5,cat1_gf16,cat1_gf16_short,cat1_gf16_short_r3,cat1_gf16_short_r5,cat1_gf16_fast,cat1_gf16_fast_r3,cat1_gf16_fast_r5,cat1_gf256,cat1_gf256_short,cat1_gf256_short_r3,cat1_gf256_short_r5,cat1_gf256_fast,cat1_gf256_fast_r3,cat1_gf256_fast_r5,cat3,cat3_gf2,cat3_gf2_short,cat3_gf2_short_r3,cat3_gf2_short_r5,cat3_gf2_fast,cat3_gf2_fast_r3,cat3_gf2_fast_r5,cat3_gf16,cat3_gf16_short,cat3_gf16_short_r3,cat3_gf16_short_r5,cat3_gf16_fast,cat3_gf16_fast_r3,cat3_gf16_fast_r5,cat3_gf256,cat3_gf256_short,cat3_gf256_short_r3,cat3_gf256_short_r5,cat3_gf256_fast,cat3_gf256_fast_r3,cat3_gf256_fast_r5,cat5,cat5_gf2,cat5_gf2_short,cat5_gf2_short_r3,cat5_gf2_short_r5,cat5_gf2_fast,cat5_gf2_fast_r3,cat5_gf2_fast_r5,cat5_gf16,cat5_gf16_short,cat5_gf16_short_r3,cat5_gf16_short_r5,cat5_gf16_fast,cat5_gf16_fast_r3,cat5_gf16_fast_r5,cat5_gf256,cat5_gf256_short,cat5_gf256_short_r3,cat5_gf256_short_r5,cat5_gf256_fast,cat5_gf256_fast_r3,cat5_gf256_fast_r5} ...]
...
```

**NOTE**: beware that benchmarking all the variants can be very slow.

Finally, in case of any error during the script execution, by default the script resumes execution, i.e. the already benchmarked configurations and variants in `json` are detected and
not executed again. If you want to override this behaviour, i.e. benchmark again and erase the previous benchmark, please use the `--erase` toggle.
