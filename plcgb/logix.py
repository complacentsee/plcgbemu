"""Build an offline Logix project. Never connect to a controller."""

from textwrap import indent
from xml.etree import ElementTree as ET

from . import aot, cycle, romcode, timer
from . import buffered as pages
from . import runtime as engine
from .compiler import SCALARS, compile_rom
from .decode import TIMER
from .ir import Expr
from .model import IO, reset_registers
from .target import DEFAULT

PUBLIC = (
    "GbReady",
    "GbDone",
    "GbFault",
    "GbPC",
    "GbBlocks",
    "GbScans",
    "GbFrameUs",
    "GbFaultPC",
)
WORK = ("GbInit", "GbRequest", "GbCount", "GbStart", "GbNext", "GbCursor")
NAME = "PlcGbEmu"


# One standard connected read. Entries 8..103 hold packed address/byte pairs.
VIDEO_END = 104
VIDEO_VERSION = 47001


def record_video(pad, address):
    """Record committed display writes, including those under an indirect bus guard."""
    if address == aot.WORK_ADDRESS:
        return
    if address in ("GbSP", Expr("+", "GbSP", 1)):
        # Stack guards restrict both bytes to work RAM or high RAM.
        return
    if isinstance(address, int):
        if not (
            0x8000 <= address < 0xA000
            or 0xFE00 <= address < 0xFEA0
            or address in (0xFF40, 0xFF42, 0xFF43, 0xFF47, 0xFF48, 0xFF49)
        ):
            return
        condition = ""
    else:
        # Runtime writes can also target LCD registers.
        ranges = (
            f"((({address} >= 32768) AND ({address} < 40960))"
            f" OR (({address} >= 65024) AND ({address} < 65184)))"
        )
        if address == engine.WRITE:
            ranges = (
                f"(({address} = 65344) OR ({address} = 65346) OR ({address} = 65347)"
                f" OR (({address} >= 65351) AND ({address} <= 65353)) OR {ranges})"
            )
        condition = f" AND {ranges}"
    yield f"{pad}IF (GbCursor <= {VIDEO_END}){condition} THEN"
    yield f"{pad}    IF GbCursor < {VIDEO_END} THEN"
    yield f"{pad}        GbVideo[GbCursor] := ({address} * 256) + GbMem[{address}];"
    yield f"{pad}    END_IF;"
    yield f"{pad}    GbCursor := GbCursor + 1;"
    yield f"{pad}END_IF;"


def execute_scan(code, banked, schedule, buffered=False):
    """Run one bounded batch per JSR. Check fault and yield after each block."""
    yield f"WHILE (GbCount < {schedule.blocks_per_scan}) AND (GbYield = 0) AND (GbFault = 0) DO"
    yield "    GbFaultPC := GbPC;"
    for line in dispatch(code, banked, buffered):
        yield "    " + line
    yield "    GbCount := GbCount + 1;"
    yield "END_WHILE;"


def dispatch(code, banked=False, buffered=False):
    record = pages.record if buffered else record_video
    if banked:
        yield "GbDispatch := GbPC;"
        yield "IF GbPC >= 32768 THEN"
        yield "    GbDispatch := -1;"
        yield "ELSIF GbPC >= 16384 THEN"
        yield "    GbDispatch := GbPC + GbOffset;"
        yield "END_IF;"
        yield "CASE GbDispatch OF"
    else:
        yield "CASE GbPC OF"
    for pc, actions in code.items():
        yield f"    {pc}:"
        for action in actions:
            yield from action.st("        ", record, bulk_dma=buffered)
    yield "ELSE"
    yield "    GbFault := 1;"
    yield "END_CASE;"


def reset_lines(banked=False, timed=False, preloaded=False, buffered=False, checksum=0, clocked=False):
    registers = reset_registers(checksum)
    if timed:
        for name in timer.TAGS:
            yield f"{name} := 0;"
    if banked:
        yield "GbOffset := 0;"
    if buffered:
        yield from pages.reset(clocked)
    else:
        yield "GbVideo[0] := 0;"
        yield f"GbVideo[1] := {VIDEO_VERSION};"
        yield "GbVideo[2] := 0;"
        yield f"GbVideo[{VIDEO_END}] := 0;"
    for key in dict.fromkeys((*PUBLIC, *SCALARS, *WORK, "GbCommand")):
        initial = 32768 if preloaded and key == "GbInit" else registers.get(key, 0)
        yield f"{key} := {initial};"


