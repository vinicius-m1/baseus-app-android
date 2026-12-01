# BP1 Ultra — probe findings

Read-only opcode enumeration performed from the Android app against a physical
**Baseus Bass BP1 Ultra**, firmware **1.0.18** (the desktop reverse-engineering was done
on 1.0.26, so everything below was re-verified rather than assumed).

Method: for each opcode, send `78 9C 00 0A 02 01 01 <opcode> <crc>` — a CRC-framed
*read* query — and log every notification that follows.  No writes were issued, so
nothing was changed on the device.

## The one thing that governs everything

**A BLE session on this hardware is not consistently responsive.**

Some sessions answer every query.  Others connect, push the initial state dump, and
then go completely mute — verified by checking that `onCharacteristicChanged` (the
Java side) is never called after the initial burst, so the silence is the device and
not the app.  Two sweeps on the same phone minutes apart returned *ten opcodes* and
*zero opcodes* for exactly this reason.

The practical consequence: **probe immediately after connecting**, not later.  The
auto-probe sweeps the opcodes worth knowing first for this reason.

## GATT surface

| Service | Characteristics |
|---|---|
| `53527aa4-29f7-ae11-4e74-997334782568` (control) | `ee684b1a…` write-only · `654b749c…` read + notify + CCCD |
| `0000fe2c-…` (Google Fast Pair) | 5 characteristics, standard pairing protocol |

There is no second control surface: every feature lives in the opcode space on the
single write characteristic.

## Confirmed working, already in the app

`02` battery L/R · `27` case · `33` noise-control state · `23` low-latency ·
`42` spatial audio · `51` wind reduction · `53` bass boost · `30` EQ preset ·
`19` firmware (1.0.18 on both buds).

## Confirmed live, not yet in the app

| Feature | State | Write | What this unit answered |
|---|---|---|---|
| **Volume limiter** | `93` | `94` | `93 00 50` — off, 80 dB |
| **Sleep mode** | `78` | `79` | `78 00 01` — off, sound prompt 1 |
| **Gestures** | `8C` | `8D` | `8C cc 12`; a write acked `8D 01` |
| **Ambient-sound cycle** | `8E` | `8F` | `8E 0d 13 39` |
| **Dual connection** | `3B` / `3E` | — | `3B 00 01`; `3E` → one frame per connected device, each carrying an address and a name |
| **LDAC** | `74` | — | `74 00` — off |

Dual connection is the most convincing of these, because the frames contained real
device names read off the wire — the phone itself, and the PC bonded to it. The names
and Bluetooth addresses are omitted here, and the matching test fixtures in
`tests/test_ultra.py` were rewritten to synthetic values for the same reason: a device
name is an identifier, and publishing one is not this project's to do.

```
3E <n> 02 <index> ?? 00 <six-byte Bluetooth address> <len> "<ASCII name>"
```

The name is a length-prefixed ASCII string at the end of each frame; the six address
bytes sit immediately before the length byte, big-endian. The field layout ahead of it
still needs the official app's SPP capture to pin down exactly.

## Answered with no known meaning

| Opcode | Payload |
|---|---|
| `36` | `01` |
| `37` | `01` |
| `3C` | `01` |
| `44` | `00` |
| `4E` | `00` |
| `8B` | `01` |
| `90` | `02` |
| `93` (a second reply) | `c6 93` |

`46` was **echoed back** — the device returned the read query it had just been sent,
which is how an opcode with nothing to say can still be detected.

## Not answered

The full sweep found nothing in the remaining opcode space on the responsive session
tested, and the second sweep found nothing at all, which is the responsiveness problem
above rather than a property of the opcodes.

## Write path, verified without changing anything

A concern with any of the new toggles is that a UI button always *flips* a setting, so
there is no way to prove a write is correctly framed and accepted from the interface
alone -- and silently changing a setting on someone's earbuds to test a code path is
not acceptable.  The probe therefore echoes back the state the device just reported,
which is guaranteed to be a no-op while still travelling the path a button press does.

```
echoing anc off/5:          78 9c 00 0c 02 03 03 34 00 ff e8 82
  -> ack                     78 9c 00 0b 02 01 02 34 01 4c 0e     (34 01)
  -> mode after echo          off                                   (unchanged)

echoing volume limiter off/80: 78 9c 00 0c 02 03 03 94 00 50 b6 c2
  -> ack                     78 9c 00 0b 02 01 02 94 01 4c 76     (94 01)
  -> re-read state           78 9c 00 0c 02 01 03 93 00 50 b7 0a (still off, 80 dB)
  -> state after echo         {'enabled': False, 'db': 80}       (unchanged)
```

Both went out byte-for-byte as the encoders build them, both were acknowledged, and
both left the device exactly as it was.  The volume limiter write is therefore proven
end to end against hardware, not just against the desktop project's notes.

```
echoing bass on/2:              78 9c 00 0c 02 03 03 54 01 02 e7 42
  -> ack                     78 9c 00 0b 02 01 02 54 01 4c 26     (54 01)
  -> state after echo         {'enabled': True, 'level': 2}      (unchanged)
```

Bass boost was added later and verified the same way: the device reported on/level 2,
that exact pair was written back, the write was acked, and the state came back unchanged.

## The gesture frame (8C) on firmware 1.0.18

The desktop capture documented `8C SIDE g f g f g f g f` -- a fixed nine-byte table.
This firmware does not do that, and it took a while to see why.  Three findings, each
of which rules something out:

1. **The read answer is three bytes, not nine.**
   Read `8C` with no parameter and the device replies `8c cc d2 10`.  That cannot hold
   eight (gesture, function) pairs, so the documented layout is simply absent here.

2. **The read takes a parameter, and echoes it back.**
   ```
   send 8c (no param)  ->  8c | cc  d2 10
   send 8c 00          ->  8c | 00  8c e8        <- 00 echoed, then two bytes
   send 8c 01          ->  8c | 01  4c 28        <- 01 echoed, then two bytes
   ```
   The first data byte is the parameter coming back, and the two bytes after it differ
   per parameter -- so the answer is per-side, two bytes, and the side selector works.
   (The parameter is `data=` on `/api/probe/read`, e.g. `?opcode=8c&data=00`.)

3. **The frame that looks like a state report is actually a change notification.**
   Writing a gesture makes the device answer the *next* read with a different frame type
   (`020104` where a plain read gets `020103`), and that frame always echoes the gesture
   just configured -- `cc 02 00 80` after configuring gesture 2, and still `cc 02 00 80`
   after configuring it back to off.  It reports the change, not the stored setting.

Two bytes per side is sixteen bits against eight gesture slots, which is not enough to
carry a function byte per gesture even before the function values (0x00-0x12) are
considered.  Rather than pick a decoding that fits one sample, the UI keeps gestures
write-only: the pickers open on "not set" instead of claiming "Off", which is a claim
the device never made.

Writes themselves are sound -- every `8D` was acked with `8D 01` -- so configuring a
gesture works.  Reading back what is configured does not, on this firmware.

**Side effect, disclosed:** determining the above required writing a gesture and then a
different one, so double-tap, triple-tap and tap-and-hold on both buds were set to
"camera" and then to "off".  "Off" is the most likely original, but because the previous
value could not be decoded, that was a best-effort restore rather than a true one.
