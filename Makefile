### MQOM upstream source related elements
MQOM2_GIT=https://github.com/mqom/mqom-v2.git
MQOM2_BRANCH=main
MQOM2_FOLDER=mqom-v2/
MQOM2_RELATIVE_FOLDER=../
MQOM2_OPTIONS?=MQOM2_VARIANT=cat1-gf16-fast-r3 USE_PRG_CACHE=0 USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 RIJNDAEL_OPT_ARMV7M=1 RIJNDAEL_TABLE=1 USE_GF256_TABLE_LOG_EXP=1

### Embedded related elements
CROSS_CC ?= arm-none-eabi-gcc

EXTRA_SRC=benchmark/timing.c $(MQOM2_RELATIVE_FOLDER)/embedded_CM4/mqom2_embedded_tests.c

# Embedded related stuff
EMBEDDED = embedded_CM4
MCU_CFLAGS=-march=armv7e-m -mtune=cortex-m4 -mfloat-abi=hard -mfpu=fpv4-sp-d16
MCU_CFLAGS+=-DCURRENT_BOARD=$(BOARD)
# For garbage collecting unused stuff
MCU_CFLAGS+=-fdata-sections -ffunction-sections
EXTRA_CFLAGS += $(MCU_CFLAGS) -DBARE_METAL_KAT_TESTS -I.
EXTERNAL_OBJS_EMBEDDED_=$(shell cd $(MQOM2_FOLDER) && CC="$(CROSS_CC)" EXTRA_SRC="$(EXTRA_SRC)" EXTRA_CFLAGS="$(EXTRA_CFLAGS)" $(MQOM2_OPTIONS) make --no-print-directory print_objects)
# Generate the object
EXTERNAL_OBJS_EMBEDDED=$(foreach OBJ, $(EXTERNAL_OBJS_EMBEDDED_),../$(MQOM2_FOLDER)/$(OBJ))
# Add bare metal KAT self-tests
EXTRA_SRC += $(MQOM2_RELATIVE_FOLDER)/KAT_ref_tests/KAT_tests.c

# Default to board nucleol4r5zi if the user did not choose one
BOARD ?= nucleol4r5zi

# The board has a hardware AES
ifeq ($(BOARD),leia)
  MCU_CFLAGS += -DBOARD_HAS_HW_AES
endif

# Allow to override the weak symbols for MQOM low-level API
MQOM2_OPTIONS += USE_WEAK_LOW_LEVEL_API=1

# Compile the MQOM objects
# We must have fetched MQOM upstream sources first
objects:
	@if [ ! -d "$(MQOM2_FOLDER)" ]; then echo "[-] The MQOM git folder does not seem to be present ... Have you executed 'make fetch_mqom_git'?" && false; fi
	cd $(MQOM2_FOLDER) && CC="$(CROSS_CC)" EXTRA_CFLAGS="$(EXTRA_CFLAGS)" BOARD=$(BOARD) EXTRA_SRC="$(EXTRA_SRC)" $(MQOM2_OPTIONS) make

# Compile the minimal firmware for CM4
firmware: objects
	cd $(EMBEDDED) && make clean && CC="$(CROSS_CC)" BOARD=$(BOARD) EXTERNAL_OBJS="$(EXTERNAL_OBJS_EMBEDDED)" make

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

fetch_mqom_git:
	@if [ -d "$(MQOM2_FOLDER)" ]; then echo "[-] The MQOM git folder seems to be already present ... If you want to fetch it again, remove it!" && false; fi
	@echo "[+] Fetching MQOM2 source tree from the git ..."
	git clone -b $(MQOM2_BRANCH) $(MQOM2_GIT)

all: objects

clean:
	@if [ -d "$(MQOM2_FOLDER)" ]; then cd $(MQOM2_FOLDER) && CC=$(CROSS_CC) make clean; fi
	rm -f embedded_CM4/mqom2_embedded_tests.o KAT_ref_tests/KAT_tests.o
	find . -name "*.su" -type f -delete
	cd $(EMBEDDED) && make clean

distclean: clean
	cd $(EMBEDDED) && make cleanall
	find . -name "*.o" -type f -delete