def main(schedule=DEFAULT.schedule, preloaded=False, buffered=False, clocked=False):
    start = pages.start() if buffered else f"""GbVideo[0] := 0;
GbVideo[{VIDEO_END}] := 0;
GbCursor := 8;"""
    prepare = indent("\n".join(pages.publish(clocked)), " " * 16) + "\n" if buffered else ""
    offset = "GbCursor + " if buffered else ""
    changes = "" if buffered else "GbVideo[7] := GbCursor - 8;\n                "
    front = "GbCursor" if buffered else "0"
    io = "\n".join(f"        GbMem[{address}] := {byte};" for address, byte in (IO | cycle.IO if clocked else IO).items())
    clear = f"COP(GbZero[0],GbMem[GbInit],{schedule.init_words});"
    init = clear if preloaded else f"""IF GbInit < 32768 THEN
        COP(GbRom[GbInit],GbMem[GbInit],{schedule.init_words});
    ELSE
        {clear}
    END_IF;"""
    return f"""IF GbReady = 0 THEN
    {init}
    GbInit := GbInit + {schedule.init_words};
    IF GbInit = 65536 THEN
{io}
        GbReady := 1;
    END_IF;
ELSIF GbFault = 0 THEN
    GbNext := GbCommand;
    IF (GbRequest = 0) AND (GbNext = -1) THEN
        JSR(BeginRun,0);
    END_IF;
    IF (GbRequest = 0) AND (GbNext >= 256) AND (GbNext <> GbDone) THEN
{indent(start, " " * 8)}
        GbDone := 0;
        GbRequest := GbNext;
        GbKeys := GbRequest AND 255;
        GbYield := 0;
        GbBlocks := 0;
        GbScans := 0;
        GSV(WallClockTime,,CurrentValue,GbClock[0]);
        GbStart := GbClock[0] AND 16#3FFFFFFF;
    END_IF;
    IF GbRequest <> 0 THEN
        GbCount := 0;
        GbScans := GbScans + 1;
        JSR(ExecuteBlock,0);
        GbBlocks := GbBlocks + GbCount;
        IF GbFault = 0 THEN
            IF GbYield <> 0 THEN
{prepare}                GSV(WallClockTime,,CurrentValue,GbClock[0]);
                GbFrameUs := (GbClock[0] AND 16#3FFFFFFF) - GbStart;
                IF GbFrameUs < 0 THEN
                    GbFrameUs := GbFrameUs + 1073741824;
                END_IF;
                GbFaultPC := 0;
                GbVideo[{offset}3] := GbPC;
                GbVideo[{offset}4] := GbBlocks;
                GbVideo[{offset}5] := GbScans;
                GbVideo[{offset}6] := GbFrameUs;
                {changes}GbDone := GbRequest;
                GbVideo[{offset}{VIDEO_END}] := GbRequest;
                GbVideo[{front}] := GbRequest;
                GbRequest := 0;
            ELSIF GbScans >= {schedule.max_scans} THEN
                GbFault := 5;
            END_IF;
        END_IF;
        IF GbFault <> 0 THEN
            GbVideo[{offset}3] := GbFaultPC;
            GbVideo[{offset}2] := GbFault;
        END_IF;
    END_IF;
END_IF;"""


def tag(parent, name, access="None", length=None, initial=None):
    elem = ET.SubElement(
        parent,
        "Tag",
        Name=name,
        TagType="Base",
        DataType="DINT",
        Radix="Decimal",
        Constant="false",
        ExternalAccess=access,
    )
    if length:
        elem.set("Dimensions", str(length))
        if initial is None:
            return
    data = ET.SubElement(elem, "Data", Format="L5K")
    if initial is None:
        data.text = "0"
        dec = ET.SubElement(elem, "Data", Format="Decorated")
        ET.SubElement(dec, "DataValue", DataType="DINT", Radix="Decimal", Value="0")
    else:
        data.text = "[" + ", ".join(map(str, initial)) + "]"
        dec = ET.SubElement(elem, "Data", Format="Decorated")
        array = ET.SubElement(
            dec, "Array", DataType="DINT", Dimensions=str(length), Radix="Decimal"
        )
        for i, n in enumerate(initial):
            ET.SubElement(array, "Element", Index=f"[{i}]", Value=str(n))


