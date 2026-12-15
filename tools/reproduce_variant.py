#!/usr/bin/env python3
"""
reproduce_variant.py — Compile, run (QEMU or board), capture output and format
the MQOM3 memory/speed variant benchmarks: LUT / Balanced / memopt, for both
CT (Correlated Trees) and OT (One Tree), Fast and Short tradeoffs.

Adapted from embedded-experiments' tools/reproduce_table.py: same overall
build/capture/parse/format/filter architecture, but restructured around
MQOM3's LUT/Balanced/memopt profiles directly (there is no "paper table" to
reproduce for MQOM3 - these are the variants discussed and verified in the
round-3 memory investigation session) rather than a fixed table registry.
Rijndael/matmul micro-benchmarks are dropped (not part of that investigation).
Adds QEMU support (--board qemu_mps2, no serial port / flashing needed) and
markdown/LaTeX table output.

Usage:
    python3 tools/reproduce_variant.py --board qemu_mps2
    python3 tools/reproduce_variant.py --board nucleol4r5zi --port /dev/ttyACM0
    python3 tools/reproduce_variant.py --board qemu_mps2 --filter ot --filter memopt
    python3 tools/reproduce_variant.py --board qemu_mps2 --filter short
    python3 tools/reproduce_variant.py --board qemu_mps2 --variant cat5-gf2-shorter-ot
    python3 tools/reproduce_variant.py --board qemu_mps2 --variant cat5_gf2_shorter_ot --filter memopt
    python3 tools/reproduce_variant.py --board qemu_mps2 --output markdown
    python3 tools/reproduce_variant.py --board qemu_mps2 --output both    # markdown + latex
    python3 tools/reproduce_variant.py --board leia --port /dev/ttyACM0 --output both
    python3 tools/reproduce_variant.py --list-variants
    python3 tools/reproduce_variant.py --list-filters

While a campaign is running, a first Ctrl+C dumps the results gathered so far as Markdown
tables without interrupting it; a second Ctrl+C within 1.5 s really stops the run. The dump
is issued straight from the SIGINT handler rather than polled from the run loop, so it
appears at once, even in the middle of a build or a flash.

Requires: pyserial (pip install pyserial) - only for real boards, not QEMU.
Run from the repository root directory (mqom-embedded/).
"""

import argparse
import contextlib
import glob
import io
import os
import re
import signal
import subprocess
import sys
import tempfile
import time

try:
    import serial
except ImportError:
    serial = None

# ── Global defaults ─────────────────────────────────────────────────────────

BAUD_RATE = 38400
DEFAULT_TIMEOUT_BOARD = 800   # seconds per firmware run on real hardware
# Per-category multiplier applied to the board timeout. Run time grows steeply
# with the security category (larger tau, larger N, bigger field), and the
# memopt profiles trade cycles for memory on top of that: a cat5 gf2-shorter
# memopt run does not fit in 800 s on a Cortex-M4, which is how cat3/cat5
# memopt runs came back as spurious timeouts. Note this only bounds a board
# that is talking but has not finished - a board that says nothing is caught
# far earlier by the resend-'g'/reflash path in capture_uart, so a generous
# value here costs nothing in hang detection.
_TIMEOUT_CAT_FACTOR = {"cat1": 1, "cat3": 3, "cat5": 6}

# Core clock in MHz for (CLOCK_BENCHMARK, CLOCK_FAST), from the per-board
# switch in embedded_CM4/src/hal/hal.c. CLOCK_BENCHMARK runs straight off the
# internal oscillator with zero flash wait states, so cycle counts measure the
# core alone - that is what the reference tables are built from. CLOCK_FAST
# engages the PLL and reintroduces wait states. qemu_mps2 has a single fixed
# frequency and ignores the clock mode entirely.
_CLOCK_MHZ = {
    "nucleol4r5zi":   (16, 120),
    "stm32discovery": (24, 168),
    "leia":           (21, 168),
    "qemu_mps2":      (25, 25),
}
DEFAULT_TIMEOUT_QEMU  = 90    # seconds per QEMU run (no PoW-grinding wall-clock
                               # accuracy under emulation, but runs are fast)

QEMU_BOARDS = {"qemu_mps2"}
BOARD_CHOICES = ["nucleol4r5zi", "stm32discovery", "qemu_mps2", "leia"]
DEFAULT_KAT_COUNT = 2   # --kat with no --kat-count override

# Lines that mean "the firmware is done running, stop waiting for more output":
# the normal completion sentinel, or platform.c's panic() (printed then an
# infinite `while(1){}` - e.g. an embedded KAT test failure) which otherwise
# would silently burn the full timeout for a run that already failed.
_TERMINAL_MARKERS = ("END SERIAL COMM", "Panic!")


# ── Build / flash / run helpers ─────────────────────────────────────────────

# Set by the SIGINT handler installed in main(). A Ctrl+C in the terminal is
# delivered to the whole foreground process group, so it also kills the make or
# qemu we are waiting on; that subprocess then exits non-zero and our own code
# turns it into a RuntimeError *before* Python gets to raise KeyboardInterrupt.
# The per-run handlers below would swallow that RuntimeError as "this variant
# failed, skip it" and the campaign would keep going. They consult this flag to
# tell the two cases apart.
_INTERRUPTED = False


# A first Ctrl+C asks for a dump of the results so far; a second one within this
# many seconds means "really stop". Reusing SIGINT rather than a hotkey is what
# makes this work at all: it is delivered whatever the terminal mode is, whether
# stdout is redirected, and without competing with child processes for stdin.
_DOUBLE_SIGINT_WINDOW = 1.5
_LAST_SIGINT = 0.0
# Set by main() once results/runs exist. Called straight from the SIGINT
# handler rather than polled from the run loop: a Ctrl+C typed during a build
# would otherwise print nothing for a minute or more, which just looks broken.
# Python runs signal handlers between bytecodes, so this is ordinary code.
_DUMP_HOOK = None


def _note_interrupt(signum, frame):
    global _INTERRUPTED, _LAST_SIGINT
    now = time.monotonic()
    if (now - _LAST_SIGINT) <= _DOUBLE_SIGINT_WINDOW:
        _INTERRUPTED = True
        raise KeyboardInterrupt
    _LAST_SIGINT = now
    if _DUMP_HOOK is not None:
        _DUMP_HOOK()


def run_make(board, variant, options, extra_cflags="", firmware_cflags="",
             harness_flag="", make_vars=""):
    extra = f' EXTRA_CFLAGS="{extra_cflags}"' if extra_cflags else ""
    # Defines read by embedded_CM4's own sources (EMBEDDED_CLOCK_FAST, in
    # src/main.c) need their own variable: the Makefile's EXTRA_CFLAGS is aimed
    # at the mqom3_ref build and the "firmware" recipe does not forward it to
    # the firmware's make, so a define placed there would silently do nothing.
    fw = f' FIRMWARE_EXTRA_CFLAGS="{firmware_cflags}"' if firmware_cflags else ""
    # The harness flag picks which embedded_CM4/mqom3_embedded_tests*.c is
    # linked in, hence which operations get timed at all.
    hf = f' {harness_flag}' if harness_flag else ''
    # Variables read by THIS Makefile rather than by the mqom3_ref sub-make -
    # GEN_STATIC_STACK_ANALYSIS is one: it gates MCU_CFLAGS, so putting it in
    # MQOM3_OPTIONS (which only prefixes the sub-make) would do nothing at all.
    mv = f' {make_vars}' if make_vars else ''
    cmd = (f'make clean && BOARD={board} MQOM3_VARIANT={variant} '
           f'MQOM3_OPTIONS="{options}"{extra}{fw}{hf}{mv} make firmware')
    short = options[:80] + ("..." if len(options) > 80 else "")
    print(f"  [build] BOARD={board} MQOM3_VARIANT={variant} MQOM3_OPTIONS=\"{short}\"")
    # stdin=DEVNULL: a child inheriting the terminal could block on a read.
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, start_new_session=True)
    if r.returncode != 0:
        print(r.stderr[-3000:], file=sys.stderr)
        raise RuntimeError("Compilation failed - see output above.")
    print("  [build] OK")


def run_flash(board):
    cmd = f"BOARD={board} make flash"
    print(f"  [flash] BOARD={board}")
    # stdin=DEVNULL: a child inheriting the terminal could block on a read.
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, start_new_session=True)
    if r.returncode != 0:
        print(r.stderr[-3000:], file=sys.stderr)
        raise RuntimeError("Flash failed - see output above.")
    print("  [flash] OK")


_QEMU_POLL_INTERVAL = 0.2


