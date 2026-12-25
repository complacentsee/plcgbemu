; Both sprites use OAM coordinates, so their origin offsets cancel.
; Paddle is 8 x 3. The ball occupies the top left 6 x 6 of its tile.
CheckPaddle:
    ld a, [wBallMomentumY]
    cp 1
    jp nz, Main

    ; Catch from the first contact until the ball passes the top face.
    ld a, [STARTOF(OAM) + 4]
    ld b, a
    ld a, [STARTOF(OAM)]
    sub b
    cp 7
    jp nc, CheckMiss

    ; Intersect when -5 <= ballX - paddleX <= 7. The translated
    ; unsigned interval is 0..12, including a one-pixel edge hit.
    ld a, [STARTOF(OAM) + 1]
    ld b, a
    ld a, [STARTOF(OAM) + 5]
    add 5
    sub b
    cp 13
    jp nc, Main

    ld a, [STARTOF(OAM)]
    sub 6
    ld [STARTOF(OAM) + 4], a
    ld a, -1
    ld [wBallMomentumY], a
    jp Main

CheckMiss:
    ; Once the ball is below the paddle, serve again. Keep the bricks.
    ld a, [STARTOF(OAM)]
    add 3
    cp b
    jp nc, Main
    ld a, 32 + 8
    ld [STARTOF(OAM) + 5], a
    ld a, 100 + 16
    ld [STARTOF(OAM) + 4], a
    ld a, 1
    ld [wBallMomentumX], a
    ld a, -1
    ld [wBallMomentumY], a
    jp Main
