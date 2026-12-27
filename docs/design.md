# Executing a monochrome Game Boy program on Logix

## Question and scope

How many bounded Logix scans does one game update consume, and how much time remains to publish its display? The compatibility checker tests each candidate against the same instruction, memory and frame rules. Rack Zero's frame rate cannot answer this question because cached views skip much of its work.

This design keeps guest registers, control flow, RAM, input processing and graphics memory on the controller. The current preview evaluates the same translated operations in Python. Its display decoder runs on the host. The [CIP validator](../live/main.go) reads real controller memory and compares it with the model. The live viewer uses the same display decoder with a snapshot from the controller.

```mermaid
flowchart TD
    R[32 or 64 KiB ROM] --> D[Decode reachable instructions]
    D --> B[Bounded basic blocks]
    B --> M[Host model]
    B --> L[Logix v20 project]
    R --> P[PyBoy reference]
    M --> V[Compare memory and visible pixels]
    P --> V
    L --> A[Offline ACD round trip]
    A --> C[Studio and isolated L61 execution]
    C --> S[CIP state comparison]
    M --> S
```

## Compilation

1. [Decode](../plcgb/decode.py) follows reachable control flow from address `0x0100`. A call contributes its destination and return site. A conditional jump contributes both possible successors. Unreachable tile and map data stay data.
2. Split at branch targets, transfers and every 12 decoded sites at most. Cap the whole translation at 1,024 sites. Reject unsupported reachable opcodes, overlapping instruction ranges and jumps outside the supported program window. A recognized polling loop counts as one site.
3. [Lower](../plcgb/compiler.py) each instruction into arithmetic, memory accesses and branches. Registers live in DINTs. Writes mask back to 8 or 16 bits. The extra bits keep carries and borrows visible without overflowing the PLC. Division used for shifts discards the low bits first.
4. [Run the operations locally](../plcgb/model.py) or [emit Structured Text](../plcgb/logix.py). A CASE on the guest PC dispatches one bounded block at a time. A guest CALL puts a little-endian return address in high RAM. Guest call depth does not consume Logix subroutine depth.

### Runtime dispatch

The optional [runtime](../plcgb/runtime.py) accepts 32 KiB DMG cartridges with computed control flow. Header types 02 and 03 with one 8 KiB RAM bank use a session-local RAM gate at $0000–$1FFF. Reset clears the bank and closes the gate. It selects the high nibble first, then matches the opcode within that group and reads operands at the guest PC. This bounds the length of the two sequential case searches. LDH reads only need the special port handlers below $FF80. A zero pending write skips bus handling. On MBC1 a write to address zero uses the equivalent RAM gate at address one. It shares arithmetic, flags, shifts and register operations with the static translator. Each CB operation selects an operand, applies one of 32 operations, then writes back unless it was a BIT test. Runtime adds C-indexed LDH, JP HL, INC/DEC SP, ADD SP,e8, LD HL,SP+e8 and LD SP,HL. The instruction count limit on static discovery does not apply. Unseen instructions and illegal targets can still fault during execution. A successful runtime inspection checks the cartridge header only.

A runtime block counts up to eight logical iterations. At the end of each scan the controller rounds the iteration count up to whole blocks using a mask before division. The default schedule allows 128 iterations per scan and 1,024 scans per command. An iteration handles one instruction, one interrupt entry or one checked high RAM DMA routine. The model checks for faults and yields after each iteration. Compare elapsed times across modes, since their block counts measure different work.

The stack must remain in work RAM or high RAM. Both bytes are checked on every push and pop. An initial SP of $FFFF is valid because the first push touches $FFFD and $FFFE. Runtime verifies complete high RAM DMA stubs, including an immediate page load, a conditional high RAM page read or an AF-saving interrupt handler ending in RETI. Writes to ROM, absent cartridge RAM and the unusable area above OAM are ignored. The same display packet format, command protocol and sole writable tag apply in both modes.

A HALT or the taken back edge of an exact `LDH A,[high RAM] / AND A / JR Z` loop publishes a frame. The next command supplies VBlank before the continuation or polling retry. With joypad interrupts enabled, a falling edge on a selected P1 line first dispatches $0060. The following wait consumes the same command’s VBlank. Both rows start selected. The game must enable VBlank and the LCD. There is no interrupt delivery during ordinary instructions. LY advances on reads and STAT reports mode zero. Menu durations, sprite timing and pieces chosen using the divider can differ from hardware. The runtime supports a free-running 4096 Hz TIMA counter with zero reload and timer interrupts masked. Enabling another rate, timer interrupts, nonzero reload or a DIV reset while running faults. Serial and sound registers are latches without link or audio emulation. The static translator remains appropriate for the supported LY polling, banked and timer profiles.

### Runtime divider