def run_qemu(board, timeout):
    """Run the already-built firmware under QEMU and return the captured serial
    text. The firmware never exits on its own - it either prints 'END SERIAL
    COMM' or panics ('Panic!', e.g. an embedded KAT test failure) and then
    spins in `while(1){}` either way - so we can't just block on 'make qemu':
    its recipe wraps QEMU in `timeout -s KILL $(QEMU_TIMEOUT)`, which always
    blocks for the *full* timeout even though the actual output shows up
    within a couple seconds. Instead, mirror capture_uart's early-exit read
    loop: launch QEMU ourselves, poll its UART log file for either terminal
    marker (_TERMINAL_MARKERS), and kill QEMU the moment one appears rather
    than waiting it out.

    The exact QEMU binary/machine args are board-specific and live only in
    embedded_CM4/Makefile (QEMU_BIN/QEMU_MACHINE per BOARD); rather than
    duplicating that mapping here, ask `make -n qemu` for the resolved command
    line (main.elf is already built at this point, so the dry run just prints
    the recipe) and strip its `timeout -s KILL N` prefix - we do our own
    timeout/kill instead."""
    fd, log_path = tempfile.mkstemp(prefix="qemu_uart_", suffix=".log")
    os.close(fd)
    os.unlink(log_path)

    dry = subprocess.run(
        f"cd embedded_CM4 && make -n BOARD={board} QEMU_LOG={log_path} "
        f"QEMU_TIMEOUT={timeout} qemu",
        shell=True, capture_output=True, text=True, timeout=30)
    joined = re.sub(r"\\\n\s*", " ", dry.stdout)
    qemu_line = next((l for l in joined.splitlines() if "qemu-system" in l), None)
    if qemu_line is None:
        print(dry.stdout, file=sys.stderr)
        print(dry.stderr, file=sys.stderr)
        raise RuntimeError(f"BOARD={board} has no QEMU emulation support "
                            f"(no qemu-system invocation in 'make -n qemu').")
    qemu_cmd = re.sub(r"^timeout\s+-s\s+KILL\s+\d+\s+", "", qemu_line.strip())

    print(f"  [qemu]  BOARD={board}  timeout={timeout}s")
    # proc starts started_new_session (its own process group), so a Ctrl+C at
    # the terminal - which only signals *our* foreground process group - will
    # NOT reach it: it would otherwise leak as an orphaned qemu-system-arm
    # process. proc is spawned inside the try (not before it) and initialized
    # to None beforehand, so the finally below can safely clean it up however
    # far execution got - including a KeyboardInterrupt arriving right on the
    # Popen() call itself.
    proc = None
    text = ""
    try:
        proc = subprocess.Popen(qemu_cmd, shell=True, cwd="embedded_CM4",
                                 stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if os.path.exists(log_path):
                with open(log_path, "r", errors="replace") as f:
                    text = f.read()
                if any(m in text for m in _TERMINAL_MARKERS):
                    break
            time.sleep(_QEMU_POLL_INTERVAL)
        else:
            print(text[-3000:], file=sys.stderr)
            markers = " / ".join(f"'{m}'" for m in _TERMINAL_MARKERS)
            raise TimeoutError(
                f"QEMU run did not complete within {timeout}s (saw neither {markers}).")
    finally:
        if proc is not None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        try:
            os.unlink(log_path)
        except OSError:
            pass

    print(f"  [qemu]  done - {len(text.splitlines())} lines captured")
    return text


# ── UART capture (real boards only) ─────────────────────────────────────────

_G_RETRY_INTERVAL = 2.0
_REFLASH_AFTER_RETRIES = 5
_SPIN_CHARS = "|/-\\"


def _spin_write(frame, msg):
    sys.stdout.write(f"\033[2K\r  {_SPIN_CHARS[frame % 4]} {msg}")
    sys.stdout.flush()


def _spin_clear(msg):
    sys.stdout.write(f"\033[2K\r  {msg}\n")
    sys.stdout.flush()


def capture_uart(ser, timeout, reflash_fn=None, verbose=False):
    """Send 'g' to start the firmware, collect lines until END SERIAL COMM.
    Mirrors reproduce_table.py's capture_uart (same board/firmware protocol)."""
    print(f"  [uart]  port={ser.port}  baud={BAUD_RATE}  timeout={timeout}s")
    lines = []
    last_g = time.time()
    got_output = False
    silent_retries = 0
    spin_frame = 0

    ser.reset_input_buffer()
    ser.write(b"g")

    deadline = time.time() + timeout
    while time.time() < deadline:
        raw = ser.readline()

        if not raw:
            if not verbose:
                _spin_write(spin_frame, "Capturing serial...")
                spin_frame += 1
            if time.time() - last_g > _G_RETRY_INTERVAL:
                if not got_output:
                    silent_retries += 1
                    if verbose:
                        print(f"  [uart]  no output yet, resending 'g'... (#{silent_retries})")
                    if reflash_fn and silent_retries % _REFLASH_AFTER_RETRIES == 0:
                        if not verbose:
                            _spin_clear(f"[uart]  silent after {silent_retries} retries - reflashing...")
                        else:
                            print(f"  [uart]  board silent after {silent_retries} retries - reflashing...")
                        reflash_fn()
                        ser.reset_input_buffer()
                        spin_frame = 0
                ser.write(b"g")
                last_g = time.time()
            continue

        got_output = True
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")

        if "Waiting for the user to press on 'g'" in line:
            ser.write(b"g")
            last_g = time.time()
            continue

        lines.append(line)
        if verbose:
            print(f"    > {line}")
        else:
            _spin_write(spin_frame, f"Capturing serial... ({len(lines)} lines)")
            spin_frame += 1

        if any(m in line for m in _TERMINAL_MARKERS):
            break
    else:
        if not verbose:
            _spin_clear("[uart]  TIMEOUT")
        markers = " / ".join(f"'{m}'" for m in _TERMINAL_MARKERS)
        raise TimeoutError(
            f"Timed out after {timeout}s (saw neither {markers}).\n"
            "Check that the board is powered, the port is correct, and the\n"
            "firmware was flashed successfully.")

    if not verbose:
        _spin_clear(f"[uart]  done - {len(lines)} lines captured")
    return "\n".join(lines)


# ── Parser ───────────────────────────────────────────────────────────────────
# Same log format on QEMU and real boards (the firmware doesn't know the
# difference), so a single parser covers both.

def _int(text, pattern):
    m = re.search(pattern, text)
    return int(m.group(1)) if m else None


def parse_kat(text):
    """Embedded KAT self-test (KAT_ref_tests/KAT_tests.c against the NIST KAT
    vectors), only present when the firmware was built with -DEMBEDDED_KAT_TESTS
    (see run_make's extra_cflags). On failure the firmware panics *before*
    reaching keygen/sign/verify (see mqom3_embedded_tests.c), so kat_requested/
    kat_ok must be checked independently of the rest of parse_mqom's fields
    being present - "N/A" there does not by itself mean the KAT check failed,
    only that nothing else ran after it."""
    requested = _int(text, r"===== Embedded KAT tests for \S+ \((\d+) tests\)")
    passed    = _int(text, r"\[\+\] OK: all tests passed \.\.\. \((\d+)\) for \S+")
    fail_at   = _int(text, r"\[-\] Error: test (\d+) / \d+ for \S+ failed")
    return dict(
        kat_requested = requested,
        kat_ok        = None if requested is None else (passed is not None),
        kat_fail_at   = fail_at,
    )


def parse_mqom(text):
    """Standard MQOM3 embedded test: keygen / sign (PoW-adjusted) / verify."""
    d = dict(
        keygen_cycles = _int(text, r"crypto_sign_keypair OK! Took (\d+) cycles"),
        keygen_mem    = _int(text, r"=> crypto_sign_keypair total mem usage: (\d+)"),
        sign_cycles   = _int(text, r"=> crypto_sign PoW adjusted cycles = (-?\d+)"),
        sign_mem      = _int(text, r"=> crypto_sign total mem usage: (\d+)"),
        verify_cycles = _int(text, r"crypto_sign_open OK! Took (\d+) cycles"),
        verify_mem    = _int(text, r"=> crypto_sign_open total mem usage: (\d+)"),
        # presign harness (PRESIGN_TEST=1)
        prepare_cycles  = _int(text, r"crypto_sign_prepare OK! Took (\d+) cycles"),
        prepare_mem     = _int(text, r"=> crypto_sign_prepare total mem usage: (\d+)"),
        finalize_cycles = _int(text, r"crypto_sign_finalize OK! Took (\d+) cycles"),
        finalize_mem    = _int(text, r"=> crypto_sign_finalize total mem usage: (\d+)"),
        # streamed verification harness (VERIFY_STREAM_TEST=1)
        sv_init_cycles   = _int(text, r"StreamedVerify_Init OK! Took (\d+) cycles"),
        sv_init_mem      = _int(text, r"=> StreamedVerify_Init total mem usage: (\d+)"),
        sv_hdr_cycles    = _int(text, r"StreamedVerify_Update header/prefix OK! Took (\d+) cycles"),
        sv_hdr_mem       = _int(text, r"=> StreamedVerify_Update header/prefix total mem usage: (\d+)"),
        sv_chunk_cycles  = _int(text, r"StreamedVerify_Update exec chunk OK! Took (\d+) cycles"),
        sv_chunk_mem     = _int(text, r"=> StreamedVerify_Update exec chunk total mem usage: (\d+)"),
        sv_final_cycles  = _int(text, r"StreamedVerify_Finalize OK! Took (\d+) cycles"),
        sv_final_mem     = _int(text, r"=> StreamedVerify_Finalize total mem usage: (\d+)"),
        sig_size      = _int(text, r"Signature size \(MAX\): (\d+) B"),
        correctness_ok  = _int(text, r"Correctness: (\d+)/\d+"),
        correctness_tot = _int(text, r"Correctness: \d+/(\d+)"),
        grind_mean_cycles   = _int(text, r"\[\+\] Grinding stats \(N=\d+\): mean=(-?\d+) cycles"),
        grind_stddev_cycles = _int(text, r"\[\+\] Grinding stats \(N=\d+\).*stddev=(-?\d+) cycles"),
    )
    d.update(parse_kat(text))
    # Empty unless the run was built with BENCHMARK=1 (see --sign-breakdown).
    d["sign_breakdown"] = parse_sign_breakdown(text)
    return d


# ---- Static stack usage by post (-fstack-usage) -----------------------------

# GCC drops one <object>.su next to every object it compiles, holding one line
# per function: "file:line:col:name\tframe_bytes\tqualifier". The build is
# in-tree, so a .su sits next to its source and the path alone tells us which
# module a frame belongs to - which is exactly the "post" breakdown we want.
#
# Deliberate limitation, stated here so nobody reads the table as a peak: these
# frames are NOT all live at once, so the posts must not be summed. What the
# table answers is "which module dominates, and by how much" - enough to size
# BLC_OT_BATCH_SIZE and PIOP_NB_PARALLEL_REPETITIONS_*, which is the point. The
# firmware's own painted "total mem usage" stays the ground truth for the peak,
# and is printed alongside for scale.
_MQOM3_SRC = os.path.join("project_mqom", "mqom3_ref")

_STACK_POSTS = (
    ("PIOP",      ("/piop/", "/fields_bitsliced/")),
    ("BLC",       ("/blc/",)),
    ("GGM tree",  ("/ggm_tree/",)),
    ("XOF/SHA3",  ("/sha3/", "/xof.")),
    ("PRG/AES",   ("/rijndael/", "/prg.", "/seed_expand.")),
    ("Fields",    ("/fields",)),
    ("Top level", ("/sign", "/verify", "/keygen", "/expand_mq", "/crypto_sign")),
)

# Frames worth naming explicitly whatever their rank: these are the ones whose
# size is driven by the batch parameters, i.e. the ones being tuned.
_STACK_WATCH = (
    "Sign_memopt", "Verify_memopt",
    "ComputePAlpha_partial_memopt", "RecomputePAlpha_partial_memopt",
    "OT_BLC_Commit_memopt_partial", "OT_BLC_Eval_memopt_partial",
    "CT_BLC_Commit_memopt_partial", "CT_BLC_Eval_memopt_partial",
)

_SU_LINE = re.compile(r"^(?P<loc>[^\t]+):(?P<name>[^:\t]+)\t(?P<size>\d+)\t(?P<qual>\S+)")


def purge_stack_usage(root=None):
    """Remove .su and .cgraph dumps, before a build and again once collected.

    Before: `make clean` does not know about them, and a leftover from the
    previous profile would be silently attributed to this one. After: they are
    scratch output of the analysis, bulky (~800 kB of .cgraph per profile) and
    of no use once parsed."""
    for dirpath, _dirs, files in os.walk(root or _MQOM3_SRC):
        for f in files:
            if f.endswith(".su") or f.endswith(".cgraph"):
                try:
                    os.remove(os.path.join(dirpath, f))
                except OSError:
                    pass


_FIRMWARE_ELF = os.path.join("embedded_CM4", "main.elf")

# GCC's -fdump-ipa-cgraph writes, per function, a header line "<sym>/<id> (" and
# a "Calls: <sym>/<id> ..." line. Same parsing as cgraph_to_edges.py, inlined so
# this tool stays self-contained.
_CG_HEADER = re.compile(r"^\s*([^\s(]+)/\d+\s*\(")
_CG_CALLS = re.compile(r"^\s*(?:;;\s*)?Calls:\s*(.*)$")


def _cg_symbol(sym):
    """"Foo/5" or "Foo(...)" -> "Foo"."""
    sym = sym.strip()
    if "/" in sym:
        sym = sym.split("/", 1)[0]
    if "(" in sym:
        sym = sym.split("(", 1)[0]
    return sym.strip()


def _parse_cgraph(path):
    edges, caller = [], None
    with open(path, encoding="utf-8", errors="ignore") as f:
        for raw in f:
            line = raw.rstrip("\n")
            m = _CG_HEADER.match(line)
            if m:
                caller = _cg_symbol(m.group(1)) or None
                continue
            if caller is None:
                continue
            m = _CG_CALLS.match(line)
            if m:
                for tok in m.group(1).split():
                    callee = _cg_symbol(tok)
                    if callee:
                        edges.append((caller, callee))
    return edges


def _parse_su(path):
    """GCC -fstack-usage: "file.c:line:col:Func\t<bytes>\t<qualifier>"."""
    out = []
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            parts = line.strip().split()
            if len(parts) < 2:
                continue
            try:
                out.append((parts[0], int(parts[1])))
            except ValueError:
                continue
    return out


def _cumulative_stack(local, graph):
    """{func: worst-case bytes down its call tree}, {func: the path realizing it}.

    Same walk as analyze_stack_usage.py: depth-first, keeping the child that
    maximizes local + child_cumulative. A cycle stops the descent at its own
    frame, so recursion is UNDER-estimated - flagged rather than silently
    wrong. Indirect calls are absent from the cgraph and are therefore invisible
    here too: this is the standard limitation of the method, not a bug in it."""
    cum, paths, visiting, cyclic = {}, {}, set(), set()

    def dfs(fn):
        if fn in cum:
            return cum[fn], paths[fn]
        if fn in visiting:
            cyclic.add(fn)
            cum[fn], paths[fn] = local.get(fn, 0), [fn]
            return cum[fn], paths[fn]
        visiting.add(fn)
        base = local.get(fn, 0)
        best, best_path = base, [fn]
        for callee in graph.get(fn, []):
            ct, cp = dfs(callee)
            if base + ct > best:
                best, best_path = base + ct, [fn] + cp
        visiting.discard(fn)
        cum[fn], paths[fn] = best, best_path
        return best, best_path

    old = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old, 20000))
    try:
        for fn in list(local):
            dfs(fn)
    finally:
        sys.setrecursionlimit(old)
    return cum, paths, cyclic


def linked_symbols(elf=None):
    """Function symbols surviving in the linked firmware, or None if unavailable.

    The firmware is built with -ffunction-sections and linked with
    --gc-sections (embedded_CM4/Makefile), so anything unreachable from the
    entry point is dropped from the image. Intersecting the .su frames with
    this set removes code that is compiled but cannot run in this profile - not
    a detail: on a memopt build (PIOP_BITSLICE=0) the bitsliced PIOP frames are
    the two largest in the whole tree, and they topped the table while being
    unreachable. A 7448-byte frame in a run whose measured peak is 6400 is the
    tell.

    This is a REACHABILITY filter; the call graph above is what turns it into a
    per-path answer."""
    elf = elf or _FIRMWARE_ELF
    if not os.path.exists(elf):
        return None
    for nm in ("arm-none-eabi-nm", "nm"):
        try:
            r = subprocess.run([nm, "--defined-only", elf], capture_output=True,
                               text=True, stdin=subprocess.DEVNULL)
        except (OSError, ValueError):
            continue
        if r.returncode != 0 or not r.stdout:
            continue
        syms = set()
        for line in r.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[1] in ("T", "t", "W", "w"):
                syms.add(parts[2])
                syms.add(parts[2].split(".")[0])
        if syms:
            return syms
    return None


def _post_of(rel):
    if not rel:
        return "?"      # no .su entry: inlined or header-defined, 0 local frame
    return next((p for p, pats in _STACK_POSTS if any(pat in rel for pat in pats)),
                "Other")


def collect_stack_usage(root=None, elf=None):
    """Cumulative stack per post, from .su frames plus the -fdump-ipa-cgraph
    call graph. Both come from GEN_STATIC_STACK_ANALYSIS=1.

    Returns a dict with: per-root worst-case chains broken down by post (the
    figure that answers "what does BLC cost me in this operation"), the deepest
    subtree per post, and the bookkeeping needed to caveat both."""
    root = root or _MQOM3_SRC
    local, where, dropped = {}, {}, 0
    linked = linked_symbols(elf)
    edges = []
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            path = os.path.join(dirpath, f)
            if f.endswith(".cgraph"):
                edges += _parse_cgraph(path)
            elif f.endswith(".su"):
                rel = "/" + os.path.relpath(path, root)
                for full, size in _parse_su(path):
                    name = full.split(":")[-1]
                    base = name.split(".")[0]
                    if (linked is not None) and (name not in linked) and (base not in linked):
                        dropped += 1
                        continue
                    if size > local.get(base, -1):
                        where[base] = rel
                    local[base] = max(local.get(base, 0), size)
    if not local:
        return None
    graph = {}
    for caller, callee in edges:
        if callee not in graph.setdefault(caller, []):
            graph[caller].append(callee)
    cum, paths, cyclic = _cumulative_stack(local, graph)

    # Per root: the worst-case chain, split by post.
    roots = {}
    for r in ("crypto_sign", "crypto_sign_open", "crypto_sign_keypair"):
        if r not in cum:
            continue
        by_post = {}
        for fn in paths[r]:
            by_post.setdefault(_post_of(where.get(fn, "")), 0)
            by_post[_post_of(where.get(fn, ""))] += local.get(fn, 0)
        # Headroom: at each fork ON the worst chain, how much deeper the
        # chosen branch is than the best alternative. That gap is what you can
        # shave off the winning subtree before the other one starts setting the
        # peak - i.e. how much a knob aimed at the winner can actually buy.
        branches = []
        path = paths[r]
        for i, fn in enumerate(path[:-1]):
            chosen = path[i + 1]
            chosen_path = set(paths.get(chosen, ()))
            alts = []
            for c in graph.get(fn, []):
                if c == chosen or cum.get(c, 0) <= 0:
                    continue
                # Not a real alternative if it sits on the chosen branch (or
                # vice versa): a wrapper and its callee both appear as children
                # here, and reporting them as competing branches with 0 B of
                # headroom is pure noise.
                if (c in chosen_path) or (chosen in paths.get(c, ())):
                    continue
                alts.append((cum.get(c, 0), c))
            if not alts:
                continue
            best_alt = max(alts)
            # Only forks that decide a meaningful share of the peak are worth
            # reporting: a 56-byte tie deep in the PRG says nothing about where
            # the memory goes.
            if cum.get(chosen, 0) < 0.1 * cum[r]:
                continue
            branches.append({
                "at": fn,
                "chosen": (cum.get(chosen, 0), chosen, _post_of(where.get(chosen, ""))),
                "alt": (best_alt[0], best_alt[1], _post_of(where.get(best_alt[1], ""))),
                "headroom": cum.get(chosen, 0) - best_alt[0],
            })
        roots[r] = {"total": cum[r], "by_post": by_post, "path": paths[r],
                    "branches": branches}

    # Per post: the deepest subtree rooted anywhere inside it.
    deepest = {}
    for fn, rel in where.items():
        post = _post_of(rel)
        if cum.get(fn, 0) > deepest.get(post, (0, None))[0]:
            deepest[post] = (cum[fn], fn)

    return {"roots": roots, "deepest": deepest, "cum": cum, "local": local,
            "where": where, "dropped": (dropped if linked is not None else None),
            "cyclic": sorted(cyclic), "no_edges": not edges}


