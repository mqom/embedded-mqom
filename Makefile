# Every recipe below computes its own EXTRA_CFLAGS/BOARD/MQOM3_OPTIONS/...
# and passes them explicitly to a nested "make" (e.g. "objects:" below into
# project_mqom/mqom3_ref, which itself recurses into sha3/). Without this,
# GNU Make auto-forwards any variable set on THIS Makefile's own command
# line (e.g. "make firmware EXTRA_CFLAGS=...") to every recursive make call
# via the MAKEFLAGS environment variable, and at each level that forwarded
# value has "command line" precedence - silently overriding the correct,
# locally-computed value each recipe explicitly tries to pass down (a
# recipe like 'EXTRA_CFLAGS="$(EXTRA_CFLAGS)" make' only sets a plain
# environment variable, which command-line precedence beats). unexport
# breaks that auto-forwarding chain so only what a recipe explicitly passes
# reaches the sub-make.
unexport MAKEFLAGS
### MQOM upstream source related elements
MQOM3_GIT=https://github.com/mqom/mqom-v3
MQOM3_BRANCH=main
MQOM3_FOLDER=mqom-v3
MQOM3_RELATIVE_FOLDER=../

### Embedded related elements
CROSS_CC ?= arm-none-eabi-gcc
CROSS_AR ?= arm-none-eabi-ar
CROSS_RANLIB ?= arm-none-eabi-ranlib

ifeq ($(MAT_MULT_TEST),1)
  EXTRA_SRC=benchmark/timing.c tests/matmul/bitsliced.c tests/matmul/bitsliced_cond.c tests/matmul/bitsliced_composite.c tests/matmul/bitsliced_composite_cond.c tests/matmul/test_matmul.c $(MQOM3_RELATIVE_FOLDER)/embedded_CM4/platform.c
else
  ifeq ($(RIJNDAEL_TEST),1)
    EXTRA_CFLAGS += -DEXTERNAL_HAL_GET_CYCLES -DNUM_TESTS_CYCLES=100
    EXTRA_SRC=benchmark/timing.c  rijndael/tests/test_rijndael.c $(MQOM3_RELATIVE_FOLDER)/embedded_CM4/platform.c $(MQOM3_RELATIVE_FOLDER)/embedded_CM4/mqom3_embedded_aes_hw_override.c
  else
    ifeq ($(PRESIGN_TEST),1)
      EXTRA_SRC=benchmark/timing.c $(MQOM3_RELATIVE_FOLDER)/embedded_CM4/mqom3_embedded_tests_presign.c $(MQOM3_RELATIVE_FOLDER)/embedded_CM4/platform.c $(MQOM3_RELATIVE_FOLDER)/embedded_CM4/mqom3_embedded_aes_hw_override.c
    else
      ifeq ($(VERIFY_STREAM_TEST),1)
        EXTRA_SRC=benchmark/timing.c $(MQOM3_RELATIVE_FOLDER)/embedded_CM4/mqom3_embedded_tests_streaming_verif.c $(MQOM3_RELATIVE_FOLDER)/embedded_CM4/platform.c $(MQOM3_RELATIVE_FOLDER)/embedded_CM4/mqom3_embedded_aes_hw_override.c
      else
        EXTRA_SRC=benchmark/timing.c $(MQOM3_RELATIVE_FOLDER)/embedded_CM4/mqom3_embedded_tests.c $(MQOM3_RELATIVE_FOLDER)/embedded_CM4/platform.c $(MQOM3_RELATIVE_FOLDER)/embedded_CM4/mqom3_embedded_aes_hw_override.c
      endif
    endif
  endif
endif

# Embedded related stuff
EMBEDDED = embedded_CM4
MCU_CFLAGS=-march=armv7e-m -mtune=cortex-m4 -mfloat-abi=hard -mfpu=fpv4-sp-d16
MCU_CFLAGS+=-DCURRENT_BOARD=$(BOARD)
# For garbage collecting unused stuff
MCU_CFLAGS+=-fdata-sections -ffunction-sections
override EXTRA_CFLAGS += $(MCU_CFLAGS) -DBARE_METAL_KAT_TESTS -I. -IKAT_ref_tests
EXTERNAL_OBJS_EMBEDDED_=$(shell cd $(MQOM3_FOLDER) && CC="$(CROSS_CC)" AR="$(CROSS_AR)" RANLIB="$(CROSS_RANLIB)" EXTRA_SRC="$(EXTRA_SRC)" EXTRA_CFLAGS="$(EXTRA_CFLAGS)" $(MQOM3_OPTIONS) make --no-print-directory print_objects)
# Generate the object
EXTERNAL_OBJS_EMBEDDED=$(foreach OBJ, $(EXTERNAL_OBJS_EMBEDDED_),../$(MQOM3_FOLDER)/$(OBJ))
# Add bare metal KAT self-tests
EXTRA_SRC += $(MQOM3_RELATIVE_FOLDER)/KAT_ref_tests/KAT_tests.c

ifeq ($(GEN_STATIC_STACK_ANALYSIS),1)
MCU_CFLAGS += -fstack-usage -fdump-ipa-cgraph
endif

# Default to board nucleol4r5zi if the user did not choose one
BOARD ?= nucleol4r5zi

# Adapt stack spraying depending on the board (and SRAM size)
ifeq ($(BOARD),nucleol4r5zi)
  MCU_CFLAGS += -DMAX_SPRAY_STACK=450000