A program can sample the [DIV register](https://eldred.fr/pandocs/Timer_and_Divider_Registers.html) at `$FF04` several times between interrupts. The runtime uses the upper byte of a 16-bit clock counter for each read. A write of any value resets the counter at the time of the write. The divider runs even when the programmable timer is disabled.

`GbPhase` is the divider's base at the frame origin. `GbTicks` counts guest clocks since that origin, across PLC scans. A read uses the sum of both plus the offset of the read inside the current instruction or translated section. Translated sections add their fixed cost once at the end. Taken conditional branches add their extra clocks separately. A reset changes the base to cancel the elapsed clocks while preserving frame position. The memory array's DIV byte holds the last interrupt or reset sample. Guest port reads compute the current value.

When a request resumes, the runtime advances to the 70,224-clock boundary and charges 20 clocks for interrupt entry. If execution already exceeded that interval, it delivers one pending interrupt at the elapsed time. This preserves the bounded frame model. Replaying the same button masks at the same updates reproduces the sequence. Host delays and pauses consume no guest clocks.

### Build-time specialization

The optional [translator](../plcgb/aot.py) observes program counters during a local run from reset. It scores consecutive ROM instructions by execution count times length and considers up to the requested number of entries. Even a single frequent instruction can qualify, including a checked call or return. Each translated section spans at most 12 instructions and fits within one scan. The compiler folds immediate operands and constant ROM reads, removes unused temporaries and prunes flag writes overwritten before any possible read. Flags that can reach another section remain live. A tree of PC comparisons leads to short CASE leaves. Register values, input and writable memory remain dynamic.

The profiler counts transitions within each PLC scan. By default, if a candidate overruns the remaining budget, training advances one instruction and checks the next PC. This allows a frequently used continuation to qualify as an entry point. It considers the busiest transitions first and links up to four sections in execution order. A link must occur at least twice, represent at least half the exits from its source and account for at least 90% of entries to its destination. By default each body appears once in the project. A jump into the middle of a chain uses the fallback dispatcher until the next translated entry. This saves controller memory at the cost of some extra dispatches.

Each link checks the actual destination PC and the remaining scan budget. A stack operation can leave the PC pointing at the expected destination even on failure, so the generated code also checks the fault flag after a potentially faulting section. A section that can yield always ends a chain. Deferred writes also end a chain unless the ROM compiler can guard a work RAM write. The span passed to scan accounting includes only the sections that actually ran. The build also combines consecutive increments or decrements of the same register pair into one wrapping operation while charging the original clocks and instruction count.

Control transfers end a section, as do potentially faulting operations and deferred writes. Fixed addresses in work RAM, high RAM, VRAM, OAM and IE can stay inline. Display writes retain their order and the usual full refresh fallback. Ports and mirrored addresses retain their usual bus behavior. The translated path commits indirect writes to work RAM directly. The shared bus handler commits other pending writes before the next instruction. Stack checks, LCD change tracking and interrupt handling still apply. The final instruction supplies the fault PC for a faulting section.

The scan charges the actual number of guest instructions executed. Each selected section checks its own length against the remaining budget. A single instruction always fits. If a longer section would overflow the scan, the normal dispatcher executes one instruction before the next lookup. Interrupt entry, code outside the selected sections and checked high RAM execution also use that dispatcher. The reference model always interprets the original instructions, so it can verify the generated project with new inputs.

### Whole ROM translation

The optional [ROM compiler](../plcgb/romcode.py) considers every byte of a 32 KiB cartridge as a potential instruction start. This covers overlapping entries and destinations that depend on registers, stack data or user input. Building entries for data bytes does not make them reachable. Invalid encodings share a fault body that leaves the PC at the offending address.

The compiler resolves relative branches, recognizes the supported polling loop, specializes CB operations, distinguishes ordinary memory from ports and folds absolute reads of immutable ROM. It assigns a number to each ST body and shares that body across sites with the same operation. Each distinct combination of body and operand gets one plan.

1. `GbEntry` maps a guest PC to its plan. Each DINT packs two 15-bit indices at bit offsets 0 and 16. Division uses masked multiples to avoid Logix rounding.
2. `GbPlan` holds the body number in the upper half of a DINT and the resolved 16-bit operand in the lower half.
3. `ExecuteBlock` uses a balanced tree of comparisons with at most four body numbers per CASE. It executes the selected ST body and commits pending bus writes. Hot sections can still bypass this lookup. Interrupt entry and the guarded high RAM DMA routine use separate paths.

This is a table-driven translation. It removes guest opcode fetch and decoding from the ROM path while retaining runtime dispatch, CPU registers, bus rules and scan limits. The tables cannot represent bank changes or arbitrary code in writable memory. A successful build does not establish that all game modes use supported instructions.

With both `--rom-aot` and `--hot-blocks`, training records how many instructions fit at each entry. For example, when a 12-instruction section usually has nine slots left, the compiler emits the nine-instruction prefix. It keeps one length per entry, choosing the most frequent length. The scan guard still applies when the timing of a later input differs from training.

Up to eight sections can share a dispatch. For a deferred write, only observed work RAM writes count toward the link threshold. The generated ST checks the actual address on every execution. If the address is in $C000–$FDFF and the other link checks pass, it commits the byte before the next section reads memory. Clearing bit 13 maps the echo region to work RAM. On a miss the chain stops and the usual bus path handles the pending write, including display and port side effects.

A direct jump or a scan boundary can land inside a chain. When training sees a multi-instruction section entered at least twice from outside its usual link, the compiler can emit a second copy of that section as a standalone entry. It ranks candidates by those visits times section length and caps the copies at one eighth of the selected section count. A direct entry runs just that section. Entering through the chain still allows all subsequent links. The two paths use the same translated instructions and the same scan limit.

With more than 384 selected sections the ROM dispatcher allows up to five PC labels per CASE instead of four. The compiler first splits the sorted addresses into ranges, then orders labels within each range by observed direct visits. For a standalone copy it subtracts visits through the incoming link. Ties keep the original PC order. These choices affect the lookup cost without changing scan limits or the shared ROM body selector.

The compiler also delays assignments that only matter when a link fails. For example, the next section replaces the fault PC and cumulative instruction count on every path. The earlier values are needed only when the guard stops the chain. The compiler checks which tags the successor overwrites before any read. It can move register computations and carry or half-carry tests onto the exit path if the next section overwrites their results. Later code may read a shared input, but it must leave that input unchanged and must neither read nor write the result. The guard follows the same rule. Deferred instructions keep their original order so a flag test still sees the register value it depends on. Memory accesses stay in order. The compiler also accounts for both scratch registers used by a DMA copy.

With `--rom-aot`, the coverage tool separates `profiled_steps`, `table_steps` and `service_steps`. Services include interrupt entry and high RAM DMA. They count toward the scan budget but are excluded from translated ROM steps. `side_entries` counts extra standalone copies included in `trace_entries`. `side_dispatches` counts direct visits to those copies during the held-out replay.

`--per-update` adds a row per held-out input to the coverage JSON. The first row is numbered `train + 1`. A profiled chain counts as one translated dispatch even when several sections run. Each table step adds one translated dispatch. Services such as interrupt entry are counted separately. The model reports work counts and the schedule determines scans. The number of microseconds per scan depends on the controller and the code path.

### Dispatch and local optimization

`StepScan` starts the block counter and calls `ExecuteBlock` once per active scan. The latter owns the loop around the PC selector. It records the current guest PC before each dispatch and checks the block budget, yield and fault before starting another. Guest CALL and RET still use the checked high RAM stack.

In the non-clocked runtime, a load from an I/O port calls `ReadPort`. Sharing this routine keeps hundreds of copies of the same timer, joypad and LCD checks out of large projects. Ordinary memory reads stay inline. The caller passes the address, the byte already read and the elapsed clocks through the read. For example, two timer reads in one translated section can see different values if the counter advances between them. The clocked runtime handles those reads through its own device scheduler.

A run of `CP n` followed by `RET Z` can share a return path. Every early match produces the same arithmetic flags. On a miss the compiler executes the final comparison with its original return condition, which can also be an unconditional RET. A group still fits within 12 decoded sites. The decoder stops at independently reachable entries, including branch destinations, CALL continuations and switchable bank boundaries. A grouped block can therefore change the block and scan counts in a trace. Regenerate traces when changing compiler versions.

The [local optimizer](../plcgb/optimize.py) tracks constants and register copies within one block. Changing a source invalidates its aliases. At a branch join only facts that hold on both paths survive. A known address can resolve an indirect access at compile time, including the fault path for an invalid address. Unknown addresses retain the runtime checks. The optimizer removes scalar stores overwritten on every path before a read. Memory writes stay in order, and reads always use current memory. High RAM stack writes bypass display logging because their addresses cannot touch the display.

### Guest compatibility

The [instruction encoding](https://github.com/gbdev/pandocs/blob/master/src/CPU_Instruction_Set.md) supplies the operation and operand fields. All eight accumulator operations accept registers, memory at HL and immediate bytes. INC and DEC work on all eight byte operands. Indirect memory operands use the same address guards as loads and stores. The translator never selects rules by a game title, ROM hash or instruction address. The checker reports the first unsupported reachable site or sampled failure. It cannot guarantee that other button sequences will work.

The decoder accepts 234 unprefixed opcodes plus all 256 CB encodings. The latter include rotates, shifts, swap, bit tests, reset and set for all registers and guarded HL operands. Conditional calls share the return-address checks used by ordinary calls. AF, BC, DE and HL can be pushed and popped. Loading SP accepts only high RAM addresses from $FF80 through $FFFE. POP AF ignores the low nibble of F. DAA consumes the subtraction, half-carry and carry bits. The second frame mode supports DI, EI, HALT and RETI under the conditions below.

All eight one-byte RST opcodes call fixed ROM vectors at `$0000`, `$0008`, …, `$0038`. The decoder follows the vector and the one-byte continuation. Each vector can contain a short routine or jump to a longer one. Individual instructions must fit within an eight-byte vector slot. RST uses the same checked high RAM stack as CALL and pushes the logical return address, including when called from a switchable bank. RET resumes in the active bank. Frame boundaries must stay outside the vectors.

The compiler keeps the zero predicate and carry separately. `GbNH` stores subtraction and half-carry at their packed flag positions. If no reachable instruction reads these bits, the compiler removes their redundant calculations. Otherwise it walks each block backwards and drops only writes overwritten before a read. It treats flags as live at block exits, including branches, calls and interrupts. The eager comparison build retains N/H writes in the selected lowering. This optimization changes neither the block budget nor the scan schedule.

The compatibility report distinguishes statically reachable blocks from those entered by the model under a specific input sequence. Full block coverage can still miss branch outcomes, invalid indirect addresses and timing-sensitive behavior.

### Polling frames

The target waits for LCD scanline 144 with `LD A,[LY]`, `CP 144`, then a carry-conditioned jump back to the same load. The compiler accepts absolute or high-memory loads and either JP or JR carry conditions. The comparison must be against 144 and the jump must target the load exactly. It synthesizes the successful comparison at line 144 on entry or line 0 on exit. Leaving VBlank publishes a snapshot. A disabled LCD at either wait faults in this profile.

This removes the cost of busy waiting. It cannot preserve sub-frame effects or interrupt timing. Any other direct LY read is rejected. There is no automatic 59.7 Hz scheduler.

### Interrupt frames

A second mode supports programs that wait in HALT with the LCD on, interrupts enabled and VBlank selected. The decoder follows both the handler at `$0040` and the instruction after HALT. The eight-byte vector can contain a short handler or jump into ordinary cartridge code. Each HALT starts a separate block, so waking cannot repeat earlier instructions. The first visit publishes a snapshot with the PC parked at HALT. The next command supplies one VBlank event, pushes the continuation into high RAM, clears IME and the VBlank request, then enters the handler. RETI restores the PC and enables interrupts.

The VBlank-only profile accepts direct IE reads and writes of 0 or 1, plus writes of zero to IF. It rejects IF polling and mixed HALT and end-of-VBlank polling boundaries. Startup can still poll for entry into VBlank. The only interrupt edge occurs after reaching HALT, so EI's one-instruction delay is implicit. Code that depends on [interrupt timing](https://gbdev.io/pandocs/Interrupts.html), the HALT bug, nested interrupts or events during active execution is outside this profile.

### Timer interrupts

A reachable direct TAC write selects the [timer](https://gbdev.io/pandocs/Timer_and_Divider_Registers.html) profile. It requires a handler at `$0050` and IE = 5 at HALT. Direct TIMA, TMA and TAC writes are supported. Writing DIV requires a stopped timer. Polling timer registers, timer-only wakeups without VBlank, and mid-instruction events are unsupported.

Each request advances a virtual 70,224-clock frame. The scheduler jumps between overflows and VBlank at HALT, retaining fractional timer progress. TAC selects 1,024, 16, 64 or 256 clocks per increment. Overflow reloads TIMA from TMA and dispatches the timer handler through the guest stack. Each return to HALT continues the same request until VBlank. On a tie VBlank goes first and the timer remains pending. Timer handlers consume the regular scan budget. A high interrupt rate can exhaust it.

In the static timer profile, the first wait defines the frame origin. TAC writes restart the modeled phase. Guest instructions and interrupt entry consume no virtual time. Games relying on divider phase, delayed reload, timing races or the exact position of an interrupt within running code need a different timing model.

### Banked cartridges

The [MBC1](https://gbdev.io/pandocs/MBC1.html) profile accepts 64 KiB images with type 1, size 1 and no cartridge RAM. The static compiler accepts writes of 0–3 from fixed-bank code to `$2000–$3FFF`. Values 0 and 1 select bank 1. The decoder checks each fixed-bank transfer into `$4000–$7FFF` in all three possible banks. A missing or unsupported routine in any candidate can reject an image even when the game never selects that bank. Static instructions cannot straddle a bank boundary.

The clocked runtime also supports this layout. A write to `$2000–$3FFF` takes effect on the next access, even when code executes from the switched bank. A zero five-bit bank register selects one before masking to the two connected bank lines. The fixed bank always maps to bank zero. ROM-AOT indexes a physical entry for each byte and uses ordinary byte fetches when an operand could cross either window boundary. Stack reads, data loads and DMA use the same mapping. The high RAM polling shortcut only inspects code in the fixed bank.

The guest PC and return addresses stay logical. The controller adds `GbOffset` only for dispatch and reads in the selected ROM window, including DMA. This avoids a 16 KiB copy per switch. `GbMem` retains the initial lower 32 KiB image. The banked project exposes the complete `GbRom` as read-only for the client's pre-command image comparison. The Python bridge passes `-mbc1` to the Go stream client for these images. Rebuild that client before using banked projects.

### Clocked ROM blocks

With `--runtime --clocked --skip-idle --rom-aot --hot-blocks N`, the compiler profiles reset and the supplied inputs. It scores physical ROM addresses by visit count and block length, giving more weight to starts still reachable after charging the preceding candidate's duration. Training produces only a list of entry addresses. The compiler decodes those bytes again from the cartridge and simplifies the same register and bus operations as the normal clocked interpreter. The PLC computes branches, loads and stores from live state.

A trained block contains up to seven instructions and at most 48 base dots, plus four for a taken conditional jump. A branch, stack operation, bank boundary or store ends the straight-line code. At runtime the PLC can combine these blocks with single instructions from other ROM addresses in a **window of at most 256 dots** (64 instructions). With the LCD off, the limit stays at 128 dots to bound the work per scan during startup and bulk memory operations. One window consumes one scheduler slot.

The trained layout uses one `GbEntry` DINT per physical ROM byte. Omit `--hot-blocks` to keep the original two plan indices per DINT.

| Bits | Meaning |
|---|---|
| 0–14 | Original single-instruction plan for the fallback and immediate operands |
| 15 | Set for a trained block |
| 16–21 | Worst-case dots. Zero stops the loop before the instruction |
| 22–29 | Zero-based block number or ordinary dispatch slot |
| 30 | Set for an ordinary opcode that requires a stack check |

The compiler assigns ordinary dispatch slots in rows of up to 16 instructions. Each row shares the operand width and PC advance. One row also shares the read through HL at dot 8 for 15 load and arithmetic instructions. The compiler checks that each has the same bus operations before sharing them. Instructions that update HL or modify memory retain their own bus handling.

The PLC selects a row using bit 15 and bits 26–29 of the entry. Bits 22–25 then select an instruction or block within that row. Both CASE expressions mask the same entry directly. The trained and ordinary slots can have the same number because their rows differ in bit 15. Build the entry table and executable together whenever the layout changes.

The first training pass counts how often the game runs each block at each physical ROM address. If the game uses the same sequence in several banks, the compiler adds their scores together. Those copies compete for one slot in the block budget. For example, three copies of the same short loop can all use one handler.

The compiler links the selected starts first. It then looks for exact copies of each sequence, including its operands, even in places the training run never reached. The final opcode and its two lookahead bytes must fit in the same 16 KiB bank. An existing selection always wins over a match. Each address keeps its own single-instruction plan for times when the block would run past a device event.

A shared handler advances the program counter from the address that called it. That lets a relative jump return to the right copy of a loop. The compiler keeps blocks ending in `JP NZ` separate because the same absolute target can form a loop at one address and exit at another. Single instructions already use common handlers.

The compiler then replays the same inputs in the offline model with those blocks enabled. It counts a visit only when the PLC would actually select a handler. A single block can absorb several instructions that would otherwise count as separate visits. A rejected stack access, a split fetch or an instruction left for the four-dot scheduler does not count. The active bank determines the physical entry, and every copy contributes to the visit count for the handler it uses.

The second pass sets the search order. Frequently visited rows come first in the outer CASE. Within each row, frequently visited labels come first in the inner CASE. Ties use numeric order.

An instruction near the end of the first row can still take longer to find than the first instruction in the second row. The compiler estimates search work by adding the two positions. It assigns the busiest handlers to the cheapest slots and recalculates the row totals until no exchange lowers the estimate. Ordinary instructions may trade places only with others that share the same setup. Trained blocks can trade places with each other. Even a handler that training never reached can give up a cheap slot. The special HL row stays in place, and a short row never gains extra labels.

The compiler updates bits 22–29 at every affected physical address, even if training visited only one occurrence of an opcode. The fallback plan, worst-case dots, stack guard and bank mapping stay intact. The offline validation tools use the same layout as the generated project when given the same training inputs. The PLC needs no profiling counters during play.

The window limit stays fixed. The guard adds the entry’s worst-case duration to the elapsed time in `GbStride` and requires the sum to stay below `GbRoom`. An entry with only a plan index ends the window. The dispatcher commits the duration after the instruction or block. An untaken jump first deducts four dots, and an untaken conditional call or return deducts twelve. These adjustments happen after timed reads. The controller keeps times in units of 65,536 per dot to match the duration field. It converts elapsed time back to dots for timed bus reads and the final clock update. All quotients are exact on Logix. The largest exclusive limit of 257 dots fits in 16,842,752 units.

Single-byte instructions and trained blocks embed their final plan as a constant. Longer ordinary instructions load their plan and extract the immediate operand they need. On exit the dispatcher restores the opcode, both operand latches, cost and stack flags of the last instruction executed, even if it already looked up a successor.

A trained block can end in an 8-bit register increment or decrement followed by `JR NZ` or `JP NZ` back to its logical entry address. The compiler checks the branch in the selected bank and rejects an earlier write to the counter. The block cannot contain a store before the jump. The PLC can therefore repeat the body without fetching the same entry again. It checks the live counter and reserves space for two full trips before each repetition. Every trip samples its reads at their own dots and charges its elapsed time. Only values overwritten before their next use can be discarded. The final trip always runs the full branch logic, even when the window ends before the loop exits.

Consecutive identical increments or decrements of BC, DE or HL can share one calculation. The PLC wraps the value before the last step so both the 16-bit result and the final unmasked sum agree with individual execution. The original duration still applies.

For example, suppose a game uses an address in HL to load a byte. If HL points to work RAM, the first byte the PLC reads is already the answer. If it points to video RAM, the answer depends on whether the display has locked that region by the time the load takes place. `ExecuteBlock` now checks the address range once, then applies only the rule for that range. This also handles the selected cartridge bank, disabled cartridge RAM, the work RAM mirror, sprite memory and I/O registers. High-page loads keep their shorter path. Stores and the four-dot reference still use the ordinary bus implementation.

When choosing a deadline, the PLC looks at the current LCD mode first. During sprite search, it stops before dot 252. During VBlank, it stops before the end of the line. Drawing and HBlank can reach the next visible line under the conditions below. Mode 0 also covers a disabled LCD and the first dots after restart, so it checks for those cases separately. The timer and maximum window length still limit each group.

During drawing, the only possible source of the LCD status interrupt is a match between LY and LYC. The same holds when a group crosses into HBlank, because the scheduler stops short of that transition whenever the HBlank interrupt is enabled. At these two transitions the PLC refreshes STAT and checks its coincidence and interrupt-enable bits together. It still tracks the previous interrupt level to avoid raising a second request while the line stays high.

A window can span a display transition when the controller can predict its effect on each load and no new interrupt can occur. The PLC computes the dot of each data read from the elapsed instructions and the load’s position inside its block. It applies the same rules to trained and ordinary instructions.

* VRAM locks at dot 80. At dot 84 the PLC finishes the sprite search, enters drawing mode, captures the row and computes the HBlank dot from the sprite penalty. Until the penalty is known, a window starting in sprite search ends strictly before dot 252, the earliest possible HBlank.
* At HBlank, STAT still shows drawing mode and both VRAM and OAM remain locked for that tick. The next tick releases them. An enabled HBlank interrupt stops the window before the transition.
* A window can cross into another visible line only when the mode 2 interrupt is disabled and the next line differs from LYC. LY advances and OAM locks at the boundary. STAT shows mode 2 four dots later. The PLC also checks WY, resets the sprite count, refreshes invalid coverage and visits the elapsed OAM entries. The window ends before dot 80 of the new line.

The ordinary scheduler still handles VBlank entry, LCD-off yields, the initial drawing transition after LCD restart and any transition that could raise an interrupt. The last store uses the resulting device state.

When the timer is enabled, the window lasts at most one period of its selected divider bit. The four periods are 16, 64, 256 and 1,024 dots. A window can include both a rising and a falling edge. To detect the falling edge, the PLC masks the final divider value by the period minus one. If this phase is less than the elapsed dots, the counter wrapped exactly once. The same test at each TIMA load uses only the time through that data tick. This works across a 16-bit divider wrap because every period divides 65,536. When TIMA is 255 the window ends strictly before the falling edge, leaving overflow, reload and interrupt handling to the four-dot scheduler.

A game can put the CPU to sleep with `HALT` while it waits for an interrupt. With trained blocks, the PLC can then process 16 visible rows at once. It starts late in HBlank and ends at the same dot 7,296 dots later. It still records the scroll and palette for every row and remembers if the display reached the window’s starting line (WY). The window’s own row counter stays put.

The PLC first checks that the group ends before VBlank, the window cannot appear and no display interrupt can fire. It counts every falling edge of the timer’s divider bit, including across a divider wrap. If the timer would overflow or a display check fails, the PLC tries one row. If that is also unsafe, it returns to four-dot steps. This lets the game wake up at the same time as in the reference model.

When both the timer and STAT interrupts are disabled, the whole-row shortcut can recognize a stable high-RAM polling loop in late HBlank. A long instruction window can miss that interval on successive lines. Before permitting a quiet line change from a dot earlier than 380, the PLC instead limits the group to before dot 408. This leaves room for a complete 28-dot trip to land in late HBlank. The normal register, memory and interrupt checks still decide whether the next dispatch can take the shortcut.

The PLC reserves the worst-case duration before executing an instruction and charges the actual branch outcome. It checks the destination PC and mapping again on each dispatch. If the next instruction cannot fit, it leaves it for the next dispatch. When the first instruction cannot fit, the original plan handles it. A possible split fetch or a bank-zero alias in the upper window uses the normal logical PC. Pending interrupt entry, deferred interrupt enable, timer reload, DMA and serial activity prevent grouping.

A CB prefix introduces a two-byte operation such as a shift or bit test. The low three bits of the second byte select the operand. For example, `CB 37` swaps the two nibbles of register A in eight dots. A trained block can include that operation directly. At other ROM addresses the entry table now lets the PLC run it with a shared register handler if eight dots fit before the next deadline.

Changing the operand to `CB 36` swaps the nibbles of a byte in memory through HL. Every encoding with selector 6 needs the ordinary bus timing. Those entries have zero duration in the dispatch table. The compiler leaves the final two bytes of each bank on the mapped fetch path, so it never assumes which bank supplies a missing operand. HALT, interrupt control and two-byte SP stores also stay on the ordinary path.

An instruction fetch entirely within high RAM bypasses bank and OAM checks, including during DMA. A fetch with the HALT bug or one crossing a region boundary still goes through the mapped bus.

Only a write to plain work RAM or high RAM can precede another instruction in the same window. A guarded stack transfer requires room for both bytes in ordinary RAM. The PLC updates SP once by two bytes. A pop can read the high byte first because neither address has read side effects. A push keeps the low byte pending like any other final store. The generated ST tests the stack bounds only for a paired transfer. An unsafe pair leaves the window via `EXIT` before checking a preceding store. A pending store is committed before the next admitted instruction. The normal bus always handles the final write, so changes to banking, I/O, OAM or display memory take effect before another fetch. Guest elapsed time and controller scans are measured separately.

### Sprite transfers

In clocked mode, writes to `$FF46` start DMA. The four-dot scheduler handles the startup ticks. With trained windows, the PLC also checks for a live high-RAM countdown during an active transfer in VBlank. It accepts a register decrement followed by a conditional jump back to that decrement (`DEC r`, `JR NZ,-3`). Any of the seven byte registers can be the counter. The controller reads the instructions again on each entry. No ROM address, transfer source, high-RAM address or initial counter is fixed.

Each taken trip costs 16 dots. The PLC subtracts one from the exclusive deadline and rounds down to a multiple of 16. For example, with 32 dots until a timer overflow it can take one trip. With 36 dots it can take two. The counter also limits the number of trips to the initial byte minus one, wrapping a zero to 255. The PLC leaves the final untaken jump to the ordinary decoder.

A trip can end exactly on the last transfer byte, provided it ends before any timer event or scanline boundary. Every trip decrements the register and transfers four bytes. OAM search is inactive and the CPU executes only register operations and high-RAM fetches, so the PLC can copy the bytes in order after computing the loop count. It uses the ordinary bank and echo mapping and invalidates sprite coverage. A changed instruction, a pending interrupt, DMA startup or fewer than four remaining bytes leaves the loop on the regular path.

For buffered display, the PLC copies just the bytes due in the current interval. It can use a single source mapping because DMA starts at a 256-byte page boundary and transfers at most 160 bytes. After resolving any echo address, the controller checks once whether the source page belongs to the switchable ROM bank. It uses fixed-length `COP` instructions, starting with 32 DINTs and finishing with 16, 8 or 4 as needed. For example, 11 taken trips move 44 bytes in three copies of 32, 8 and 4. The unbuffered build still logs individual sprite writes.

In the frame-based runtime, a direct write to `$FF46` copies 160 bytes from the selected page into object RAM. Supported pages are `$00–$9F` and `$C0–$DF`. The model treats the transfer as atomic. The default controller build compares each byte before writing it and logs only changes in the display packet. Unchanged objects cost no packet entries. Transfers with more changes than the packet can hold use the existing full refresh.

The Game Boy has [bus restrictions during OAM DMA](https://gbdev.io/pandocs/OAM_DMA_Transfer.html). For games that install a transfer routine in high RAM, the static translator accepts a CALL to a complete copy of `E0 46 3E 28 3D 20 FD C9` with the source page in A. It verifies these bytes after pushing the return address, on every taken call. The operation models the transfer, final countdown flags and return. It cannot model bus contention or arbitrary executable RAM.

### Memory budget

| Tag | DINTs | Payload | Use |
| --- | ---: | ---: | --- |
| GbRom | 32,768 or 65,536 | 128 or 256 KiB | Immutable cartridge, omitted with `--rom-aot` |
| GbEntry | 16,384 | 64 KiB | ROM entry indices with `--rom-aot` |
| GbPlan | One per distinct plan | 4 bytes per plan | Shared ST body and operand with `--rom-aot` |
| GbMem | 65,536 | 256 KiB | Byte-addressed guest space, one unsigned byte per DINT |
| GbZero | 256 | 1 KiB | Private zero source for the default RAM initialization batch |
| GbClock | 2 | 8 B | Wall-clock sampling |

Without `--rom-aot`, the two large arrays use 384 KiB for ROM-only images or 512 KiB for MBC1 before tag overhead, controller code and runtime allocations. This deliberately trades memory for cheap indexed access. It is an estimate, not a measured controller footprint. The first 256 scans copy the initial ROM window and clear RAM in batches of 256 DINTs. Entering Run always initializes a new session.

With `--rom-aot`, the project initializes the lower half of `GbMem` directly with the cartridge. The guest cannot write this region, and CIP access is read-only. Reset starts clearing at 32,768, so initialization takes 128 scans at the default batch size. The large arrays then use 320 KiB plus the plan table. Images with more than 16,384 distinct plans use more array storage than the original layout. Rebuild and download the complete project when changing cartridges.

The bus permits ROM reads, video RAM, working RAM, object memory and high RAM. Direct accesses also implement selected LCD registers and the active-low joypad. Direct and indirect accesses to echo RAM at `$E000–$FDFF` use the corresponding working RAM bytes at `$C000–$DDFF`. The static profile excludes indirect I/O, other bank controllers, cartridge RAM and self-modifying programs. The [snapshot decoder](../plcgb/display.py) handles the background, scrolling, palettes and [8×8 or 8×16 objects](https://gbdev.io/pandocs/OAM.html), including pixel priority. The window uses its own tile map and starts at (WX − 7, WY). Its raw color controls object priority. When LCDC bit 5 is set, the live client reads WY and WX together and rechecks command ownership before appending the two bytes to the display image. Both PLC packet layouts stay unchanged. Mid-frame window changes remain outside the snapshot model.

## Target profiles

The SM83 decoder and lowering operate on cartridge bytes. Controller details enter at project generation through [Target](../plcgb/target.py). The JSON profile sets the processor catalog number, the Logix software revision and the project minor revision. For example, 20.01 sets major revision 20 and a separate minor revision of 11 emits a 20.11 project. The lab controller ran firmware 20.12. The emitter does not detect or change installed firmware.

The optional `time_slice` field sets the system overhead percentage in the generated controller project. It defaults to 20. The [live L61 profile](../profiles/l61-v20-live.json) uses 50. Both keep `ShareUnusedTimeSlice` enabled. This setting affects the entire controller, so use a dedicated lab device. The viewer does not change it when connecting. The offline model counts guest steps and scans without modeling communication scheduling.

The optional schedule controls three independent limits. Defaults are 16 blocks per scan (range 1–64), 1,024 scans per command (1–65,536) and 256 DINTs per initialization scan (a divisor of 32,768 up to 1,024). The model and trace generator share the block and request limits. Only the controller runs the initialization scans. Smaller blocks-per-scan values can increase latency while reducing work per scan.

The [example profiles](../profiles) exercise project generation across revisions and processors. Each additional controller still needs its own compatibility and timing checks. Changing a profile does not extend the guest instruction set.

## Request and snapshot protocol

The project has one continuous task, no I/O modules and a 500 ms watchdog. Ladder detects the first scan and calls BeginRun. StepScan accepts one outstanding request, then runs up to 16 blocks per scan. A request may span multiple scans. The scheduler stops at the frame boundary or a fault. A 1,024-scan request limit bounds programs that never yield. Neither bound proves a safe worst-case scan time.

Only `GbCommand` is externally writable. The remaining exposed tags are read-only. The client must be the sole writer.

1. Wait for `GbReady = 1` and check `GbFault = 0`. For a new session send command 256 with all buttons released to initialize the guest.
2. Pack a positive 23-bit sequence number in bits 8–30. Bits 0–7 select Right, Left, Up, Down, A, B, Select and Start. A set bit denotes a pressed button. Example commands 513 and 768 press Right for one update and release it.
3. The PLC latches the command, clears `GbDone`, executes and echoes the complete command in `GbDone` on success. A duplicate completed command does nothing. Wait for completion or a fault before issuing another. No queue exists.
4. Once the echo matches, read `GbMem` ranges and telemetry, then recheck `GbDone`. Discard a torn or stale snapshot. Never overlap writes with reads. After a timeout inspect the fault and request state before attempting recovery.

| Readback | Interpretation |
| --- | --- |
| GbBlocks, GbScans | Blocks and continuous task scans used by this request |
| GbFrameUs | Elapsed microseconds from command acceptance to yield, including intervening scans. Counter wraps every 2³⁰ µs |
| GbPC | Next block address |
| GbFaultPC | Last dispatched block on a fault |
| GbFault | 0 healthy, 1 unknown PC, 2 indirect memory violation, 3 unsupported LCD wait, 4 stack bounds, 5 request budget exhausted, 6 unsupported interrupt state, 7 unsupported DMA page or HRAM routine, 8 unsupported bank switch, 9 DIV reset during timer operation |

Faults latch until the next Run initialization. A failed block can partially update guest state. Never publish a faulted snapshot.

## Live display

The compiler instruments guest memory stores in the generated ST. A completed write to video RAM, object RAM or one of the six supported LCD registers appends a packed address and value. Indirect writes are recorded inside the memory guard. The display cache follows write order, including repeated writes to one address. No cartridge-specific memory layout or code address is required.

`GbVideo` is a read-only array of 105 DINTs (420 bytes). One standard connected read carries a complete packet.

| Index | Value |
| --- | --- |
| 0, 104 | Matching copies of the completed command |
| 1 | Protocol version 47001 |
| 2, 3 | Guest fault and fault PC, or zero and next PC on success |
| 4–6 | Blocks, scans and PLC frame time in microseconds |
| 7 | Number of writes, with 97 indicating overflow |
| 8–103 | Up to 96 writes encoded as address × 256 + byte |

The scheduler clears both markers before execution and publishes the first marker last. The client checks for another writer before advancing, polls until both markers match the requested command and discards invalid packets. Only one client may control a PLC. The markers detect stale reads and cannot arbitrate simultaneous writers.

On attachment, startup, reset or overflow, the client reads all 8,358 display bytes from `GbMem` and rechecks the command and fault state. The Go bridge sends this display memory to the Python renderer over local pipes. The browser receives only the 160 × 144 shade indices and telemetry. Matching background bytes, palette, scrolling and LCD settings allow reuse of the previous background. A changed map can reuse decoded rows keyed by each tile's full 16-byte pattern. The renderer selects up to ten objects per line in OAM order before applying X priority. The browser can reuse its loopback HTTP connection between updates. Each input still needs its own command check.

The viewer accepts one local request at a time. A step or reset must carry the last displayed command in `If-Match`. Loading the page only requests the current snapshot. During a pause, the bridge reads the command once per second without advancing the game. Reset sends `-1` to the idle scheduler, waits for RAM initialization and sends 256. Reset does not clear a latched guest fault.

### Fast CIP mode

The optional `--fast-cip` path uses the same project, command encoding, timeout and video packet. It assumes one exclusive writer. The browser still supplies the expected command with each step.

- The Go client calls `ReadMulti` on the gologix client to send a CIP Multiple Service Packet (`0x0A`) containing two Read Tag services (`0x4C`). It reads all 105 DINTs starting at `GbVideo[0]` and then the single DINT `GbCommand`. Both frame markers must match before the picture is accepted. A command mismatch or service error stops the viewer. A combined read counts as one CIP call in the monitor.
- For the next step only, a command sample less than 5 ms old at the bridge can replace the separate pre-write read. Reset, full refresh, an expired sample or a missing sample always require a fresh read. This is a latency tradeoff. A different writer could intervene after the sample and before the next write. The check is not an atomic lock. When paused the bridge still checks ownership on the one-second timer.
- The first video read starts up to 5 ms before predicted completion, with at most 31 ms of waiting after a write. The prediction uses the shorter of the last two PLC times. If the actual time is within 2 ms of the prediction and the wait was below the cap, a retry moves the next read 0.5 ms later. A first-read hit moves it 75 µs earlier. The lead stays between zero and 5 ms. This lets the client overlap the read with PLC execution while reducing retries on low-latency links. A full transfer or invalid execution time clears the history. After ten missed polls the retry interval increases to 15 ms to reduce traffic during long transitions.
- Bulk transfers use up to four standard connections. The primary and up to three temporary readers take non-overlapping chunks of up to 110 DINTs. If an extra connection cannot open, the available readers finish the queue. A failed read or invalid byte fails the transfer. All workers finish and release their connections before the idle checks and the next write. The viewer verifies every cartridge byte and refreshes the complete display on overflow as usual.

### Registered video table

`--data-table` uses the fast client's adaptive timing, command guard and bulk readers. It selects the registered table for video polls even if `--fast-cip` is also specified. The default client and the Multiple Service Packet path remain available.

After verifying the project and cartridge, the Go client creates one temporary gologix data table (CIP class `0xB2`). It calls `DataTableAddTag` twice, registering all of `GbVideo` as a single 420-byte array and `GbCommand` as a 4-byte DINT. Registering the array together avoids expanding it to 105 entries. Setup also compares all video words with a plain read while idle, before the first write.

Each `DataTableReadBuffer` request names the instance. The response has two batch IDs of two bytes each and 424 bytes of data. The client checks the length, IDs, command, packet version, guest fault and frame markers. A stale frame still requires a retry. A format or service error stops the stream. The client requests deletion on stream exit, including after partial registration. Use Ctrl+C in the Python viewer for orderly shutdown.

This table holds references to the existing change packet. The PLC still records display writes. The ordinary startup, reset and overflow reads of `GbMem` are unchanged. No new controller tags or application logic are required.

### Buffered display pages

Use `--buffered` on both `build` and `live`. The compiler replaces the write log with protocol 47002 for frame-based execution or 47003 for clocked execution. The PLC still owns all guest state. The frame-based runtime uses one bounded `COP` of 160 DINTs for DMA after the usual bus checks. The clocked runtime charges one byte per machine cycle after startup and can batch the corresponding copies during a VBlank wait loop. Ordinary stores only need to track writes to tile graphics and the two background maps. Each region uses its last writing command as its revision. Revisions persist across clean updates and are cleared on reset.

The PLC selects one half of `GbVideo[210]` with bit 8 of the command. It clears the two publication markers before executing and sets the leading marker last. All offsets below are DINTs relative to the start of that page.

| Offset | Contents |
| --- | --- |
| 0, 104 | Matching completed command |
| 1–6 | Version, guest fault, PC, blocks, scans and PLC time including packing |
| 7–9 | Tile graphics revision and both map revisions |
| 10–49 | 160 sprite attribute bytes, four per DINT, least significant byte first |
| 50–55 | LCD control, scroll Y, scroll X and three palettes |
| 56–79, 80–103 | First 96 bytes of each background map |

The primary CIP connection writes commands and cycles between two registered page tables. Each poll includes the command guard. The PLC packs each 1,024-byte map into its half of `GbMaps[512]` on first publication and after a write. For each changed map, two additional readers fetch the remaining 232 DINTs in parallel. Each has a registered 116-DINT range per map and checks `GbDone` in the same reply. The client verifies all six tables against ordinary reads before sending input. It services idle connections during polling and releases all tables on shutdown.

On attach, reset or a tile revision change the bridge reads all 6,144 tile bytes. It checks ownership, completion and faults again after any additional reads. The maps are shared, so the bridge finishes those reads before issuing the next command. Only the poll and reader maintenance overlap guest execution. There is no speculative input. A typical steady update needs a command write and one successful page poll. Retries, keepalives, resets and refreshes add requests.

### Clocked raster transfer

With `--clocked --buffered`, the PLC groups adjacent scanlines from the completed `GbRaster` before publishing the page. Reading the finished raster preserves unchanged rows when the LCD stops partway through a frame. This pass never writes guest state. Its cost is included in `GbFrameUs`.

The bridge reads the 37 DINTs of `GbBands` together with `GbFault`, `GbReady`, `GbCommand` and `GbDone` in one CIP Multiple Service Packet after any tile and map reads. Both command markers must match the completed command. Each band includes its first row and extends up to the next band or the end of the display.

| DINT offset | Contents |
| --- | --- |
| 0, 36 | Completed command, with the first marker set last |
| 1 | Number of bands, 1–8, or zero for a full raster read |
| 2–3 | Final WY and WX register values |
| 4–35 | Up to eight records of four DINTs each |

A record contains the starting scanline and that row’s three original raster words. The first word holds LCD control and scroll, the second holds the three palettes and the third describes the window. A hidden window stays zero. For a visible window the bridge adds 256 to the third word per scanline to advance the window row while preserving its X position. The first band starts at row zero. Invalid markers, row ranges, register values or guards stop the stream.

If the PLC encounters a ninth band, it publishes a count of zero. The bridge then reads all 432 raster words. Each map reader takes two consecutive 108-DINT chunks, with the two connections running in parallel. The bridge joins both readers and checks the four guard tags again. Earlier clocked 47002 projects still use this full transfer on every update. Rebuild the bridge when deploying a 47003 project. The bridge checks both pages during registration and rejects a later version change.

For these sessions the first poll delay is the greater of the normal adaptive delay and 75% of the shorter of the last two PLC times, capped at 300 ms. A full refresh clears the prediction. The PLC still receives one input per update, and the bridge waits for both publication markers and the final guard before releasing the picture.

The bridge reconstructs all 8,358 display bytes, including the inactive map. The monitor counts changed bytes in the maps, sprites and registers between snapshots. A full refresh is labeled separately. The Python renderer reuses the previous image only when the entire encoded display matches exactly. Each response still carries fresh timing and input telemetry.

## Controller test procedure

1. Use a disposable emulated L61 with v20 firmware and no physical I/O. Confirm the generated project opens, arrays have the expected sizes and all routines verify. Check the task watchdog and confirm controller fault counts remain unchanged.
2. Start with Pulse. The first request should read `GbMem[65025] = 84` (object X) and `GbMem[49152] = 0` (heartbeat). After command 513 expect 85 and 1. After 768 expect 85 and 2. Repeat 768 and verify the counter holds.
3. Repeat the fixed input trace against the external cartridge. Compare video RAM, working RAM, OAM, display registers and decoded pixels before timing. Keep transfer and draw latency separate.
4. Record idle and active controller memory, the median and p95 of `GbFrameUs`, maximum task scan, faults and delivered frames per second. Establish a baseline before changing block size or dispatch. A stable 30 Hz viewer needs an end-to-end budget of roughly 33 ms per displayed frame.
5. Only after controller validation, consider a dedicated physical lab test. Compare full snapshots with updates containing changed tiles, object rows and palette registers. A full 2-bit 160×144 display is 5,760 bytes. Avoid streaming the DINT memory image every frame.

### Reference material

[Pan Docs rendering](https://gbdev.io/pandocs/Rendering.html), [memory map](https://gbdev.io/pandocs/Memory_Map.html), [tile encoding](https://gbdev.io/pandocs/Tile_Data.html) and [joypad](https://gbdev.io/pandocs/Joypad_Input.html) describe the underlying hardware. The prototype models only the subset above.