# ---- Detailed sign breakdown (BENCHMARK=1) ---------------------------------

# Under -DBENCHMARK the firmware prints, after the headline figures:
#     ===== DETAILED BENCHMARK =====
#      - Signing
#        - BLC.Commit: 12.34 ms (1234567.00 cycles)
#        - [BLC.Commit] Expand Trees: 5.67 ms (567890.00 cycles)
#     ...
#      - Others
# A "[Parent] Child" label is a sub-post of "Parent"; anything else is top level.
# Only the Signing section is parsed: upstream carries no probe at all on the
# verification path (benchmark.h says so in as many words), so there is nothing
# to decompose there - which is why --sign-breakdown is named for signing only.
_BENCH_HDR  = "===== DETAILED BENCHMARK ====="
_BENCH_LINE = re.compile(
    r"^\s*-\s+(?:\[(?P<parent>[^\]]+)\]\s+)?(?P<label>[^:]+):"
    r"\s+(?P<ms>[-\d.]+)\s+ms(?:\s+\((?P<cycles>[-\d.]+)\s+cycles\))?\s*$")


def parse_sign_breakdown(text):
    """[(parent_or_None, label, ms, cycles_or_None)] in firmware print order.

    Anchored on the " - Signing" section line, NOT on the
    "===== DETAILED BENCHMARK =====" banner above it: that banner is printed as
    part of a "\r\n...\r\n" string and was observed missing from an otherwise
    complete capture (both QEMU and UART), while every timer line came through.
    Keying the whole parse on a line that can vanish would silently report "no
    breakdown" on a run that has one - which is exactly what happened. The
    section line and the timer format are the stable part, so anchor there.

    Empty list when the run was not built with BENCHMARK=1 - callers treat that
    as "no breakdown available" rather than as an error, so a mixed campaign
    (some profiles instrumented, some not) degrades gracefully."""
    rows, section = [], None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("- Signing"):
            section = "signing"
            continue
        if stripped.startswith("- Others"):
            section = None      # wildcard pins, no fixed semantics: skipped
            continue
        if section is None:
            continue
        if stripped.startswith("=====") or stripped.startswith("END SERIAL"):
            break
        m = _BENCH_LINE.match(line)
        if m:
            rows.append((m.group("parent"), m.group("label").strip(),
                         float(m.group("ms")),
                         float(m.group("cycles")) if m.group("cycles") else None))
        elif stripped and not stripped.startswith("-"):
            break               # left the block
    return rows


PARSERS = {"mqom": parse_mqom}


# ── Variant registry ─────────────────────────────────────────────────────────

_CT_FAST_LUT = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 USE_GF256_TABLE_LOG_EXP=1 "
    "RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=1 NON_CONSTANT_TIME_LUT=1 RIJNDAEL_EXTERNAL=0 "
    "USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 "
    "SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=5 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 "
    "BLC_SEEDCOMMIT_CACHE=1 BLC_SEEDEXPAND_CACHE=1 RIJNDAEL_OPT_ARMV7M=1")

_CT_FAST_BAL = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 "
    "RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 "
    "USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 GGMTREE_NB_ENC_CTX_IN_MEMORY=0 "
    "SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=5 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 "
    "BLC_SEEDCOMMIT_CACHE=1 BLC_SEEDEXPAND_CACHE=1 RIJNDAEL_OPT_ARMV7M=1")

_CT_FAST_MEM = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 PIOP_BITSLICE=0 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 "
    "RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 "
    "USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 GGMTREE_NB_ENC_CTX_IN_MEMORY=0 "
    "SIGN_MEMOPT=1 VERIFY_MEMOPT=1 PRG_ONE_RIJNDAEL_CTX=1 SEED_COMMIT_MEMOPT=1 "
    "PIOP_NB_PARALLEL_REPETITIONS_SIGN=6 PIOP_NB_PARALLEL_REPETITIONS_VERIFY=4 "
    "RIJNDAEL_TABLE_FORCE_IN_FLASH=1 SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=4 "
    "BLC_NB_LEAF_SEEDS_IN_PARALLEL=8 RIJNDAEL_OPT_ARMV7M=1")

_CT_SHORT_LUT = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 USE_GF256_TABLE_LOG_EXP=1 "
    "RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=1 NON_CONSTANT_TIME_LUT=1 RIJNDAEL_EXTERNAL=0 "
    "USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 "
    "SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=7 BLC_NB_LEAF_SEEDS_IN_PARALLEL=64 "
    "BLC_SEEDCOMMIT_CACHE=1 BLC_SEEDEXPAND_CACHE=1 RIJNDAEL_OPT_ARMV7M=1")

_CT_SHORT_BAL = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 "
    "RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 "
    "USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 "
    "SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=7 BLC_NB_LEAF_SEEDS_IN_PARALLEL=64 "
    "BLC_SEEDCOMMIT_CACHE=1 BLC_SEEDEXPAND_CACHE=1 RIJNDAEL_OPT_ARMV7M=1")

_CT_SHORT_MEM = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 PIOP_BITSLICE=0 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 "
    "RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 "
    "USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 GGMTREE_NB_ENC_CTX_IN_MEMORY=0 "
    "SIGN_MEMOPT=1 VERIFY_MEMOPT=1 PRG_ONE_RIJNDAEL_CTX=1 SEED_COMMIT_MEMOPT=1 "
    "PIOP_NB_PARALLEL_REPETITIONS_SIGN=6 PIOP_NB_PARALLEL_REPETITIONS_VERIFY=4 "
    "RIJNDAEL_TABLE_FORCE_IN_FLASH=1 SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=4 "
    "BLC_NB_LEAF_SEEDS_IN_PARALLEL=8 RIJNDAEL_OPT_ARMV7M=1")

_OT_FAST_LUT = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 USE_GF256_TABLE_LOG_EXP=1 "
    "RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=1 NON_CONSTANT_TIME_LUT=1 RIJNDAEL_EXTERNAL=0 "
    "USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 "
    "BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 RIJNDAEL_OPT_ARMV7M=1")

_OT_FAST_BAL = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 "
    "RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 "
    "USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 "
    "BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 RIJNDAEL_OPT_ARMV7M=1 "
    "LARGE_GGM_TREE_INCR_BATCH=1")

_OT_FAST_MEM = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 PIOP_BITSLICE=0 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 "
    "RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 "
    "USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 "
    "SIGN_MEMOPT=1 VERIFY_MEMOPT=1 PRG_ONE_RIJNDAEL_CTX=1 SEED_COMMIT_MEMOPT=1 "
    "RIJNDAEL_TABLE_FORCE_IN_FLASH=1 RIJNDAEL_OPT_ARMV7M=1 "
    "BLC_NO_FAST_FOLDING=1 BLC_NB_LEAF_SEEDS_IN_PARALLEL=2 GGMTREE_NB_ENC_CTX_IN_MEMORY=0")

_OT_SHORT_LUT = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 USE_GF256_TABLE_LOG_EXP=1 "
    "RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=1 NON_CONSTANT_TIME_LUT=1 RIJNDAEL_EXTERNAL=0 "
    "USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 "
    "BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 RIJNDAEL_OPT_ARMV7M=1")

_OT_SHORT_BAL = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 "
    "RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 "
    "USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 "
    "BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 RIJNDAEL_OPT_ARMV7M=1 "
    "LARGE_GGM_TREE_INCR_BATCH=1")

_OT_SHORT_MEM = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=1 PIOP_BITSLICE=0 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 "
    "RIJNDAEL_BITSLICE=1 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=0 "
    "USE_ENC_CTX_CLEANSING=0 USE_ENC_X8=0 USE_XOF_X4=0 "
    "SIGN_MEMOPT=1 VERIFY_MEMOPT=1 PRG_ONE_RIJNDAEL_CTX=1 SEED_COMMIT_MEMOPT=1 "
    "RIJNDAEL_TABLE_FORCE_IN_FLASH=1 RIJNDAEL_OPT_ARMV7M=1 "
    "BLC_NO_FAST_FOLDING=1 BLC_NB_LEAF_SEEDS_IN_PARALLEL=2 GGMTREE_NB_ENC_CTX_IN_MEMORY=0")

# Hardware profile (leia board, STM32F437 AES-128 CRYP hardware accelerator).
# Derived by applying the exact same Balanced->Hardware diff embedded-
# experiments' MQOM2 script applies (RIJNDAEL_BITSLICE/TABLE -> 0, RIJNDAEL_
# EXTERNAL -> 1, USE_ENC_CTX_CLEANSING -> 1, GGMTREE_NB_ENC_CTX_IN_MEMORY
# raised to 3, memopt-style knobs explicitly kept off) - reuses Balanced's
# leaf-parallelism values (Hardware favors speed like LUT/Balanced, not
# memory-minimalism like memopt), not EXTRA_CFLAGS="-DEXTERNAL_COMMON_
# OVERRIDE ..." (MQOM2-only mechanism): mqom-embedded's own
# mqom3_embedded_aes_hw_override.c self-activates from BOARD_HAS_HW_AES
# (auto-set by BOARD=leia) + RIJNDAEL_EXTERNAL=1, no extra include path
# needed. Compile-verified (BOARD=leia, all 6 profiles link cleanly) in the
# round-3 session; cat1-only (see _HARDWARE_VARIANTS below for why).
_CT_FAST_HW = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 "
    "RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=1 "
    "USE_ENC_CTX_CLEANSING=1 USE_ENC_X8=0 USE_XOF_X4=0 GGMTREE_NB_ENC_CTX_IN_MEMORY=3 "
    "SIGN_MEMOPT=0 VERIFY_MEMOPT=0 PRG_ONE_RIJNDAEL_CTX=0 SEED_COMMIT_MEMOPT=0 "
    "RIJNDAEL_TABLE_FORCE_IN_FLASH=1 "
    "SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=5 BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 "
    "RIJNDAEL_OPT_ARMV7M=1")

_CT_SHORT_HW = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 "
    "RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=1 "
    "USE_ENC_CTX_CLEANSING=1 USE_ENC_X8=0 USE_XOF_X4=0 GGMTREE_NB_ENC_CTX_IN_MEMORY=3 "
    "SIGN_MEMOPT=0 VERIFY_MEMOPT=0 PRG_ONE_RIJNDAEL_CTX=0 SEED_COMMIT_MEMOPT=0 "
    "RIJNDAEL_TABLE_FORCE_IN_FLASH=1 "
    "SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=7 BLC_NB_LEAF_SEEDS_IN_PARALLEL=64 "
    "RIJNDAEL_OPT_ARMV7M=1")

_OT_FAST_HW = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 "
    "RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=1 "
    "USE_ENC_CTX_CLEANSING=1 USE_ENC_X8=0 USE_XOF_X4=0 "
    "SIGN_MEMOPT=0 VERIFY_MEMOPT=0 PRG_ONE_RIJNDAEL_CTX=0 SEED_COMMIT_MEMOPT=0 "
    "RIJNDAEL_TABLE_FORCE_IN_FLASH=1 "
    "BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 RIJNDAEL_OPT_ARMV7M=1")

_OT_SHORT_HW = ("USE_PIOP_CACHE=0 MEMORY_EFFICIENT_PIOP=0 PIOP_BITSLICE=1 "
    "FIELDS_BITSLICE_COMPOSITE=1 FIELDS_BITSLICE_PUBLIC_JUMP=1 "
    "MEMORY_EFFICIENT_BLC=1 MEMORY_EFFICIENT_KEYGEN=1 "
    "RIJNDAEL_BITSLICE=0 RIJNDAEL_TABLE=0 RIJNDAEL_EXTERNAL=1 "
    "USE_ENC_CTX_CLEANSING=1 USE_ENC_X8=0 USE_XOF_X4=0 "
    "SIGN_MEMOPT=0 VERIFY_MEMOPT=0 PRG_ONE_RIJNDAEL_CTX=0 SEED_COMMIT_MEMOPT=0 "
    "RIJNDAEL_TABLE_FORCE_IN_FLASH=1 "
    "BLC_NB_LEAF_SEEDS_IN_PARALLEL=32 RIJNDAEL_OPT_ARMV7M=1")

