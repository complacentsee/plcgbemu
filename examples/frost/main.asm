; Frost Relay. Each room occupies one page of collision data and one of graphics.
; Position is $yx, with a one-cell border of walls. Objects are one-hot bits.
DEF ICE EQU 0
DEF OPEN_GATE EQU 16
DEF ROBOT EQU 20
DEF ZERO EQU 26
DEF WALL EQU $ff
DEF DOCK EQU 8
DEF FIRST EQU $20
DEF LAST EQU $25

SECTION "State", WRAM0[$c000]
Page: ds 1
Position: ds 1
Cores: ds 1
Moves: ds 1
Direction: ds 1
Remaining: ds 1
Cleared: ds 1
Row: ds 1
Held: ds 1
ShipX: ds 1
ShipY: ds 1
DX: ds 1
DY: ds 1
Target: ds 1
Source: ds 1

SECTION "Read room byte", ROM0[$28]
    ld l, a
    ld a, [Page]
    ld h, a
    ld a, [hl]
    ret

SECTION "VBlank", ROM0[$40]
    call Tick
    reti

SECTION "Header", ROM0[$100]
    jp Boot
    ds $134-@, 0
    db "FROST RELAY"
    ds $150-@, 0

SECTION "Program", ROM0[$150]
Boot:
    di
    ld sp, $fffe
.wait
    ldh a, [$ff44]
    cp 144
    jr c, .wait
    xor a
    ldh [$ff40], a
    ld hl, Tiles
    ld de, $8000
    ld bc, Screen-Tiles
    call Copy
    ld de, $9800
    ld bc, Sprites-Screen
    call Copy
    ld de, $fe00
    ld bc, 16
    call Copy
    xor a
    ld [Held], a
    ld a, FIRST
    ld [Page], a
    call Init
    call Spawn
    ld a, $e4
    ldh [$ff47], a
    ldh [$ff48], a
    xor a
    ldh [$ff0f], a
    inc a
    ld [$ffff], a
    ld a, $93
    ldh [$ff40], a
    ei
    nop
.loop
    halt
    jr .loop

Copy:
    ld a, [hli]
    ld [de], a
    inc de
    dec bc
    ld a, b
    or c
    jr nz, Copy
    ret

Init:
    xor a
    ld [Direction], a
    ld [Remaining], a
    ld [Cores], a
    ld [Moves], a
    ld [Cleared], a
    ld [Source], a
    ld [Row], a
    ret

Spawn:
    ld a, $80
    rst $28
    ld [Position], a
    ld b, a
    swap a
    and $f0
    ld [ShipX], a
    ld a, b
    and $f0
    add 24
    ld [ShipY], a
    jp Render

; Rising edges only. Holding a key cannot run through a clear screen.
Pad:
    ld a, $20
    ldh [$ff00], a
    ldh a, [$ff00]
    ldh a, [$ff00]
    cpl
    and 15
    ld b, a
    ld a, $10
    ldh [$ff00], a
    ldh a, [$ff00]
    ldh a, [$ff00]
    cpl
    and 15
    swap a
    or b
    ld b, a
    ld a, $30
    ldh [$ff00], a
    ld a, [Held]
    cpl
    and b
    ld c, a
    ld a, b
    ld [Held], a
    ld a, c
    ret

Tick:
    ld a, [Row]
    and a
    jp nz, PaintRow
    call Pad
    bit 7, a
    jr nz, .restart
    bit 5, a
    jr nz, Reload
    ld b, a
    ld a, [Cleared]
    and a
    jr z, .play
    bit 4, b
    ret z
    ld a, [Page]
    inc a
    cp LAST+1
    jr c, .change
.restart
    ld a, FIRST
.change
    ld [Page], a
    jr Reload
.play
    ld a, [Remaining]
    and a
    jp nz, Glide
    ld a, b
    and 15
    ret z
    ld b, a
    ld a, 1
    ld de, $0400
    bit 0, b
    jr nz, .choose
    ld a, -1
    ld de, $fc00
    bit 1, b
    jr nz, .choose
    ld a, -16
    ld de, $00fc
    bit 2, b
    jr nz, .choose
    ld a, 16
    ld de, $0004
