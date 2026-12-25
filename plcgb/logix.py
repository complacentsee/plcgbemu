"""Build an offline Logix project. Never connect to a controller."""

from xml.etree import ElementTree as ET

from .compiler import SCALARS, compile_rom
from .model import IO, RESET
from .target import DEFAULT

PUBLIC = ("GbReady", "GbDone", "GbFault", "GbPC", "GbBlocks", "GbScans", "GbFrameUs", "GbFaultPC")
WORK = ("GbInit", "GbRequest", "GbCount", "GbStart", "GbNext")
NAME = "PlcGbEmu"


def dispatch(code):
    yield "CASE GbPC OF"
    for pc, actions in code.items():
        yield f"    {pc}:"
        for action in actions:
            yield from action.st("        ")
    yield "ELSE"
    yield "    GbFault := 1;"
    yield "END_CASE;"


def reset_lines():
    for key in dict.fromkeys((*PUBLIC, *SCALARS, *WORK, "GbCommand")):
        yield f"{key} := {RESET.get(key, 0)};"


def main(schedule=DEFAULT.schedule):
    io = "\n".join(f"        GbMem[{address}] := {byte};" for address, byte in IO.items())
    return f"""IF GbReady = 0 THEN
    IF GbInit < 32768 THEN
        COP(GbRom[GbInit],GbMem[GbInit],{schedule.init_words});
    ELSE
        COP(GbZero[0],GbMem[GbInit],{schedule.init_words});
    END_IF;
    GbInit := GbInit + {schedule.init_words};
    IF GbInit = 65536 THEN
{io}
        GbReady := 1;
    END_IF;
ELSIF GbFault = 0 THEN
    GbNext := GbCommand;
    IF (GbRequest = 0) AND (GbNext >= 256) AND (GbNext <> GbDone) THEN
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
        WHILE (GbCount < {schedule.blocks_per_scan}) AND (GbYield = 0) AND (GbFault = 0) DO
            GbFaultPC := GbPC;
            JSR(ExecuteBlock,0);
            GbCount := GbCount + 1;
        END_WHILE;
        GbBlocks := GbBlocks + GbCount;
        IF GbFault = 0 THEN
            IF GbYield <> 0 THEN
                GSV(WallClockTime,,CurrentValue,GbClock[0]);
                GbFrameUs := (GbClock[0] AND 16#3FFFFFFF) - GbStart;
                IF GbFrameUs < 0 THEN
                    GbFrameUs := GbFrameUs + 1073741824;
                END_IF;
                GbFaultPC := 0;
                GbDone := GbRequest;
                GbRequest := 0;
            ELSIF GbScans >= {schedule.max_scans} THEN
                GbFault := 5;
            END_IF;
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


def project(rom, target=DEFAULT):
    code = compile_rom(rom)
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
        TimeSlice="20",
        ShareUnusedTimeSlice="1",
        MatchProjectToController="false",
    )
    for section in ("DataTypes", "Modules", "AddOnInstructionDefinitions"):
        sub(plc, section)
    tags = sub(plc, "Tags")
    tag(tags, "GbCommand", "Read/Write")
    for name in PUBLIC:
        tag(tags, name, "Read Only")
    tag(tags, "GbMem", "Read Only", 65536)
    program = sub(
        sub(plc, "Programs"),
        "Program",
        Name="MainProgram",
        MainRoutineName="MainRoutine",
        TestEdits="false",
        Disabled="false",
    )
    local = sub(program, "Tags")
    tag(local, "GbRom", length=len(rom), initial=rom)
    tag(local, "GbClock", length=2)
    tag(local, "GbZero", length=target.schedule.init_words)
    for name in (*SCALARS, *WORK):
        if name not in PUBLIC:
            tag(local, name)
    routines = sub(program, "Routines")
    # v20 supports the first-scan contact in ladder.
    ladder = sub(sub(routines, "Routine", Name="MainRoutine", Type="RLL"), "RLLContent")
    for i, rung in enumerate(("XIC(S:FS)JSR(BeginRun,0);", "JSR(StepScan,0);")):
        sub(sub(ladder, "Rung", Number=str(i), Type="N"), "Text").text = rung
    for name, lines in [
        ("BeginRun", reset_lines()),
        ("StepScan", main(target.schedule).splitlines()),
        ("ExecuteBlock", dispatch(code)),
    ]:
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