def runtime_scan(schedule, blocks=None, image=None, buffered=False, clocked=False, skip_idle=False, banked=False):
    clock_blocks = ()
    if clocked and blocks:
        clock_blocks, blocks = blocks, None
    record = pages.record if buffered else record_video
    yield "GbBatch := 0;"
    yield f"WHILE (GbBatch < {schedule.blocks_per_scan * engine.BATCH}) AND (GbYield = 0) AND (GbFault = 0) DO"
    pad = "    "
    if blocks:
        # Check the selected block's length. Single instructions always fit.
        yield "    GbSpan := 0;"
        yield "    IF GbHalted = 0 THEN"
        yield "        GbWrite := 0;"
        yield from aot.dispatch(
            blocks, "        ", record, schedule.blocks_per_scan * engine.BATCH,
            rom_aot=image is not None, bulk_dma=buffered,
        )
        yield "    END_IF;"
        yield "    IF GbSpan > 0 THEN"
        yield "        GbBatch := GbBatch + GbSpan;"
        # Ordinary work RAM has no I/O side effects or video records.
        write_pad = "        "
        if image:
            yield "        IF GbWrite <> 0 THEN"
            write_pad += "    "
        yield f"{write_pad}IF (GbWrite AND 57344) = 49152 THEN"
        yield f"{write_pad}    GbMem[GbWrite] := GbData;"
        yield f"{write_pad}ELSE" if image else f"{write_pad}ELSIF GbWrite <> 0 THEN"
        for action in engine.write_bus():
            yield from action.st(write_pad + "    ", record, bulk_dma=buffered)
        yield f"{write_pad}END_IF;"
        if image:
            yield "        END_IF;"
        yield "    ELSE"
        pad += "    "
    if clocked:
        yield f"{pad}IF GbWait = 0 THEN GbFaultPC := GbPC; END_IF;"
    else:
        yield f"{pad}GbFaultPC := GbPC;"
    yield f"{pad}GbBatch := GbBatch + 1;"
    actions = (
        cycle.step(bool(image), skip_idle, banked, clock_blocks)
        if clocked else image.step() if image else engine.step()
    )
    for action in actions:
        yield from action.st(pad, record, bulk_dma=buffered)
    if blocks:
        yield "    END_IF;"
    yield "END_WHILE;"
    # Count partial batches too. Clear the low bits before Logix rounds
    # the division, and charge the counter arithmetic only once per scan.
    size = engine.BATCH
    yield f"GbCount := ((GbBatch + {size - 1}) AND {-size}) / {size};"


def cycle_reset():
    initial = dict.fromkeys(cycle.TAGS, 0) | cycle.RESET
    return [f"{key} := {n};" for key, n in initial.items()] + ["COP(GbZero[0],GbRaster[0],432);"]