# MQOM2 reference figures from embedded-experiments' README.md - kept purely
# for comparison context (opt-in via --show-mqom2, see main()).
# Keyed by (category, scheme[+batch], tier, profile); cat3 has no upstream
# MQOM2 reference at all, cat5 only for CT (no OT/Hardware numbers
# documented) - both fall back to "N/A" via _MQOM2_REF.get().
# Values: (KeyGen_KB, Sign_KB, Verify_KB, KeyGen_Mc, Sign_Mc, Verify_Mc).
# LUT rows' KeyGen/Sign figures (both KB and Mc, not Verify) and every
# Hardware figure carry footnote markers in the source tables - see
# _mark_lut_hardware() / FOOTNOTE_* below, applied identically here.
_MQOM2_REF = {
    ("cat1", "ct",  "fast",  "lut"):      (3.52, 10.5, 11.8, 6.74, 52.8, 46.4),
    ("cat1", "ct",  "fast",  "balanced"): (2.50, 9.50, 10.7, 9.95, 73.2, 47.0),
    ("cat1", "ct",  "fast",  "memopt"):   (1.48, 5.76, 3.91, 9.93, 102,  70.9),
    ("cat1", "ct",  "short", "lut"):      (3.65, 14.2, 17.7, 5.99, 196,  194),
    ("cat1", "ct",  "short", "balanced"): (2.65, 13.5, 16.8, 9.23, 291,  194),
    ("cat1", "ct",  "short", "memopt"):   (1.62, 6.00, 4.24, 9.21, 366,  212),
    ("cat1", "ot1", "fast",  "lut"):      (3.52, 35.7, 36.0, 6.75, 62.7, 56.3),
    ("cat1", "ot1", "fast",  "balanced"): (2.50, 34.4, 35.0, 9.95, 88.4, 56.7),
    ("cat1", "ot1", "fast",  "memopt"):   (1.48, 11.7, 11.2, 9.93, 186,  109),
    ("cat1", "ot2", "fast",  "lut"):      (3.52, 22.4, 22.6, 6.74, 68.4, 63.0),
    ("cat1", "ot2", "fast",  "balanced"): (2.50, 21.5, 21.6, 9.95, 101,  63.1),
    ("cat1", "ot2", "fast",  "memopt"):   (1.48, 8.80, 8.30, 9.93, 203,  116),
    ("cat1", "ot1", "short", "lut"):      (3.65, 28.6, 29.2, 5.99, 246,  249),
    ("cat1", "ot1", "short", "balanced"): (2.64, 27.5, 28.2, 9.23, 381,  249),
    ("cat1", "ot1", "short", "memopt"):   (1.62, 10.1, 9.47, 9.20, 991,  591),
    ("cat1", "ot2", "short", "lut"):      (3.65, 17.9, 21.3, 5.99, 278,  288),
    ("cat1", "ot2", "short", "balanced"): (2.64, 17.0, 20.4, 9.23, 459,  457),
    ("cat1", "ot2", "short", "memopt"):   (1.62, 7.96, 7.24, 9.20, 1070, 636),
    # Hardware profile (cat1 only, leia board with AES-128 HW accel)
    ("cat1", "ct",  "fast",  "hardware"): (1.28, 8.58, 9.83, 8.96, 40.7, 32.2),
    ("cat1", "ct",  "short", "hardware"): (1.43, 12.2, 15.6, 7.94, 112,  108),
    ("cat1", "ot1", "fast",  "hardware"): (1.28, 18.2, 18.6, 8.96, 50.0, 43.6),
    ("cat1", "ot2", "fast",  "hardware"): (1.28, 11.7, 12.1, 8.96, 55.1, 49.7),
    ("cat1", "ot1", "short", "hardware"): (1.42, 14.6, 15.5, 7.93, 179,  177),
    ("cat1", "ot2", "short", "hardware"): (1.43, 12.8, 16.2, 7.93, 206,  210),
    # cat5 single-tree only (no OT/Hardware numbers documented upstream)
    ("cat5", "ct",  "fast",  "lut"):      (7.71, 31.5, 32.3, 95.8, 466,  454),
    ("cat5", "ct",  "fast",  "balanced"): (6.68, 30.4, 31.2, 124,  710,  459),
    ("cat5", "ct",  "fast",  "memopt"):   (2.33, 15.8, 7.75, 125,  1336, 1243),
    ("cat5", "ct",  "short", "lut"):      (7.96, 36.0, 41.3, 90.5, 1660, 1659),
    ("cat5", "ct",  "short", "balanced"): (6.95, 35.1, 40.7, 118,  2828, 1656),
    ("cat5", "ct",  "short", "memopt"):   (2.60, 16.4, 8.26, 118,  3806, 2419),
}


def _variant(label, scheme, batch, tier, profile, cat, mqom3_variant, options, board=None):
    key = (cat, f"{scheme}{batch}" if scheme == "ot" else scheme, tier, profile)
    return dict(
        label=label, scheme=scheme, batch=batch, tier=tier, profile=profile, cat=cat,
        mqom3_variant=mqom3_variant, options=options, board=board,
        tags=frozenset({scheme, tier, profile, cat} | ({f"batch{batch}"} if batch else set())),
        mqom2_ref=_MQOM2_REF.get(key),
        parser="mqom",
    )


_CATEGORIES = ("cat1", "cat3", "cat5")

# MQOM3_PARAM_TAU per OT variant, mirroring project_mqom/mqom3_ref/parameters/.
# _ot_batch() cross-checks these against the headers whenever the upstream tree
# is present, so a stale copy cannot silently mis-size a batch.
_TAU_OT = {
    "cat1_gf16_fast_ot": 17, "cat1_gf16_short_ot": 12, "cat1_gf2_shorter_ot": 10,
    "cat3_gf16_fast_ot": 26, "cat3_gf16_short_ot": 19, "cat3_gf2_shorter_ot": 17,
    "cat5_gf16_fast_ot": 36, "cat5_gf16_short_ot": 25, "cat5_gf2_shorter_ot": 22,
}