else
  MCU_CFLAGS += -DMAX_SPRAY_STACK=50000
endif

# The board has a hardware AES
ifeq ($(BOARD),leia)
  MCU_CFLAGS += -DBOARD_HAS_HW_AES
endif

# Allow to override the weak symbols for MQOM low-level API
# NOTE: uses 'override' since plain '+=' is a silent no-op whenever
# MQOM3_OPTIONS is also set on the command line (command-line variables
# take precedence over in-makefile assignments unless overridden), which
# would otherwise drop USE_WEAK_LOW_LEVEL_API and turn every WEAK external
# Rijndael placeholder into a strong symbol clashing with the real override.
override MQOM3_OPTIONS += USE_WEAK_LOW_LEVEL_API=1

# Compile the MQOM objects
# We must have fetched MQOM upstream sources first
objects:
	@if [ ! -d "$(MQOM3_FOLDER)" ]; then echo "[-] The MQOM git folder does not seem to be present ... Have you executed 'make fetch_mqom_git'?" && false; fi
	cd $(MQOM3_FOLDER) && CC="$(CROSS_CC)" AR="$(CROSS_AR)" RANLIB="$(CROSS_RANLIB)" EXTRA_CFLAGS="$(EXTRA_CFLAGS)" BOARD=$(BOARD) EXTRA_SRC="$(EXTRA_SRC)" $(MQOM3_OPTIONS) make

# Compile the minimal firmware for CM4
# FIRMWARE_EXTRA_CFLAGS carries defines consumed by $(EMBEDDED)'s own sources
# (e.g. -DEMBEDDED_CLOCK_FAST, read by src/main.c). It is deliberately NOT
# EXTRA_CFLAGS: that one is built for the mqom3_ref build above and already
# carries $(MCU_CFLAGS) -DBARE_METAL_KAT_TESTS and KAT_ref_tests include paths,
# none of which belong to the firmware's own compilation.
firmware: objects
	cd $(EMBEDDED) && make clean && CC="$(CROSS_CC)" BOARD=$(BOARD) EXTERNAL_OBJS="$(EXTERNAL_OBJS_EMBEDDED)" EXTRA_CFLAGS="$(FIRMWARE_EXTRA_CFLAGS)" make

ocd_reset:
ifneq ($(BOARD),)
	cd $(EMBEDDED) && make ocd_reset
else
	@echo "[-] Error: target not available for local compilation ..."
endif

ocd_flash:
ifneq ($(BOARD),)
	cd $(EMBEDDED) && make ocd_flash
else
	@echo "[-] Error: target not available for local compilation ..."
endif

reset:
ifneq ($(BOARD),)
	cd $(EMBEDDED) && make reset
else
	@echo "[-] Error: target not available for local compilation ..."
endif

flash:
ifneq ($(BOARD),)
	cd $(EMBEDDED) && make flash
else
	@echo "[-] Error: target not available for local compilation ..."
endif

# QEMU emulation, e.g. "BOARD=qemu_mps2 make qemu" after a matching
# "BOARD=qemu_mps2 make firmware". Like flash/ocd_flash/reset above, this
# assumes firmware was already built for the same BOARD and does not
# rebuild. Which BOARD values are QEMU-capable (and which qemu-system-*
# binary/machine they map to - so this stays modular as non-ARM targets,
# e.g. RISC-V, get added) is entirely decided in $(EMBEDDED)'s own Makefile;
# this target only forwards BOARD and any QEMU_LOG/QEMU_MACHINE/QEMU_TIMEOUT
# overrides through the environment.
qemu:
ifneq ($(BOARD),)
	cd $(EMBEDDED) && make qemu
else
	@echo "[-] Error: target not available for local compilation ..."
endif

fetch_mqom_git:
	@if [ -d "$(MQOM3_FOLDER)" ]; then echo "[-] The MQOM git folder seems to be already present ... If you want to fetch it again, remove it!" && false; fi
	@echo "[+] Fetching MQOM3 source tree from the git ..."
	git clone -b $(MQOM3_BRANCH) $(MQOM3_GIT) $(MQOM3_FOLDER)

all: objects

clean:
	@if [ -d "$(MQOM3_FOLDER)" ]; then cd $(MQOM3_FOLDER) && CC=$(CROSS_CC) make clean; fi
	# Glob (not a fixed file list): mqom3_embedded_tests*.o/.d also catches
	# mqom3_embedded_tests_presign.o/.d and mqom3_embedded_tests_streaming_verif.o/.d
	# (and any future EXTRA_SRC harness sharing the prefix) - a hardcoded list here
	# previously went stale each time a new harness was added, silently re-linking
	# a leftover .o built for a different MQOM3_VARIANT/MQOM3_OPTIONS into the next
	# "make firmware" instead of recompiling it.
	rm -f embedded_CM4/mqom3_embedded_tests*.o embedded_CM4/mqom3_embedded_tests*.d KAT_ref_tests/KAT_tests.o KAT_ref_tests/KAT_tests.d ./embedded_CM4/mqom3_embedded_aes_hw_override.o ./embedded_CM4/mqom3_embedded_aes_hw_override.d ./embedded_CM4/platform.o ./embedded_CM4/platform.d
	find . -name "*.su" -type f -delete
	find . -name "*.cgraph" -type f -delete
	cd $(EMBEDDED) && make clean

distclean: clean
	cd $(EMBEDDED) && make cleanall
	find . -name "*.o" -type f -delete
