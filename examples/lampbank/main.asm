; Lampbank. A standalone 32 KiB monochrome puzzle. No host callbacks.
SECTION "Header", ROM0[$100]
    jp Boot
    ds $134-@, 0
    db "LAMPBANK"
    ds $150-@, 0

SECTION "Game", ROM0[$150]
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
    ld bc, Map-Tiles
    call Copy
    ld de, $9800
    ld bc, Cursor-Map
    call Copy
    ld de, $fe00
    ld bc, 16
    call Copy
    xor a
    ld [Stage], a
    ld [Held], a
    call LoadBoard
    ld a, $e4
    ldh [$ff47], a
    ldh [$ff48], a
    ld a, $93
    ldh [$ff40], a
Frame:
    ldh a, [$ff44]
    cp 144
    jr nc, Frame
.wait
    ldh a, [$ff44]
    cp 144
    jr c, .wait
    call ReadPad
    and a
    jr z, Frame
    bit 5, a
    jr nz, .reset
    bit 7, a
    jr z, .play
    xor a
    ld [Stage], a
.reset
    call LoadBoard
    jr Frame
.play
    bit 4, a
    jr z, .move
    ld a, [Solved]
    and a
    jr nz, .next
    call Toggle
    jr Frame
.next
    ld a, [Stage]
    inc a
    and 3
    ld [Stage], a
    jr .reset
.move
    ; Select one neighbour in the direction table.
    ld hl, Neighbours
    bit 0, a
    jr nz, .look
    ld hl, Neighbours+9
    bit 1, a
    jr nz, .look
    ld hl, Neighbours+18
    bit 2, a
    jr nz, .look
    bit 3, a
    jr z, Frame
    ld hl, Neighbours+27
.look
    ld a, [Selection]
    ld e, a
    ld d, 0
    add hl, de
    ld a, [hl]
    ld [Selection], a
    call Position
    jp Frame

ReadPad:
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
    ld c, a
    ld a, $30
    ldh [$ff00], a
    ld a, [Held]
    cpl
    and c
    ld b, a
    ld a, c
    ld [Held], a
    ld a, b
    ret

Copy:
    ld a, [hli]
    ld [de], a
    inc de
    dec bc
    ld a, b
    or c
    jr nz, Copy
    ret

LoadBoard:
    ld a, 4
    ld [Selection], a
    call Position
    ld a, [Stage]
    add 10
    ld [$9831], a
    ld a, [Stage]
    ld hl, Boards
    call IndexPair
    ld c, [hl]
    inc hl
    ld b, [hl]
    jr Draw

IndexPair:
    add a, a
    ld e, a
    ld d, 0
    add hl, de
    ret

Position:
    ld a, [Selection]
    ld hl, Coords
    call IndexPair
    ld a, [hli]
    ld c, a
    ld b, [hl]
    ld hl, $fe00
    REPT 2
        ld a, b
        ld [hli], a
        ld a, c
        ld [hli], a
        inc hl
        inc hl
        ld a, b
        ld [hli], a
        ld a, c
        add 16
        ld [hli], a
        inc hl
        inc hl
        ld a, b
        add 16
        ld b, a
    ENDR
    ret

Toggle:
    ld a, [Selection]
    ld hl, Switches
    call IndexPair
    ld a, [Lights]
    xor [hl]
    ld c, a
    inc hl
    ld a, [Lights+1]
    xor [hl]
    ld b, a

Draw:
    ld a, c
    ld [Lights], a
    ld a, b
    ld [Lights+1], a
    ; Four cells in the tile map per lamp. Tiles 2..5 off, 6..9 on.
    FOR i, 9
        ld a, 2
        IF i < 8
            bit i, c
        ELSE
            bit 0, b
        ENDC
        jr z, .off{d:i}
        ld a, 6
.off{d:i}
        DEF addr = $9885 + (i / 3)*128 + (i % 3)*4
        ld [addr], a
        inc a
        ld [addr+1], a
        inc a
        ld [addr+32], a
        inc a
        ld [addr+33], a
        PURGE addr
    ENDR

    ; The ninth bit is in B. C must also have all eight bits set.
    ld a, c
    inc a
    jr nz, .playing
    bit 0, b
    jr z, .playing
    ld a, 1
    ld hl, Win
    jr .banner
.playing
    xor a
    ld hl, Hint
.banner
    ld [Solved], a
    ld de, $9a02
    ld bc, 16
    jp Copy

Neighbours:
    db 1,2,0, 4,5,3, 7,8,6
    db 2,0,1, 5,3,4, 8,6,7
    db 6,7,8, 0,1,2, 3,4,5
    db 3,4,5, 6,7,8, 0,1,2
Coords:
    FOR i, 9
        db 44 + (i % 3)*32, 44 + (i / 3)*32
    ENDR
Switches:
    dw $00b,$017,$026, $059,$0ba,$134, $0c8,$1d0,$1a0
Boards:
    dw $1ff ^ $0ba
    dw $1ff ^ $00b ^ $1a0
    dw $1ff ^ $017 ^ $0c8 ^ $134
    dw $1ff ^ $00b ^ $026 ^ $0ba ^ $1d0
Tiles: INCBIN "tiles.bin"
Map: INCBIN "map.bin"
Cursor:
    db 0,0,1,0, 0,0,1,$20, 0,0,1,$40, 0,0,1,$60
Hint: INCBIN "hint.bin"
Win: INCBIN "win.bin"

SECTION "State", WRAM0[$c000]
Selection: db
Held: db
Stage: db
Solved: db
Lights: dw