def _ot_batch(variant, passes):
    """BLC_OT_BATCH_SIZE giving exactly `passes` traversals of the shared OT tree.

    The OT tree is walked once per batch of executions (leaves outside the batch
    are derived and discarded, the leaf indexing being column-major), so the
    traversal count is ceil(tau / batch): asking for `passes` means a batch of
    ceil(tau / passes). BLC_OT_BATCH_SIZE defaults to tau upstream, i.e. a single
    pass, which is why the "-1" profiles set nothing at all.

    This has to be computed per variant rather than fixed per tier: tau grows
    with the security category, so one constant would mean a different number of
    passes at cat1, cat3 and cat5 - which is exactly what the previous fixed
    9/6/5 did (2 passes at cat1 only, up to 5 at cat5)."""
    tau = _TAU_OT[variant]
    hdr = os.path.join("project_mqom", "mqom3_ref", "parameters",
                       f"mqom3_parameters_{variant}.h")
    try:
        with open(hdr) as f:
            m = re.search(r"define\s+MQOM3_PARAM_TAU\s+(\d+)", f.read())
        if m and int(m.group(1)) != tau:
            raise SystemExit(f"_TAU_OT[{variant}] = {tau} but {hdr} says "
                             f"{m.group(1)}: update _TAU_OT.")
    except FileNotFoundError:
        pass  # upstream not fetched yet; the table above stands on its own
    return -(-tau // passes)  # ceil(tau / passes)


# PIOP_NB_PARALLEL_REPETITIONS_VERIFY is uniform across every memopt profile.
#
# Note that the _ot_piop_sign() argument below applies verbatim to the verify
# batch as well: OT sizes x_eval/u_eval/alpha1 by the BLC window too, so on OT-1
# this flag also shrinks nothing but RecomputePAlpha's own frame, itself far
# below the peak that OT_BLC_Eval_memopt_partial sets. Dropping it there is a
# one-line change (return "" for passes == 1 in _ot_piop_verify below), left
# undone on purpose: sign and verify are measured separately, and moving both at
# once would make the next campaign's delta unattributable.
_PIOP_VERIFY = 4

# ...whereas the *sign* batch is not uniform, and deliberately so.
_PIOP_SIGN = 6


def _ot_piop_sign(passes):
    """PIOP_NB_PARALLEL_REPETITIONS_SIGN for an OT memopt profile, or None to
    leave it unset (upstream then defaults it to tau: a single ComputePAlpha
    call per BLC window).

    Lowering this splits ComputePAlpha into ceil(tau / batch) calls, and under
    MEMORY_EFFICIENT_PIOP every call restreams the MQ matrices - so the cycle
    cost scales with the *number of calls*, not with tau. Worth paying only
    where it also lowers the peak stack, which is where CT and OT part ways:

    - CT: the PIOP batch sizes Sign_memopt's own x0/u0/u1/com1, which sit on the
      critical path, so 6 buys real memory (-768 B of Sign_memopt frame at
      cat5-gf16-fast going 9 -> 6, measured with -fstack-usage).
    - OT with one tree pass: it does not. Upstream sizes those same buffers by
      the BLC window (BLC_OT_BATCH_SIZE), not by the PIOP batch, so the only
      frame that shrinks is ComputePAlpha's - and that one sits far below the
      peak, which OT_BLC_Commit_memopt_partial sets. The board campaign measured
      9 -> 6 moving OT-1 sign memory by at most 0.01 kB while costing +5.8 %
      (cat1-fast) to +12.7 % (cat3-fast) cycles.

    So OT-1 sets nothing at all: if the flag cannot buy peak memory, the cheapest
    setting is the one with the fewest calls, i.e. the tau default. Going from 9
    to unset should drop ceil(tau/9) calls to 1 - 4 -> 1 at cat5-fast (tau=36),
    3 -> 1 at cat3-fast (tau=26) - at an unchanged peak. That is a prediction,
    not a measurement: it is what the next campaign is meant to confirm.

    OT-2 keeps 6 pending its own measurement - the BLC window halves there, so
    whether ComputePAlpha's frame becomes the peak is empirical, not deducible."""
    return None if passes == 1 else _PIOP_SIGN


def _ot_piop_verify(passes):
    """PIOP_NB_PARALLEL_REPETITIONS_VERIFY for an OT memopt profile. Uniform for
    now - see the comment on _PIOP_VERIFY for why it is not following sign yet."""
    return _PIOP_VERIFY


def _ot_memopt(base, variant, passes):
    """Full option string for an OT memopt profile over `passes` tree traversals.

    Bundles the knobs that must move together: the BLC window, which is the only
    cursor that actually shrinks OT's peak, and the PIOP batches, whose worth
    depends on that window (see _ot_piop_sign). A batch of None is omitted
    entirely rather than spelled out, so upstream's tau default applies."""
    opts = base
    for flag, value in (("PIOP_NB_PARALLEL_REPETITIONS_SIGN", _ot_piop_sign(passes)),
                        ("PIOP_NB_PARALLEL_REPETITIONS_VERIFY", _ot_piop_verify(passes))):
        if value is not None:
            opts += f" {flag}={value}"
    if passes > 1:
        opts += f" BLC_OT_BATCH_SIZE={_ot_batch(variant, passes)}"
    return opts


def _base_variants():
    """CT/OT x Fast/Short x LUT/Balanced/memopt, x cat1/cat3/cat5. The option
    strings above are category-independent - only MQOM3_VARIANT's cat prefix
    changes - verified by QEMU-building cat3/cat5 with cat1's exact flags
    (LUT, memopt-CT and memopt-OT all pass KAT/correctness unchanged) in the
    round-3 session, matching embedded-experiments' own MQOM2 script (which
    reuses identical GGMTREE_NB_SIMULTANEOUS_LEAVES_LOG/BLC_NB_LEAF_SEEDS_
    IN_PARALLEL values across cat1/cat3/cat5 uniformly, only the MQOM2_VARIANT
    cat prefix changes there too)."""
    runs = []
    for cat in _CATEGORIES:
        runs += [
            # CT - Fast
            _variant("LUT",      "ct", None, "fast",  "lut",      cat, f"{cat}_gf16_fast_ct",  _CT_FAST_LUT),
            _variant("Balanced", "ct", None, "fast",  "balanced", cat, f"{cat}_gf16_fast_ct",  _CT_FAST_BAL),
            _variant("memopt",   "ct", None, "fast",  "memopt",   cat, f"{cat}_gf16_fast_ct",  _CT_FAST_MEM),
            # CT - Short
            _variant("LUT",      "ct", None, "short", "lut",      cat, f"{cat}_gf16_short_ct", _CT_SHORT_LUT),
            _variant("Balanced", "ct", None, "short", "balanced", cat, f"{cat}_gf16_short_ct", _CT_SHORT_BAL),
            _variant("memopt",   "ct", None, "short", "memopt",   cat, f"{cat}_gf16_short_ct", _CT_SHORT_MEM),
            # OT - Fast: "-1" = one tree pass (BLC_OT_BATCH_SIZE defaults to tau),
            # "-2" = two passes (batch = ceil(tau/2), so category-dependent)
            _variant("LUT-1",      "ot", 1, "fast", "lut",      cat, f"{cat}_gf16_fast_ot", _OT_FAST_LUT),
            _variant("Balanced-1", "ot", 1, "fast", "balanced", cat, f"{cat}_gf16_fast_ot", _OT_FAST_BAL),
            _variant("memopt-1",   "ot", 1, "fast", "memopt",   cat, f"{cat}_gf16_fast_ot", _ot_memopt(_OT_FAST_MEM, f"{cat}_gf16_fast_ot", 1)),
            _variant("LUT-2",      "ot", 2, "fast", "lut",      cat, f"{cat}_gf16_fast_ot", _OT_FAST_LUT + f" BLC_OT_BATCH_SIZE={_ot_batch(f'{cat}_gf16_fast_ot', 2)}"),
            _variant("Balanced-2", "ot", 2, "fast", "balanced", cat, f"{cat}_gf16_fast_ot", _OT_FAST_BAL + f" BLC_OT_BATCH_SIZE={_ot_batch(f'{cat}_gf16_fast_ot', 2)}"),
            _variant("memopt-2",   "ot", 2, "fast", "memopt",   cat, f"{cat}_gf16_fast_ot", _ot_memopt(_OT_FAST_MEM, f"{cat}_gf16_fast_ot", 2)),
            # OT - Short: same "-1" / "-2" convention as Fast above
            _variant("LUT-1",      "ot", 1, "short", "lut",      cat, f"{cat}_gf16_short_ot", _OT_SHORT_LUT),
            _variant("Balanced-1", "ot", 1, "short", "balanced", cat, f"{cat}_gf16_short_ot", _OT_SHORT_BAL),
            _variant("memopt-1",   "ot", 1, "short", "memopt",   cat, f"{cat}_gf16_short_ot", _ot_memopt(_OT_SHORT_MEM, f"{cat}_gf16_short_ot", 1)),
            _variant("LUT-2",      "ot", 2, "short", "lut",      cat, f"{cat}_gf16_short_ot", _OT_SHORT_LUT + f" BLC_OT_BATCH_SIZE={_ot_batch(f'{cat}_gf16_short_ot', 2)}"),
            _variant("Balanced-2", "ot", 2, "short", "balanced", cat, f"{cat}_gf16_short_ot", _OT_SHORT_BAL + f" BLC_OT_BATCH_SIZE={_ot_batch(f'{cat}_gf16_short_ot', 2)}"),
            _variant("memopt-2",   "ot", 2, "short", "memopt",   cat, f"{cat}_gf16_short_ot", _ot_memopt(_OT_SHORT_MEM, f"{cat}_gf16_short_ot", 2)),
            # CT - Shorter (GF(2))
            _variant("LUT",      "ct", None, "shorter", "lut",      cat, f"{cat}_gf2_shorter_ct", _CT_SHORTER_LUT),
            _variant("Balanced", "ct", None, "shorter", "balanced", cat, f"{cat}_gf2_shorter_ct", _CT_SHORTER_BAL),
            _variant("memopt",   "ct", None, "shorter", "memopt",   cat, f"{cat}_gf2_shorter_ct", _CT_SHORTER_MEM),
            # OT - Shorter: same "-1" / "-2" convention as Fast above
            _variant("LUT-1",      "ot", 1, "shorter", "lut",      cat, f"{cat}_gf2_shorter_ot", _OT_SHORTER_LUT),
            _variant("Balanced-1", "ot", 1, "shorter", "balanced", cat, f"{cat}_gf2_shorter_ot", _OT_SHORTER_BAL),
            _variant("memopt-1",   "ot", 1, "shorter", "memopt",   cat, f"{cat}_gf2_shorter_ot", _ot_memopt(_OT_SHORTER_MEM, f"{cat}_gf2_shorter_ot", 1)),
            _variant("LUT-2",      "ot", 2, "shorter", "lut",      cat, f"{cat}_gf2_shorter_ot", _OT_SHORTER_LUT + f" BLC_OT_BATCH_SIZE={_ot_batch(f'{cat}_gf2_shorter_ot', 2)}"),
            _variant("Balanced-2", "ot", 2, "shorter", "balanced", cat, f"{cat}_gf2_shorter_ot", _OT_SHORTER_BAL + f" BLC_OT_BATCH_SIZE={_ot_batch(f'{cat}_gf2_shorter_ot', 2)}"),
            _variant("memopt-2",   "ot", 2, "shorter", "memopt",   cat, f"{cat}_gf2_shorter_ot", _ot_memopt(_OT_SHORTER_MEM, f"{cat}_gf2_shorter_ot", 2)),
        ]
    return runs


# ── Shorter (GF(2)) profiles ──────────────────────────────────────────────────
# Same implementation choices as the Short (GF(16)) profiles above - only the
# base field changes, and with it MQOM3_VARIANT. The tree geometry values carry
# over unchanged: SMALL_GGM_TREE_NB_SIMULTANEOUS_LEAVES_LOG=7 stays below
# MQOM3_PARAM_NB_EVALS_LOG (12 for shorter-ct, 13 for shorter-ot, against 11 for
# short) and BLC_NB_LEAF_SEEDS_IN_PARALLEL=64 still divides NB_EVALS.
# Note on PIOP_BITSLICE: it is ON for LUT/Balanced here as it is for Short, but
# shorter is the only family where the bitsliced PIOP actually applies (GF(2)
# base field), and its break-even against the memopt path has NOT been
# established on target - that is precisely what these profiles are for.
_CT_SHORTER_LUT = _CT_SHORT_LUT
_CT_SHORTER_BAL = _CT_SHORT_BAL
_CT_SHORTER_MEM = _CT_SHORT_MEM
_OT_SHORTER_LUT = _OT_SHORT_LUT
_OT_SHORTER_BAL = _OT_SHORT_BAL
_OT_SHORTER_MEM = _OT_SHORT_MEM


# Hardware profile (leia board, STM32F437 AES-128 CRYP accelerator) - cat1
# only: MQOM3 uses larger Rijndael-192/256 for cat3/cat5, which the STM32
# accelerator (AES-128 only) can't handle - the same constraint
# embedded-experiments documents for MQOM2's Hardware profile at L3/L5.
_HARDWARE_VARIANTS = [
    _variant("Hardware", "ct", None, "fast",  "hardware", "cat1", "cat1_gf16_fast_ct",  _CT_FAST_HW,  board="leia"),
    _variant("Hardware", "ct", None, "short", "hardware", "cat1", "cat1_gf16_short_ct", _CT_SHORT_HW, board="leia"),
    _variant("Hard-1", "ot", 1, "fast",  "hardware", "cat1", "cat1_gf16_fast_ot",  _OT_FAST_HW,  board="leia"),
    _variant("Hard-2", "ot", 2, "fast",  "hardware", "cat1", "cat1_gf16_fast_ot",  _OT_FAST_HW + f" BLC_OT_BATCH_SIZE={_ot_batch('cat1_gf16_fast_ot', 2)}", board="leia"),
    _variant("Hard-1", "ot", 1, "short", "hardware", "cat1", "cat1_gf16_short_ot", _OT_SHORT_HW, board="leia"),
    _variant("Hard-2", "ot", 2, "short", "hardware", "cat1", "cat1_gf16_short_ot", _OT_SHORT_HW + f" BLC_OT_BATCH_SIZE={_ot_batch('cat1_gf16_short_ot', 2)}", board="leia"),
]

VARIANTS = _base_variants() + _HARDWARE_VARIANTS


# ── Filter helpers ────────────────────────────────────────────────────────────
# Dimension-aware: tags in the same dimension OR, across dimensions AND.

# Ordered so that --filter's help text can be generated from the same list the
# matching logic uses: the help used to be hand-written and had drifted, naming
# three of the five dimensions and omitting "shorter" and "hardware" outright.
_FILTER_DIMS_ORDERED = [
    ("cat1", "cat3", "cat5"),
    ("ct", "ot"),
    ("fast", "short", "shorter"),
    ("lut", "balanced", "memopt", "hardware"),
    ("batch1", "batch2"),
]
_FILTER_DIMS = [frozenset(dim) for dim in _FILTER_DIMS_ORDERED]
_FILTER_DIMS_HELP = " ".join("{" + ",".join(dim) + "}" for dim in _FILTER_DIMS_ORDERED)


def _filter_matches(run_tags, active_filters):
    remaining = set(active_filters)
    for dim in _FILTER_DIMS:
        dim_active = remaining & dim
        if not dim_active:
            continue
        remaining -= dim_active
        if not (run_tags & dim_active):
            return False
    return remaining <= run_tags


def _norm_variant(name):
    """Normalize an MQOM3_VARIANT name for comparison. The scheme spells its
    variants with hyphens (cat1-gf2-shorter-ot) while MQOM3_VARIANT and this
    file use underscores, so accept either spelling on the command line."""
    return name.strip().lower().replace("-", "_")


def _variant_matches(mqom3_variant, selectors):
    """Match an MQOM3_VARIANT against --variant selectors, by leading name
    components. Variant names read {cat}_{field}_{tradeoff}_{ct,ot}, so 'cat5'
    selects every cat5 variant, 'cat5_gf2' every cat5 GF(2) one, and the full
    'cat5_gf2_shorter_ot' just that one. Matching whole components rather than
    raw string prefixes keeps 'cat1_gf16_f' from silently selecting anything."""
    parts = _norm_variant(mqom3_variant).split("_")
    for sel in selectors:
        sel_parts = sel.split("_")
        if len(sel_parts) <= len(parts) and parts[:len(sel_parts)] == sel_parts:
            return True
    return False


# ── Formatters ────────────────────────────────────────────────────────────────

def _mc(cycles):
    if cycles is None:
        return "N/A"
    return f"{cycles / 1e6:.2f}"


def _b(v):
    return str(v) if v is not None else "N/A"


def _kb(v):
    """Bytes -> KB, for the KeyGen/Sign/Verify memory columns - kept separate
    from _b() (still bytes, used for the signature-size column, conventionally
    reported in bytes rather than KB) so only the memory figures being
    compared against the MQOM2 KB reference get converted.

    Decimal KB (1000 bytes), NOT KiB. This has to match the _MQOM2_REF figures
    sitting in the next column, and those come from embedded-experiments'
    README.md, which is decimal: it reports the 256x256 = 65536-byte GF(256)
    multiplication table as "65 KB" (65536/1000 = 65.5), where a binary
    division would have given exactly 64. Dividing by 1024 here would quietly
    understate every MQOM3 figure by 2.4% against the MQOM2 column."""
    if v is None:
        return "N/A"
    return f"{v / 1000:.2f}"


def _correct(r):
    """Correctness column: N/A when unavailable, but distinguishes "never ran
    this far" (a KAT failure panics before the normal sign/verify loop) from
    a genuine "didn't check" - see --show-correctness's --kat interaction."""
    if r.get("correctness_tot"):
        return f"{r.get('correctness_ok')}/{r.get('correctness_tot')}"
    if r.get("kat_requested") is not None and r.get("kat_ok") is False:
        return "N/A (KAT failed)"
    return "N/A"


def _kat(r):
    n = r.get("kat_requested")
    if n is None:
        return "N/A"
    if r.get("kat_ok"):
        return f"{n}/{n} OK"
    fail_at = r.get("kat_fail_at")
    return f"FAIL(#{fail_at})" if fail_at is not None else "FAIL"


# LUT rows' KeyGen/Sign figures (not Verify - only KeyGen/Sign touch secret
# data through the non-constant-time LUT path) and every Hardware figure
# carry a footnote marker in embedded-experiments' own tables - replicated
# here for markdown/latex output only (not terminal - these are the
# "shareable" formats). See FOOTNOTE_LUT_MD/FOOTNOTE_HW_MD for the text.
FOOTNOTE_LUT_TXT = "Performance results rely on LUT use over secret entries."
FOOTNOTE_HW_TXT = "Uses hardware acceleration for AES-128 (only on the LEIA board)."


def _mark_md(text, profile, col):
    if profile == "hardware":
        return f"{text}†"  # dagger
    if profile == "lut" and col in ("keygen", "sign"):
        return f"{text}★"  # star
    return text


def _mark_tex(text, profile, col):
    if profile == "hardware":
        return f"{text}$^\\dagger$"
    if profile == "lut" and col in ("keygen", "sign"):
        return f"{text}$^\\star$"
    return text


def _footnotes_needed(rows):
    profiles = {run["profile"] for run, _r in rows}
    return ("lut" in profiles, "hardware" in profiles)


def _group_by_scheme(runs_and_results):
    groups = {}
    for run, r in runs_and_results:
        key = f"{run['scheme']}{run['batch'] or ''}"
        groups.setdefault((run["cat"], key, run["tier"]), []).append((run, r))
    return groups


def _scheme_title(scheme):
    return {"ct": "CT", "ot1": "OT unbatched (-1)", "ot2": "OT batched (-2)"}.get(scheme, scheme)


def _instance_name(mqom3_variant):
    """cat1_gf16_fast_ct -> MQOM3-L1-gf16-fast-ct, the specification's own naming."""
    parts = mqom3_variant.split("_")
    return "MQOM3-L" + parts[0][len("cat"):] + "-" + "-".join(parts[1:])


_PROFILE_TITLE = {"lut": "LUT", "balanced": "Balanced",
                  "memopt": "Memory", "hardware": "Hardware"}
# Descending signature size, as the specification's own benchmark tables order them.
_TIER_ORDER = {"shorter": 0, "short": 1, "fast": 2}
# Marks carried by whole profiles, not by individual runs. The star is on KeyGen
# and Sign only: verification never indexes a table with secret material, so the
# caveat does not apply to it.
_FOOTNOTE_STAR = "Performance results rely on LUT use over secret entries."
_FOOTNOTE_DAGGER = "Uses hardware acceleration for AES-128 (only on the LEIA board)."
# Per-harness column sets: (group title, memory field, cycles field, mark class).
# The mark class is what _mark_md/_mark_tex key on, so the LUT star lands on the
# operations that actually index a table with secret material and nowhere else.
_HARNESS_COLS = {
    "default": [("KeyGen", "keygen_mem", "keygen_cycles", "keygen"),
                ("Sign", "sign_mem", "sign_cycles", "sign"),
                ("Verify", "verify_mem", "verify_cycles", "verify")],
    "presign": [("KeyGen", "keygen_mem", "keygen_cycles", "keygen"),
                ("Prepare", "prepare_mem", "prepare_cycles", "sign"),
                ("Finalize", "finalize_mem", "finalize_cycles", "sign"),
                ("Verify", "verify_mem", "verify_cycles", "verify")],
    "stream":  [("Init", "sv_init_mem", "sv_init_cycles", "verify"),
                ("Update hdr/prefix", "sv_hdr_mem", "sv_hdr_cycles", "verify"),
                ("Update exec chunk", "sv_chunk_mem", "sv_chunk_cycles", "verify"),
                ("Finalize", "sv_final_mem", "sv_final_cycles", "verify")],
}
_HARNESS_FLAG = {"default": "", "presign": "PRESIGN_TEST=1", "stream": "VERIFY_STREAM_TEST=1"}
_HARNESS_TITLE = {"default": "", "presign": ", pre-signature API",
                  "stream": ", streamed verification"}
# Set by main() from --harness; the formatters are called without extra plumbing.
_ACTIVE_HARNESS = "default"


def _specs_groups(runs_and_results):
    """Rows for the specification-style tables: one group per profile, ordered by
    security category then by descending signature size, each row carrying its
    Batching value (the number of OT tree passes; '-' for CT, which has one
    independent tree per execution and thus nothing to batch)."""
    by_profile = {}
    for run, r in runs_and_results:
        by_profile.setdefault(run["profile"], []).append((run, r))
    for profile in ("lut", "balanced", "memopt", "hardware"):
        rows = by_profile.get(profile)
        if not rows:
            continue
        rows.sort(key=lambda p: (p[0]["cat"], _TIER_ORDER.get(p[0]["tier"], 9),
                                 p[0]["scheme"], p[0]["batch"] or 0))
        built = []
        for run, r in rows:
            built.append((run["cat"],
                          _instance_name(run["mqom3_variant"]),
                          str(run["batch"]) if run["batch"] else "-",
                          [v for _t, mf, cf, _k in _HARNESS_COLS[_ACTIVE_HARNESS]
                             for v in (_kb(r.get(mf)), _mc(r.get(cf)))]))
        yield _PROFILE_TITLE.get(profile, profile), profile, built


def format_specs_md(runs_and_results, show_cycles=True, show_kat=False,
                    show_mqom2=False, show_correct=False, show_grinding=False):
    """Markdown rendering of the specification-style tables - same content and
    ordering as format_specs, for checking the figures without LaTeX in the way."""
    del show_cycles, show_kat, show_mqom2, show_correct, show_grinding
    cols = ["Instance", "Batching"]
    for title, _mf, _cf, _k in _HARNESS_COLS[_ACTIVE_HARNESS]:
        cols += [f"{title} (kB)", f"{title} (Mc)"]
    out = ["# MQOM3 embedded benchmark results\n"]
    for title, profile, rows in _specs_groups(runs_and_results):
        out.append(f"\n## {title}\n")
        marked = []
        for _cat, inst, batch, cells in rows:
            klass = [k for _t, _m, _c, k in _HARNESS_COLS[_ACTIVE_HARNESS] for _ in (0, 1)]
            marked.append([inst, batch] + [_mark_md(c, profile, col)
                                           for c, col in zip(cells, klass)])
        body = marked
        widths = [max(len(r[i]) for r in ([cols] + body)) for i in range(len(cols))]
        out.append("| " + " | ".join(c.ljust(w) for c, w in zip(cols, widths)) + " |")
        out.append("|" + "|".join("-" * (w + 2) for w in widths) + "|")
        for r in body:
            out.append("| " + " | ".join(c.ljust(w) for c, w in zip(r, widths)) + " |")
        if profile == "lut":
            out.append(f"\n\u2605 {_FOOTNOTE_STAR}")
        elif profile == "hardware":
            out.append(f"\n\u2020 {_FOOTNOTE_DAGGER}")
    return "\n".join(out) + "\n"


def format_specs(runs_and_results, show_cycles=True, show_kat=False,
                 show_mqom2=False, show_correct=False, show_grinding=False):
    """Specification-style LaTeX: one table per profile, rows grouped by security
    category, and a dedicated Batching column holding the number of OT tree
    passes ('-' for CT, which has one independent tree per execution and thus
    nothing to batch). Mirrors the tabular style of the Benchmarks section."""
    del show_cycles, show_kat, show_mqom2, show_correct, show_grinding
    out = []
    for title, profile, rows in _specs_groups(runs_and_results):
        out.append(r"\begin{table}[H]")
        out.append(r"  \centering")
        out.append(rf"  \caption{{Benchmark of the \textbf{{{title}}} profile of \MQOM"
                   rf"{_HARNESS_TITLE[_ACTIVE_HARNESS]} on a "
                   r"Cortex-M4, at the board's zero-wait-state benchmark clock. Memory is the "
                   r"peak stack plus global tables usage; the Batching column is the number of "
                   r"traversals of the shared OT tree."
                   rf"\label{{tab:benchmark-embedded-{profile}}}}}")
        out.append(r"  \medskip")
        out.append(r"  \scalebox{0.90}{")
        groups = _HARNESS_COLS[_ACTIVE_HARNESS]
        ncol = 2 + 2 * len(groups)
        out.append(r"  \begin{tabular}{cc|" + "|".join(["cc"] * len(groups)) + "}")
        heads = []
        for i, (title, _mf, _cf, _k) in enumerate(groups):
            sep = "c" if i == (len(groups) - 1) else "c|"
            heads.append(rf"\multicolumn{{2}}{{{sep}}}{{{title}}}")
        out.append(r"  \multirow{2}{*}{Instance} & \multirow{2}{*}{Batching} & "
                   + " & ".join(heads) + rf" \\ \cline{{3-{ncol}}}")
        out.append("   & & " + " & ".join(["kB & cycles"] * len(groups)) + r" \\ \hline")
        prev_cat = None
        for cat, inst, batching, cells in rows:
            if prev_cat is not None and cat != prev_cat:
                out.append(r"  \midrule")
            prev_cat = cat
            cells = [c if c == "N/A" else (c + "M" if i % 2 else c)
                     for i, c in enumerate(cells)]
            klass = [k for _t, _m, _c, k in _HARNESS_COLS[_ACTIVE_HARNESS] for _ in (0, 1)]
            cells = [_mark_tex(c, profile, col) for c, col in zip(cells, klass)]
            out.append(f"  \\textsf{{{inst}}} & {batching} & " + " & ".join(cells) + r" \\")
        out.append(r"  \end{tabular}}")
        if profile == "lut":
            out.append(r"  \medskip")
            out.append(rf"  {{\small $^\star$ {_FOOTNOTE_STAR}}}")
        elif profile == "hardware":
            out.append(r"  \medskip")
            out.append(rf"  {{\small $^\dagger$ {_FOOTNOTE_DAGGER}}}")
        out.append(r"\end{table}")
        out.append("")
    return "\n".join(out)


def format_terminal(runs_and_results, show_cycles=True, show_kat=False,
                     show_mqom2=False, show_correct=False, show_grinding=False):
    out = []
    groups = _group_by_scheme(runs_and_results)
    multi_cat = len({cat for cat, _, _ in groups}) > 1
    for (cat, scheme, tier), rows in sorted(groups.items()):
        title = _scheme_title(scheme)
        cat_prefix = f"{cat.upper()} " if multi_cat else ""
        out.append(f"\n=== {cat_prefix}{title} - {tier.capitalize()} ===")
        cols = ["Profile", "KeyGen(KB)", "Sign(KB)", "Verify(KB)", "Sig(B)"]
        if show_cycles:
            cols += ["KGen(Mc)", "Sign(Mc)", "Verify(Mc)"]
        if show_grinding:
            cols += ["Grind mean(Mc)", "Grind std(Mc)"]
        if show_mqom2:
            cols += ["MQOM2(KB)", "MQOM2(Mc)"]
        if show_correct:
            cols += ["Correct"]
        if show_kat:
            cols += ["KAT"]
        widths = ([12, 10, 9, 10, 8] + ([9, 9, 10] if show_cycles else [])
                  + ([14, 13] if show_grinding else [])
                  + ([20, 20] if show_mqom2 else []) + ([14] if show_correct else [])
                  + ([12] if show_kat else []))
        hdr = "| " + " | ".join(f"{c:<{w}}" for c, w in zip(cols, widths)) + " |"
        sep = "|" + "|".join("-" * (w + 2) for w in widths) + "|"
        out.append(hdr)
        out.append(sep)
        for run, r in rows:
            ref = run["mqom2_ref"]
            ref_kb = f"{ref[0]}/{ref[1]}/{ref[2]}" if ref else "N/A"
            ref_mc = f"{ref[3]}/{ref[4]}/{ref[5]}" if ref else "N/A"
            cells = [run["label"], _kb(r.get("keygen_mem")), _kb(r.get("sign_mem")),
                     _kb(r.get("verify_mem")), _b(r.get("sig_size"))]
            if show_cycles:
                cells += [_mc(r.get("keygen_cycles")), _mc(r.get("sign_cycles")),
                          _mc(r.get("verify_cycles"))]
            if show_grinding:
                cells += [_mc(r.get("grind_mean_cycles")), _mc(r.get("grind_stddev_cycles"))]
            if show_mqom2:
                cells += [ref_kb, ref_mc]
            if show_correct:
                cells += [_correct(r)]
            if show_kat:
                cells += [_kat(r)]
            out.append("| " + " | ".join(f"{c:<{w}}" for c, w in zip(cells, widths)) + " |")
    return "\n".join(out) + "\n"


# ── CLI ────────────────────────────────────────────────────────────────────────

def format_sign_breakdown(runs_and_results):
    """One sub-table per execution profile: where the signing cycles go.

    A top-level post can legitimately read zero: the coarse probes
    (BS_BLC_COMMIT, BS_PIOP_COMPUTE, BS_BLC_OPEN) sit in sign.c, which the
    memopt build does not go through - sign_memopt.c carries only
    BS_SAMPLE_CHALLENGE. Its children still report, since those probes live in
    blc_*_memopt.c and piop_memopt.c. So an unmeasured parent is shown as "n/a"
    and its effective weight is taken as the sum of its children; treating it as
    a real zero is what produced percentages above 3000 % in an earlier version
    of this table. Percentages are relative to the sum of those effective
    top-level weights, which is what is actually accounted for - not the run's
    total, since the probes do not tile the whole of Sign.

    Both ms and cycles are shown because either can be the meaningful one: QEMU
    has no cycle counter and reports 0 cycles throughout, a real board reports
    both. Percentages follow whichever column carries information.

    Totals are those of the INSTRUMENTED run: BENCHMARK=1 adds real probe
    overhead (the Makefile says so where it defines the flag), so they
    legitimately differ from the headline table. Comparing a breakdown row
    against the main table is a category error; comparing breakdown rows
    against each other is what this is for."""
    out = ["", "=" * 84,
           "  SIGNING CYCLE BREAKDOWN (instrumented build, BENCHMARK=1)",
           "  Totals differ from the main table by design: the probes cost cycles.",
           "  Verification carries no probes upstream, hence signing only.",
           "=" * 84]
    any_row = False
    for run, res in runs_and_results:
        rows = res.get("sign_breakdown") or []
        if not rows:
            continue
        any_row = True
        use_cycles = any((c or 0) > 0 for _p, _l, _m, c in rows)
        val = (lambda ms, cy: (cy or 0.0)) if use_cycles else (lambda ms, cy: ms)

        own, children, child_cycles, child_ms = {}, {}, {}, {}
        for parent, label, ms, cycles in rows:
            if parent is None:
                own[label] = val(ms, cycles)
            else:
                children.setdefault(parent, 0.0)
                children[parent] += val(ms, cycles)
                child_cycles[parent] = child_cycles.get(parent, 0.0) + (cycles or 0.0)
                child_ms[parent] = child_ms.get(parent, 0.0) + ms
        # A parent that never ran its probe is worth what its children measured.
        eff = {k: (v if v > 0 else children.get(k, 0.0)) for k, v in own.items()}
        total = sum(eff.values())
        missing = [k for k, v in own.items() if v == 0 and children.get(k, 0) > 0]

        out.append("")
        out.append(f"  {_instance_name(run['mqom3_variant'])}  [{run['label']}]")
        if not use_cycles:
            out.append("    (no cycle counter on this target - percentages follow the ms column)")
        if missing:
            out.append(f"    (no probe on the memopt path for: {', '.join(missing)}"
                       f" - \"~\" marks a figure summed from their children)")
        out.append(f"    {'post':<34}{'cycles':>14}{'ms':>11}{'  % top':>9}{'  % parent':>11}")
        out.append(f"    {'-' * 79}")
        for parent, label, ms, cycles in rows:
            v = val(ms, cycles)
            if parent is None:
                shown, base = eff.get(label, 0.0), None
                name = label
                if (cycles or 0) > 0 or not children.get(label):
                    cyc = f"{cycles:,.0f}" if cycles is not None else "-"
                    msv = f"{ms:>11.2f}"
                else:
                    # No probe of its own: show the children's sum, marked "~"
                    # so nobody mistakes a reconstituted figure for a measured
                    # one. Printing 0 here is what produced percentages above
                    # 3000 % in an earlier version of this table.
                    cyc = f"~{child_cycles.get(label, 0.0):,.0f}"
                    msv = f"{child_ms.get(label, 0.0):>11.2f}"
            else:
                shown, base = v, eff.get(parent)
                name, cyc = f"  {label}", (f"{cycles:,.0f}" if cycles is not None else "-")
                msv = f"{ms:>11.2f}"
            pct = f"{100.0 * shown / total:8.1f}" if total else f"{'-':>8}"
            ppc = f"{100.0 * v / base:10.1f}" if (base and base > 0) else f"{'-':>10}"
            out.append(f"    {name:<34}{cyc:>14}{msv}{pct} {ppc}")
        out.append(f"    {'-' * 79}")
        unit = "cycles" if use_cycles else "ms"
        out.append(f"    {'accounted for by the probes (' + unit + ')':<34}{total:>14,.0f}")
        run_total = res.get("sign_cycles")
        if use_cycles and run_total:
            out.append(f"    {'this run total (instrumented)':<34}{run_total:>14,.0f}"
                       f"   -> probes cover {100.0 * total / run_total:.0f} %")
    if not any_row:
        out.append("")
        out.append("  No run carried a breakdown: rebuild with --sign-breakdown.")
    return "\n".join(out) + "\n"


def format_stack_posts(runs_and_results, top=6):
    """Cumulative stack per post, along the worst-case call chain of each entry
    point - the figure that answers "what does BLC actually cost me here".

    Frames alone cannot answer that: they are not concurrently live, so the
    largest frame of a post says nothing about the post's contribution to the
    peak. What does is the deepest chain from crypto_sign / crypto_sign_open,
    with each frame on it charged to its module. That total is directly
    comparable to the firmware's painted peak, which is printed next to it: the
    two agreeing is the sanity check that the graph is complete."""
    out = ["", "=" * 84,
           "  CUMULATIVE STACK BY POST (-fstack-usage + -fdump-ipa-cgraph)",
           "  Worst-case call chain per entry point, each frame charged to its module.",
           "  Only functions surviving --gc-sections are counted. Indirect calls are",
           "  absent from the call graph, and recursion is cut at its own frame, so a",
           "  total BELOW the measured peak means the graph missed something.",
           "=" * 84]
    for run, res in runs_and_results:
        st = res.get("stack_posts")
        if not st:
            continue
        out.append("")
        out.append(f"  {_instance_name(run['mqom3_variant'])}  [{run['label']}]")
        if st.get("no_edges"):
            out.append("    (!) no .cgraph found: rebuild with --stack-posts so the firmware")
            out.append("        make gets GEN_STATIC_STACK_ANALYSIS=1")
        if st.get("dropped") is None:
            out.append("    (!) firmware ELF not found: no reachability filter applied")
        elif st.get("dropped"):
            out.append(f"    ({st['dropped']} frames dropped as unreachable in this profile)")
        if st.get("cyclic"):
            out.append(f"    (!) recursion cut for: {', '.join(st['cyclic'][:4])}"
                       f"{' ...' if len(st['cyclic']) > 4 else ''} - totals are lower bounds")

        measured = {"crypto_sign": res.get("sign_mem"),
                    "crypto_sign_open": res.get("verify_mem"),
                    "crypto_sign_keypair": res.get("keygen_mem")}
        for rname, info in st.get("roots", {}).items():
            meas = measured.get(rname)
            head = f"    {rname}: worst chain {info['total']:,} B"
            if meas:
                head += f"   (measured peak {meas:,} B, {100.0 * info['total'] / meas:.0f} %)"
            out.append("")
            out.append(head)
            for post, val in sorted(info["by_post"].items(), key=lambda kv: -kv[1]):
                if val == 0:
                    continue
                share = 100.0 * val / info["total"] if info["total"] else 0.0
                out.append(f"      {post:<12}{val:>10,} B{share:>8.1f} %")
            absent = [p for p, _ in _STACK_POSTS if info["by_post"].get(p, 0) == 0]
            if absent:
                # Worth spelling out: a post missing from the list above is not
                # an oversight, it is a post the worst-case chain does not go
                # through - which is exactly the actionable part.
                out.append(f"      not on this chain: {', '.join(absent)}")
            out.append(f"      {'depth':<12}{len(info['path']):>10} frames")
            # The tightest fork is the interesting one: it bounds what any
            # single-subtree optimization can return before another branch
            # takes over as the peak.
            forks = sorted(info.get("branches", []), key=lambda b: b["headroom"])[:3]
            for b in forks:
                cv, cn, cp = b["chosen"]
                av, an, ap = b["alt"]
                out.append(f"      fork at {b['at']}:")
                out.append(f"        taken     {cv:>8,} B  {cn} [{cp}]")
                out.append(f"        next best {av:>8,} B  {an} [{ap}]"
                           f"   -> headroom {b['headroom']:,} B")

        if st.get("deepest"):
            out.append("")
            out.append("    deepest subtree rooted in each post (in isolation, not additive):")
            for post, (val, fn) in sorted(st["deepest"].items(), key=lambda kv: -kv[1][0]):
                out.append(f"      {post:<12}{val:>10,} B   {fn}")
    if len(out) == 7:
        out.append("")
        out.append("  No stack data: rebuild with --stack-posts.")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--board", choices=BOARD_CHOICES, default="qemu_mps2",
                     help="Target: 'qemu_mps2' (default, no hardware/port needed), "
                          "'nucleol4r5zi' or 'stm32discovery' (real boards, need --port), "
                          "or 'leia' (STM32F437 with AES-128 hardware accel, need --port - "
                          "only runs the Hardware-profile variants, see --list-filters).")
    ap.add_argument("--port", help="UART serial port (real boards only).")
    ap.add_argument("--verbose", action="store_true",
                     help="Print each serial line as it arrives (real boards).")
    ap.add_argument("--no-compile", action="store_true", help="Skip firmware compilation.")
    ap.add_argument("--no-flash", action="store_true", help="Skip board flashing (real boards only).")
    ap.add_argument("--timeout", type=int, default=None,
                     help="Run timeout in seconds. Default: 90 for QEMU; for real "
                          "boards 800 for cat1, scaled x3 for cat3 and x6 for cat5 "
                          "(run time grows steeply with the category). Giving an "
                          "explicit value disables that scaling and applies it to "
                          "every run.")
    ap.add_argument("--output", choices=["terminal", "markdown", "latex", "both"], action="append",
                     dest="outputs", metavar="FORMAT",
                     help="Output format (repeatable). 'markdown' and 'latex' both render the "
                          "specification's table style: one table per profile, rows grouped by "
                          "security category, with a Batching column giving the number of OT "
                          "tree passes ('-' for CT). 'both' is markdown + latex, as in "
                          "bench_table.py's --format. Default: terminal only. Every format is "
                          "printed to stdout and nothing is ever written to disk - redirect or "
                          "copy from the terminal if you want a file.")
    cycles_group = ap.add_mutually_exclusive_group()
    cycles_group.add_argument("--show-qemu-cycles", action="store_true",
                     help="Force cycle columns on for QEMU (off by default there: QEMU has "
                          "no calibrated cycle counter - KeyGen/Verify read 0, and Sign's "
                          "'PoW adjusted' figure is a formula, not a real measurement. "
                          "Always on for real boards.)")
    cycles_group.add_argument("--no-cycles", action="store_true",
                     help="Omit cycle columns even on real boards.")
    ap.add_argument("--show-mqom2", action="store_true",
                     help="Show the MQOM2 comparison column (KeyGen/Sign/Verify KB and Mcycles, "
                          "from embedded-experiments' README - see the printed footnotes in "
                          "markdown/latex output for the LUT/Hardware caveats on those figures). "
                          "Off by default.")
    ap.add_argument("--show-correctness", action="store_true",
                     help="Show the Correctness column (crypto_sign/crypto_sign_open "
                          "self-consistency check). Off by default; combines with --kat (shows "
                          "'N/A (KAT failed)' instead of a bare N/A when a KAT failure prevented "
                          "the normal sign/verify loop from running at all).")
    ap.add_argument("--filter", action="append", default=[], dest="filters", metavar="TAG",
                     help="Only run/display variants matching TAG (repeatable). "
                          f"Dimensions: {_FILTER_DIMS_HELP}. "
                          "Same-dimension tags OR, cross-dimension AND. "
                          "Use --list-filters to see all tags.")
    ap.add_argument("--variant", action="append", default=[], dest="variants", metavar="NAME",
                     help="Only run/display runs whose MQOM3_VARIANT matches NAME "
                          "(repeatable). NAME matches on leading name components, so it is "
                          "inclusive: 'cat5' takes every cat5 variant, 'cat5_gf2' every cat5 "
                          "GF(2) one, 'cat5_gf2_shorter_ot' just that one. Hyphens and "
                          "underscores are interchangeable. Orthogonal to --filter: several "
                          "--variant values OR together, and the result is ANDed with the tag "
                          "filters, a contradiction between the two being reported as an error. "
                          "Use --list-variants to see all names.")
    ap.add_argument("--clock", choices=("benchmark", "fast"), default="benchmark",
                     help="Core clock the firmware configures at boot (default: benchmark). "
                          "'benchmark' runs from the internal oscillator with zero flash wait "
                          "states, so cycle counts measure the core alone - this is what the "
                          "reference tables use. 'fast' engages the PLL (nucleol4r5zi: "
                          "16 -> 120 MHz, others: -> 168 MHz), finishing runs several times "
                          "sooner, but reintroduces flash wait states: the cycle columns are "
                          "then NOT comparable to the tables. No effect on qemu_mps2, whose "
                          "clock is fixed.")
    ap.add_argument("--harness", choices=("default", "presign", "stream"), default="default",
                     help="Which embedded test harness to build and time. 'default' measures "
                          "KeyGen/Sign/Verify. 'presign' splits signing into crypto_sign_prepare "
                          "and crypto_sign_finalize (pre-signature API). 'stream' measures the "
                          "streamed verification API step by step: Init, Update for the "
                          "header/prefix, Update for one per-execution chunk, and Finalize. Each "
                          "harness has its own set of result columns.")
    ap.add_argument("--list-variants", action="store_true", help="List all variants and exit.")
    ap.add_argument("--list-filters", action="store_true", help="List available filter tags and exit.")
    ap.add_argument("--kat", action="store_true",
                     help=f"Build with the embedded KAT self-test enabled "
                          f"(-DEMBEDDED_KAT_TESTS, {DEFAULT_KAT_COUNT} test vectors by default) "
                          f"and check the UART output for '[+] OK: all tests passed'.")
    ap.add_argument("--kat-count", type=int, default=DEFAULT_KAT_COUNT, metavar="N",
                     help=f"Number of embedded KAT vectors to check when --kat is set "
                          f"(default: {DEFAULT_KAT_COUNT}; capped at 100, the number of "
                          f"NIST KAT vectors - large counts are slow).")
    ap.add_argument("--grinding-stats", type=int, default=None, metavar="N",
                     help="Sample the grinding (proof-of-work) cost N times on-device "
                          "(fresh random sig_id each sample, independent of a full "
                          "crypto_sign() call) and report its mean and standard deviation "
                          "in Megacycles. Off by default. Subject to the same QEMU cycle-"
                          "counter caveat as the other cycle columns.")
    ap.add_argument("--sign-breakdown", action="store_true",
                    help="Add BENCHMARK=1 to the build and print a per-post cycle "
                         "breakdown of signing. The probes cost real cycles, so the "
                         "breakdown totals will not match the main table - that is "
                         "expected. Signing only: upstream has no verification probes.")
    ap.add_argument("--stack-posts", action="store_true",
                    help="Compile with -fstack-usage and print the static stack frames "
                         "grouped by module (PIOP / BLC / GGM / XOF / Rijndael), to see "
                         "which post dominates before tuning the batch parameters. "
                         "Covers signing and verification; needs no instrumentation.")
    ap.add_argument("--extra-options", default="", metavar="OPTIONS",
                     help="Extra MQOM3_OPTIONS flags appended after each profile's own "
                          "options string, e.g. --extra-options \"BLC_NB_LEAF_SEEDS_IN_PARALLEL=8\". "
                          "make processes repeated command-line variable assignments left to "
                          "right with the last one winning, so this genuinely overrides a "
                          "flag the profile already sets (not just adds a new one) - unlike "
                          "exporting MQOM3_OPTIONS yourself, which run_make() always shadows "
                          "with the profile's own hardcoded string. Applies to every run in "
                          "this invocation, not per-profile.")
    args = ap.parse_args()

    if args.list_variants:
        print(f"{'Label':<14} {'Scheme':<6} {'Tier':<7} {'MQOM3_VARIANT':<22} {'Board':<8} Tags")
        for v in VARIANTS:
            print(f"{v['label']:<14} {v['scheme']:<6} {v['tier']:<7} "
                  f"{v['mqom3_variant']:<22} {v['board'] or '(any)':<8} {','.join(sorted(v['tags']))}")
        return

    if args.list_filters:
        all_tags = frozenset().union(*(v["tags"] for v in VARIANTS))
        print("Filter tags:")
        for tag in sorted(all_tags):
            print(f"  {tag}")
        return

    is_qemu = args.board in QEMU_BOARDS
    if not is_qemu and not args.port:
        ap.error("--port is required for real boards (not needed for --board qemu_mps2)")
    if not is_qemu and serial is None:
        ap.error("pyserial not installed. Run: pip install pyserial")
    if args.kat_count < 1 or args.kat_count > 100:
        ap.error("--kat-count must be between 1 and 100 (the number of NIST KAT vectors).")
    if args.grinding_stats is not None and not (1 <= args.grinding_stats <= 1000):
        ap.error("--grinding-stats must be between 1 and 1000 (each sample runs a full "
                 "grinding search - large counts are slow).")

    global _ACTIVE_HARNESS
    _ACTIVE_HARNESS = args.harness
    extra_cflags = ""
    if args.kat:
        extra_cflags += f" -DEMBEDDED_KAT_TESTS -DEMBEDDED_KAT_NUM_TESTS={args.kat_count}"
        print(f"  [note]  embedded KAT self-test enabled: {args.kat_count} vector(s) "
              f"per variant, checked against '[+] OK: all tests passed'.\n")
    show_grinding_stats = args.grinding_stats is not None
    if show_grinding_stats:
        extra_cflags += f" -DGRINDING_STATS_ITERS={args.grinding_stats}"
        print(f"  [note]  grinding cost statistics enabled: {args.grinding_stats} "
              f"sample(s) per variant.\n")
    firmware_cflags = ""
    if args.clock == "fast":
        bench_mhz, fast_mhz = _CLOCK_MHZ.get(args.board, (None, None))
        if is_qemu:
            # Defining EMBEDDED_CLOCK_FAST here would only make the firmware
            # announce CLOCK_FAST while still running at its single fixed
            # frequency, so leave the build alone and say why.
            print(f"  [note]  --clock fast ignored: {args.board} has a single fixed "
                  f"clock ({bench_mhz} MHz).\n")
        else:
            firmware_cflags += " -DEMBEDDED_CLOCK_FAST"
            speedup = f"{fast_mhz / bench_mhz:.1f}x " if bench_mhz else ""
            print(f"  [note]  CLOCK_FAST selected: {bench_mhz} -> {fast_mhz} MHz "
                  f"({speedup}sooner in wall-clock time). Flash wait states come back, "
                  f"so cycle figures are NOT comparable to the reference tables - keep "
                  f"the default --clock benchmark for those.\n")
    # GEN_STATIC_STACK_ANALYSIS=1 is the Makefile's own switch (it adds both
    # -fstack-usage and -fdump-ipa-cgraph to MCU_CFLAGS, which flow into the
    # mqom3_ref sub-make); passing -fstack-usage by hand would give frames but
    # no call graph, hence no cumulative figure.
    extra_cflags = extra_cflags.strip()
    firmware_cflags = firmware_cflags.strip()

    timeout = args.timeout or (DEFAULT_TIMEOUT_QEMU if is_qemu else DEFAULT_TIMEOUT_BOARD)
    # QEMU has no calibrated cycle counter: KeyGen/Verify read 0 and Sign's
    # "PoW adjusted" figure is derived from a formula, not measured cycles -
    # showing them by default would look like real data. Real boards show
    # cycles by default; either can be overridden explicitly. Grinding stats
    # are a cycle-based metric too, so they follow the same visibility rule.
    show_cycles = args.show_qemu_cycles or (not is_qemu and not args.no_cycles)
    if is_qemu and not args.show_qemu_cycles:
        print("  [note]  cycle columns hidden (QEMU has no calibrated cycle counter); "
              "use --show-qemu-cycles to force them on.\n")
    show_grinding_stats = show_grinding_stats and show_cycles

    active_filters = frozenset(f.lower() for f in args.filters)
    if active_filters:
        all_tags = frozenset().union(*(v["tags"] for v in VARIANTS))
        unknown = active_filters - all_tags
        if unknown:
            print(f"WARNING: unknown filter tag(s): {', '.join(sorted(unknown))} "
                  f"- use --list-filters to see valid tags.", file=sys.stderr)
    by_filter = [v for v in VARIANTS if _filter_matches(v["tags"], active_filters)]

    # --variant selects on MQOM3_VARIANT itself, a dimension the tags do not
    # carry: several --variant values OR together, and the surviving runs are
    # then ANDed with whatever --filter selected. The two are computed apart so
    # that an empty result can say which of the two is responsible.
    active_variants = frozenset(_norm_variant(v) for v in args.variants)
    if active_variants:
        unknown = sorted(s for s in active_variants
                         if not any(_variant_matches(v["mqom3_variant"], {s}) for v in VARIANTS))
        if unknown:
            print(f"WARNING: --variant selector(s) matching nothing: {', '.join(unknown)} "
                  f"- use --list-variants to see valid names.", file=sys.stderr)
    by_variant = [v for v in VARIANTS
                  if (not active_variants) or _variant_matches(v["mqom3_variant"], active_variants)]

    by_filter_ids = {id(v) for v in by_filter}
    runs = [v for v in by_variant if id(v) in by_filter_ids]

    # Report an empty selection rather than printing an empty table, and say
    # which of the two mechanisms is responsible so the user knows what to relax.
    if not runs and (active_filters or active_variants):
        if active_filters and not by_filter:
            print(f"ERROR: the --filter tags are mutually exclusive: "
                  f"{', '.join(sorted(active_filters))} selects no variant at all. "
                  f"Tags of one dimension OR together, but different dimensions are "
                  f"ANDed - see --list-filters.", file=sys.stderr)
        elif active_variants and not by_variant:
            print(f"ERROR: --variant {', '.join(sorted(active_variants))} matches no "
                  f"variant - see --list-variants.", file=sys.stderr)
        else:
            reachable = frozenset().union(*(v["tags"] for v in by_variant))
            impossible = sorted(t for t in active_filters if t not in reachable)
            print(f"ERROR: --variant and --filter contradict each other: "
                  f"{', '.join(sorted(active_variants))} selects "
                  f"{len(by_variant)} variant(s), --filter "
                  f"{', '.join(sorted(active_filters))} selects {len(by_filter)}, "
                  f"and no run satisfies both.", file=sys.stderr)
            if impossible:
                print(f"       No variant selected by --variant carries the tag(s): "
                      f"{', '.join(impossible)}.", file=sys.stderr)
            else:
                print(f"       Each tag is reachable on its own, so the conflict is "
                      f"across filter dimensions (those are ANDed together).",
                      file=sys.stderr)
        sys.exit(2)

    # Hardware-profile variants are pinned to board="leia" (RIJNDAEL_EXTERNAL
    # needs BOARD_HAS_HW_AES, only set for BOARD=leia): only run them when
    # --board leia was explicitly requested, and vice versa - a non-leia
    # --board can't build them, so exclude rather than error per-run.
    before_board_filter = len(runs)
    runs = [v for v in runs if (v["board"] == "leia") == (args.board == "leia")]
    skipped_board = before_board_filter - len(runs)
    if skipped_board:
        what = "non-Hardware" if args.board == "leia" else "Hardware (leia-only)"
        print(f"  [note]  {skipped_board} {what} variant(s) skipped for --board {args.board}.\n")

    print(f"\n{'=' * 64}")
    print(f"  Board  : {args.board}" + ("" if is_qemu else f"  port={args.port}"))
    print(f"  Runs   : {len(runs)}")
    _mhz = _CLOCK_MHZ.get(args.board)
    if _mhz:
        if is_qemu:
            print(f"  Clock  : fixed ({_mhz[0]} MHz)")
        else:
            print(f"  Clock  : {args.clock} "
                  f"({_mhz[1] if args.clock == 'fast' else _mhz[0]} MHz)")
    print(f"  Timeout: {timeout}s per run")
    if active_filters:
        print(f"  Filter : {', '.join(sorted(active_filters))}")
    if active_variants:
        print(f"  Variant: {', '.join(sorted(active_variants))}")
    print(f"{'=' * 64}")
    print("  Ctrl+C once dumps the results gathered so far; twice in a row stops.\n")

    results = []

    def _dump_now():
        """Print what has been measured so far, in the same per-profile tables as
        the final output. A campaign runs for hours, so being able to look at the
        partial results without stopping it is worth the few lines."""
        print()
        if results:
            print(format_specs_md(results, show_cycles=show_cycles))
            print(f"  [dump] {len(results)}/{len(runs)} run(s) completed so far.\n")
        else:
            print("  [dump] no run has completed yet.\n")

    def _run_one(run):
        if not args.no_compile:
            options = f"{run['options']} {args.extra_options}" if args.extra_options else run["options"]
            if args.sign_breakdown:
                options += " BENCHMARK=1"
            if args.stack_posts:
                # Stale .su/.cgraph from the previous profile would be
                # mis-attributed to this one: make clean does not remove them.
                purge_stack_usage()
            run_make(args.board, run["mqom3_variant"], options, extra_cflags=extra_cflags,
                     firmware_cflags=firmware_cflags,
                     harness_flag=_HARNESS_FLAG[args.harness],
                     make_vars=("GEN_STATIC_STACK_ANALYSIS=1" if args.stack_posts else ""))
        if is_qemu:
            text = run_qemu(args.board, timeout)
        else:
            if not args.no_flash:
                run_flash(args.board)
            reflash_fn = (lambda: run_flash(args.board)) if not args.no_flash else None
            # Scale by category unless the user asked for an explicit timeout.
            run_timeout = timeout if args.timeout else (
                timeout * _TIMEOUT_CAT_FACTOR.get(run["cat"], 1))
            text = capture_uart(ser, timeout=run_timeout, reflash_fn=reflash_fn,
                                verbose=args.verbose)
        parsed = PARSERS[run["parser"]](text)
        if args.stack_posts and not args.no_compile:
            parsed["stack_posts"] = collect_stack_usage()
            # Everything needed is parsed into memory by now, and .cgraph dumps
            # are bulky (~800 kB per profile, dwarfing the .su files). Leaving
            # them would also pile up across a campaign's profiles. A crash
            # before this point leaves them behind, which is harmless: the next
            # run purges before building anyway.
            purge_stack_usage()
        return parsed

    interrupted = False
    global _DUMP_HOOK
    _DUMP_HOOK = _dump_now
    signal.signal(signal.SIGINT, _note_interrupt)
    try:
        if is_qemu:
            for i, run in enumerate(runs, 1):
                print(f"[{i}/{len(runs)}] {run['label']} ({run['scheme']}/{run['tier']}) "
                          f"- {run['mqom3_variant']}")
                try:
                    r = _run_one(run)
                    results.append((run, r))
                    if args.kat and r.get("kat_ok") is False:
                        print(f"  [FAIL] embedded KAT test failed (vector #{r.get('kat_fail_at')} "
                              f"/ {r.get('kat_requested')}) - firmware panicked before "
                              f"running benchmarks.\n")
                    else:
                        kat_suffix = f" KAT={_kat(r)}" if args.kat else ""
                        print(f"  [ok] KeyGen={r.get('keygen_mem')}B Sign={r.get('sign_mem')}B "
                              f"Verify={r.get('verify_mem')}B Correctness={r.get('correctness_ok')}/"
                              f"{r.get('correctness_tot')}{kat_suffix}\n")
                except (RuntimeError, TimeoutError) as exc:
                    if _INTERRUPTED:
                        raise KeyboardInterrupt
                    print(f"  [ERROR] {exc}\n  Skipping this run.\n", file=sys.stderr)
                    results.append((run, {}))
        else:
            print(f"  [serial] opening {args.port} @ {BAUD_RATE} baud (kept open for all runs)")
            try:
                ser_cm = serial.Serial(args.port, BAUD_RATE, timeout=1,
                                       dsrdtr=False, rtscts=False, xonxoff=False)
            except (serial.SerialException, OSError) as exc:
                # Nothing has been built or flashed yet at this point, so fail
                # here with something actionable rather than a bare traceback.
                print(f"\n  [ERROR] cannot open serial port {args.port}: {exc}", file=sys.stderr)
                candidates = sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))
                if candidates:
                    print(f"  Ports currently present: {', '.join(candidates)}\n"
                          f"  Pass the right one with --port, e.g. --port {candidates[0]}.",
                          file=sys.stderr)
                else:
                    print("  No /dev/ttyACM* or /dev/ttyUSB* is present at all: check that the "
                          "board is plugged in\n  and powered, and that its USB serial adapter "
                          "enumerated (dmesg).", file=sys.stderr)
                print("  If the device exists but is refused, check permissions (usually "
                      "membership of the\n  'dialout' or 'plugdev' group), and that no other "
                      "program holds the port.", file=sys.stderr)
                print("  To run without any board, use --board qemu_mps2.", file=sys.stderr)
                sys.exit(1)
            with ser_cm as ser:
                for i, run in enumerate(runs, 1):
                    print(f"[{i}/{len(runs)}] {run['label']} ({run['scheme']}/{run['tier']}) "
                          f"- {run['mqom3_variant']}")
                    try:
                        r = _run_one(run)
                        results.append((run, r))
                        if args.kat and r.get("kat_ok") is False:
                            print(f"  [FAIL] embedded KAT test failed (vector #{r.get('kat_fail_at')} "
                                  f"/ {r.get('kat_requested')}) - firmware panicked before "
                                  f"running benchmarks.\n")
                        else:
                            kat_suffix = f" KAT={_kat(r)}" if args.kat else ""
                            print(f"  [ok] parsed {len(r)} fields{kat_suffix}\n")
                    except (RuntimeError, TimeoutError, serial.SerialException) as exc:
                        if _INTERRUPTED:
                            raise KeyboardInterrupt
                        print(f"  [ERROR] {exc}\n  Skipping this run.\n", file=sys.stderr)
                        results.append((run, {}))
    except KeyboardInterrupt:
        interrupted = True
        print(f"\n  [!] Interrupted by user - {len(results)}/{len(runs)} run(s) completed. "
              f"Showing partial results below.\n", file=sys.stderr)

    # markdown/latex now render the specification table style; the older
    # per-scheme layouts were dropped as they duplicated the same figures.
    FORMATTERS = {"terminal": format_terminal, "markdown": format_specs_md,
                  "latex": format_specs}
    # 'both' expands to markdown + latex, matching bench_table.py's --format.
    # dict.fromkeys() then dedupes '--output both --output latex' while keeping
    # the order the user asked for each format printed in.
    requested = []
    for fmt in (args.outputs or ["terminal"]):
        requested += ["markdown", "latex"] if fmt == "both" else [fmt]
    output_formats = list(dict.fromkeys(requested))

    # Everything goes to stdout: a run is meant to be read in the terminal, and
    # writing files silently next to the tool surprised callers who redirect.
    for fmt in output_formats:
        print("\n" + "=" * 64)
        print(FORMATTERS[fmt](results, show_cycles=show_cycles, show_kat=args.kat,
                              show_mqom2=args.show_mqom2, show_correct=args.show_correctness,
                              show_grinding=show_grinding_stats))

    # Printed after the main tables, not folded into them: both are secondary
    # views with their own caveats (an instrumented build for one, a static
    # ranking for the other), and mixing them into the reference figures is
    # exactly the confusion their headers warn against.
    if args.sign_breakdown:
        print(format_sign_breakdown(results))
    if args.stack_posts:
        print(format_stack_posts(results))

    if interrupted:
        # 128 + SIGINT(2), the standard shell convention for "killed by Ctrl+C" -
        # lets a wrapping script/CI step tell this apart from a normal failure.
        sys.exit(130)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        # Only reachable for a Ctrl+C outside the run loop itself (e.g. during
        # the initial arg parsing or variant filtering, before any subprocess
        # was spawned) - the run loop's own try/except above handles the
        # common case and prints partial results instead of a bare traceback.
        print("\n  [!] Interrupted by user.", file=sys.stderr)
        sys.exit(130)