.choose
    ld [Direction], a
    ld a, d
    ld [DX], a
    ld a, e
    ld [DY], a
    call NextCell
    ret z
    ; Count legal slides in packed BCD. Saturate at 99.
    ld a, [Moves]
    cp $99
    jp z, Glide
    add 1
    daa
    ld [Moves], a
    ld b, a
    and 15
    add ZERO
    ld [$9a08], a
    ld a, b
    swap a
    and 15
    add ZERO
    ld [$9a07], a
    jp Glide

Reload:
    call Init
    ld a, 1
    ld [Row], a
    xor a
    ld [$fe00], a
    ld [$fe04], a
    ld [$fe08], a
    ld [$fe0c], a
    ld a, [Page]
    sub FIRST
    add ZERO+1
    ld [$9830], a
    ld hl, Labels
    jp Message

; One tile row per blank keeps transitions within the LCD write interval.
PaintRow:
    ld b, a
    add 2
    ld hl, $9801
    ld de, 32
.line
    add hl, de
    dec a
    jr nz, .line
    ld d, h
    ld e, l
    ld a, [Page]
    add HIGH(Pictures)-FIRST
    ld h, a
    ld a, [Source]
    ld l, a
    call CopyLine
    ld a, l
    ld [Source], a
    ld a, [Row]
    inc a
    cp 13
    jr z, .done
    ld [Row], a
    ret
.done
    xor a
    ld [Row], a
    jp Spawn

Message:
    ld de, $9a01
CopyLine:
    ld c, 18
.loop
    ld a, [hli]
    ld [de], a
    inc de
    dec c
    jr nz, .loop
    ret

; Return Z when blocked. The dock is solid until all three cores are lit.
NextCell:
    ld a, [Direction]
    ld b, a
    ld a, [Position]
    add b
    ld [Target], a
    rst $28
    cp WALL
    ret z
    cp DOCK
    jr nz, .ok
    ld a, [Cores]
    cp 7
    jr z, .ok
    xor a
    ret
.ok
    ld a, 4
    ld [Remaining], a
    and a
    ret

Glide:
    ld a, [DX]
    ld b, a
    ld a, [ShipX]
    add b
    ld [ShipX], a
    ld a, [DY]
    ld b, a
    ld a, [ShipY]
    add b
    ld [ShipY], a
    call Render
    ld hl, Remaining
    dec [hl]
    ret nz
    ld a, [Target]
    ld [Position], a
    rst $28
    cp DOCK
    jr z, Finish
    and a
    jr z, NextCell
    ld b, a
    ld a, [Cores]
    or b
    ld [Cores], a
    ld a, [Position]
    ld b, ICE
    call Replace
    ld a, [Cores]
    cp 7
    jr nz, NextCell
    ld a, $81
    rst $28
    ld b, OPEN_GATE
    call Replace
    jp NextCell

Finish:
    ld a, 1
    ld [Cleared], a
    ld hl, Labels+18
    ld a, [Page]
    cp LAST
    jp nz, Message
    ld hl, Labels+36
    jp Message

; A = packed position. Tile address = $981f + 64*y + 2*x.
Replace:
    ld c, a
    and $f0
    ld l, a
    ld h, 0
    add hl, hl
    add hl, hl
    ld a, c
    and 15
    add a
    add $1f
    ld e, a
    ld d, $98
    add hl, de
    ld a, b
    ld [hli], a
    inc a
    ld [hl], a
    ld de, 31
    add hl, de
    inc a
    ld [hli], a
    inc a
    ld [hl], a
    ret

Render:
    ld a, [ShipX]
    ld [$fe01], a
    ld [$fe09], a
    add 8
    ld [$fe05], a
    ld [$fe0d], a
    ld a, [ShipY]
    ld [$fe00], a
    ld [$fe04], a
    add 8
    ld [$fe08], a
    ld [$fe0c], a
    ret

Tiles: INCBIN "tiles.bin"
Screen: INCBIN "screen.bin"
Sprites:
    FOR i, 4
        db 0, 0, ROBOT+i, 0
    ENDR
Labels: INCBIN "labels.bin"
SECTION "Collision pages", ROM0[$2000]
    INCBIN "cells.bin"
SECTION "Background pages", ROM0[$3000]
Pictures: INCBIN "maps.bin"