def project(
    rom, target=DEFAULT, *, eager_flags=False, runtime=False,
    hot_blocks=0, buttons=b"", rom_aot=False, buffered=False, clocked=False, skip_idle=False,
):
    if skip_idle and not clocked:
        raise ValueError("idle skipping requires clocked execution")
    if rom_aot and not runtime:
        raise ValueError("ROM translation requires runtime mode")
    if clocked and not runtime:
        raise ValueError("clocked execution requires runtime mode")
    if clocked and hot_blocks and not (rom_aot and skip_idle):
        raise ValueError("clocked hot blocks require ROM-AOT and idle skipping")
    if runtime:
        engine.validate(rom, clocked=clocked)
    image = None
    if rom_aot:
        image = cycle.tables(rom, True) if clocked else romcode.compile_image(rom)
    if hot_blocks and not runtime:
        raise ValueError("hot blocks require runtime mode")
    blocks = {}
    if clocked and hot_blocks:
        from . import clockcode

        starts, visits = clockcode.train(rom, target.schedule, buttons, hot_blocks)
        if starts:
            blocks = clockcode.link(rom, starts, image, visits=visits)
    elif hot_blocks:
        blocks = aot.profile(rom, target.schedule, buttons, hot_blocks, rom_aot=rom_aot)
    if runtime:
        code = {}
    else:
        code = compile_rom(rom, eager_flags=eager_flags)
    root = ET.Element(
        "RSLogix5000Content",
        SchemaRevision="1.0",
        SoftwareRevision=target.software_revision,
        TargetName=NAME,
        TargetType="Controller",
        ContainsContext="false",
        ExportOptions="References L5KData DecoratedData",
    )
    sub = ET.SubElement
    plc = sub(
        root,
        "Controller",
        Use="Target",
        Name=NAME,
        ProcessorType=target.processor,
        MajorRev=target.major_revision,
        MinorRev=str(target.minor_revision),
        TimeSlice=str(target.time_slice),
        ShareUnusedTimeSlice="1",
        MatchProjectToController="false",
    )
    for section in ("DataTypes", "Modules", "AddOnInstructionDefinitions"):
        sub(plc, section)
    tags = sub(plc, "Tags")
    tag(tags, "GbCommand", "Read/Write")
    for name in PUBLIC:
        tag(tags, name, "Read Only")
    tag(tags, "GbVideo", "Read Only", 2 * pages.PAGE_WORDS if buffered else VIDEO_END + 1)
    if buffered:
        tag(tags, "GbMaps", "Read Only", 512)
    # Unbanked runtime writes cannot modify the cartridge window. Initialize
    # it once in the project and clear only writable memory on each reset.
    banked = len(rom) == 65536
    preloaded = rom_aot and not banked
    initial = bytes(rom) + bytes(32768) if preloaded else None
    tag(tags, "GbMem", "Read Only", 65536, initial)
    program = sub(
        sub(plc, "Programs"),
        "Program",
        Name="MainProgram",
        MainRoutineName="MainRoutine",
        TestEdits="false",
        Disabled="false",
    )
    local = sub(program, "Tags")
    if buffered:
        if clocked:
            tag(tags, "GbBands", "Read Only", pages.BAND_WORDS)
            for name in pages.BAND_LOCALS:
                tag(local, name)
        for name in pages.LOCALS:
            tag(local, name)
    if clocked:
        if skip_idle:
            tag(local, "GbCover")
            tag(local, "GbEdges")
            tag(local, "GbRetire")
            tag(local, "GbSampleKeys")
            tag(local, "GbStride")
            tag(local, "GbIdleAddr")
            tag(local, "GbOamAddr")
            tag(local, "GbOamEnd")
        tag(tags, "GbRaster", "Read Only", 432)
        for name in cycle.TAGS:
            tag(local, name)
        tables = image or cycle.tables(rom, False)
        if skip_idle:
            tables.update(cycle.coverage_tables())
    else:
        tables = image.tables() if image else {}
    for name, table in tables.items():
        tag(local, name, length=len(table), initial=table)
    if blocks:
        tag(local, "GbSpan")
        if clocked:
            for name in ("GbCode", "GbRoom", "GbPhysical", "GbLastPlan"):
                tag(local, name)
    if runtime:
        for name in engine.TAGS:
            tag(local, name)
    timed = TIMER in code
    if timed:
        for name in timer.TAGS:
            tag(local, name)
    if banked:
        tag(tags, "GbRom", "Read Only", len(rom), rom)
        tag(local, "GbOffset")
        tag(local, "GbDispatch")
    elif not image:
        tag(local, "GbRom", length=len(rom), initial=rom)
    tag(local, "GbClock", length=2)
    tag(local, "GbZero", length=max(target.schedule.init_words, 432 if clocked else 0))
    for name in (*SCALARS, *WORK):
        if name not in PUBLIC:
            tag(local, name)
    routines = sub(program, "Routines")
    # v20 supports the first-scan contact in ladder.
    ladder = sub(sub(routines, "Routine", Name="MainRoutine", Type="RLL"), "RLLContent")
    for i, rung in enumerate(("XIC(S:FS)JSR(BeginRun,0);", "JSR(StepScan,0);")):
        sub(sub(ladder, "Rung", Number=str(i), Type="N"), "Text").text = rung
    sources = [
        (
            "BeginRun",
            list(reset_lines(banked, timed, preloaded=preloaded, buffered=buffered, checksum=rom[0x14D], clocked=clocked))
            + (
                ["GbPhase := 0;", "GbTicks := 0;", "GbJoy := 0;", "GbRam := 0;", "GbTimer := 0;"]
                if runtime else []
            )
            + (cycle_reset() if clocked else [])
            + (["GbSampleKeys := -1;", "GbCover := -1;"] if skip_idle else []),
        ),
        ("StepScan", main(target.schedule, preloaded=preloaded, buffered=buffered, clocked=clocked).splitlines()),
        (
            "ExecuteBlock",
            runtime_scan(target.schedule, blocks, image, buffered, clocked, skip_idle, banked)
            if runtime
            else execute_scan(code, banked, target.schedule, buffered),
        ),
    ]
    if runtime and not clocked:
        tag(local, engine.PORT_OFFSET)
        port = engine.READ_PORT
        sources.append((port.name, (line for action in port.body for line in action.st(""))))
    for name, lines in sources:
        content = sub(sub(routines, "Routine", Name=name, Type="ST"), "STContent")
        for number, line in enumerate(lines):
            sub(content, "Line", Number=str(number)).text = line
    task = sub(
        sub(plc, "Tasks"),
        "Task",
        Name="MainTask",
        Type="CONTINUOUS",
        Priority="10",
        Watchdog="500",
        DisableUpdateOutputs="false",
        InhibitTask="false",
    )
    sub(sub(task, "ScheduledPrograms"), "ScheduledProgram", Name="MainProgram")
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"
