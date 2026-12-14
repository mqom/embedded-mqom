/* Linker script for QEMU's mps2-an386 machine (Cortex-M4 MPS2/AN386 FPGA
 * image). This is a QEMU-only emulation target, not real hardware: memory
 * sizes below are QEMU's actual backing (verified via the monitor's
 * "info mtree"), not an attempt to match any physical MPS2 board, and are
 * intentionally generous compared to the real F407/L4R5 boards so that
 * memory-hungry parameter sets/flags don't need special-casing to fit.
 *
 * rom (mps.ssram1)  : 0x00000000, 4 MiB - code/rodata
 * ram (mps.ssram23) : 0x20000000, 4 MiB - data/bss/stack
 */
EXTERN(vector_table)
ENTRY(reset_handler)
MEMORY
{
 rom (rx) : ORIGIN = 0x00000000, LENGTH = 4M
 ram (rwx) : ORIGIN = 0x20000000, LENGTH = 4M
}
SECTIONS
{
 .text : {
  *(.vectors)
  . = ALIGN(448);
  *(.text*)
  . = ALIGN(4);
  *(.rodata*)
  . = ALIGN(4);
  *(.eh_frame)
 } >rom
 .preinit_array : {
  . = ALIGN(4);
  __preinit_array_start = .;
  KEEP (*(.preinit_array))
  __preinit_array_end = .;
 } >rom
 .init_array : {
  . = ALIGN(4);
  __init_array_start = .;
  KEEP (*(SORT(.init_array.*)))
  KEEP (*(.init_array))
  __init_array_end = .;
 } >rom
 .fini_array : {
  . = ALIGN(4);
  __fini_array_start = .;
  KEEP (*(.fini_array))
  KEEP (*(SORT(.fini_array.*)))
  __fini_array_end = .;
 } >rom
 .ARM.extab : {
  *(.ARM.extab*)
 } >rom
 .ARM.exidx : {
  __exidx_start = .;
  *(.ARM.exidx*)
  __exidx_end = .;
 } >rom
 . = ALIGN(4);
 _etext = .;
 .data : {
  _data = .;
  *(.data*)
  . = ALIGN(4);
   _edata = .;
 } >ram AT >rom
 .embedded_sram_tables : {
   _data_sram_tables = .;
   *(.embedded_sram_tables)
   . = ALIGN(4);
   _edata_sram_tables = .;
 } >ram AT >rom
 _data_loadaddr = LOADADDR(.data);
 _data_loadaddr_sram_tables = LOADADDR(.embedded_sram_tables);

 .bss : {
  _bss = .;
  *(.bss*)
  *(COMMON)
  . = ALIGN(4);
  _ebss = .;
 } >ram
 end = .;
 . = ALIGN(4);
}
PROVIDE(_stack = ORIGIN(ram) + LENGTH(ram));
PROVIDE(_embedded_sram_size = SIZEOF(.embedded_sram_tables));
