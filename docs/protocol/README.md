<!--
SPDX-FileCopyrightText: 2026 baseus_rebuild contributors
SPDX-License-Identifier: MIT
-->

# Protocol reference

The packet tables in this directory are the reverse-engineered Baseus wire protocol
for the Bass BP1 Ultra and its siblings. They are **not** original work: they come
from the [`baseus-desktop`](https://github.com/elaxptr/baseus-desktop) project, and
are reproduced here under its MIT licence so that this repository stands on its own.

| File | Contents |
|---|---|
| [`framing.md`](framing.md) | the frame envelope: `78 9c` magic, length, kind, CRC-16/MODBUS |
| [`bp1-ultra.md`](bp1-ultra.md) | the BP1 Ultra opcode table — the one this app implements |
| [`bp1-pro-anc.md`](bp1-pro-anc.md) | the BP1 Pro's variant, which uses a different framing |
| [`bowie-mc1.md`](bowie-mc1.md) | a third model, for reference |
| [`captures/`](captures) | raw session captures the tables were derived from |

The upstream repository holds the complete capture set, the Frida scripts that
produced them, and the methodology notes; start at
[`docs/re-methodology.md`](https://github.com/elaxptr/baseus-desktop/tree/main/docs/re-methodology.md)
if you want to reproduce the reverse-engineering rather than use its results.

## What this app adds

Everything in those files describes the protocol as the *official* app uses it. This
repository adds the parts that were found by probing this project's own hardware and
appear nowhere upstream — six features the official app exposes but the desktop client
never implemented, and the localhost Android transport underneath them. Those are
recorded in [`../probe-findings.md`](../probe-findings.md).