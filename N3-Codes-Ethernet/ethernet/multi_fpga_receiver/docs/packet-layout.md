# Multi-FPGA UDP Packet Layout (Protocol Version 1)

Every UDP datagram has this fixed 26-byte header followed by payload. All multibyte fields use big-endian (network byte order). The IPv4/UDP headers are built by the FPGA's network stack and are not included below.

| Offset | Bytes | Type | Field | Purpose |
|---:|---:|---|---|---|
| 0 | 4 | `uint32` | `magic` | `0x46504741`, ASCII `FPGA`; rejects unrelated traffic. |
| 4 | 1 | `uint8` | `version` | `1`. |
| 5 | 1 | `uint8` | `fpga_id` | Board identity, must be 1 through 12. |
| 6 | 1 | `uint8` | `packet_type` | `1` = big-endian `uint16` samples; `2` = N3 28-byte records; `3` = heartbeat (below). |
| 7 | 1 | `uint8` | `flags` | Reserved; transmit zero in version 1. |
| 8 | 4 | `uint32` | `sequence_number` | Data packets: increment once for every attempted data packet, wrapping from `0xffffffff` to zero. Heartbeats: the sequence the *next* data packet will use (not consumed). |
| 12 | 8 | `uint64` | `timestamp` | FPGA clock counter, with its timebase defined by the FPGA design. |
| 20 | 2 | `uint16` | `payload_length` | Payload byte count, 0 through 65,481. |
| 22 | 4 | `uint32` | `crc32` | CRC-32/IEEE over bytes 0–21 followed by all payload bytes. |
| 26 | N | `uint8[N]` | `payload` | Application data. For type 1: `N/2` samples, each `uint16` big-endian. |

The receiver validates magic, version, ID, exact length, and CRC before routing. It routes by the in-band FPGA ID, while treating source IP as a separately logged cross-check. This intentionally supports local simulations where all senders have `127.0.0.1`.

## Heartbeat packets (type 3)

Gap detection alone cannot see data packets lost *after* the last one that
arrives: nothing follows them to reveal the gap. A silent board also looks the
same whether it is idle or gone. Heartbeats close both holes.

A heartbeat uses the same 26-byte header with `packet_type = 3`, `timestamp = 0`
(the HPS sender has no FPGA clock to report), and a 12-byte payload:

| Payload offset | Bytes | Type | Field | Meaning |
|---:|---:|---|---|---|
| 0 | 1 | `uint8` | `state` | `1` start, `2` running, `3` stopped (normal exit). |
| 1 | 3 | — | reserved | Must be zero. |
| 4 | 8 | `uint64` | `records_sent` | Data records sent so far by this sender process. |

Its `sequence_number` is the next data sequence and does **not** consume one, so
heartbeats never create gaps. Every data sequence before it has been sent.

`n3_udp_sender` sends one `start` heartbeat, a `running` heartbeat every
`--heartbeat-ms` (default 1000; `0` disables heartbeats), and three `stopped`
copies 50 ms apart on a normal exit, so the end marker survives a congested link.
In `--input` file mode a blocking read pauses periodic heartbeats; UIO mode polls
and keeps them flowing while the FIFO is empty.

The receiver:

- counts sequences between the last data packet received and the heartbeat's
  next sequence as lost (tail loss, or loss before the first data packet);
- treats a heartbeat as proof the board is alive (ACTIVE while idle), and shows
  STOPPED after a `stopped` heartbeat;
- treats a `start` heartbeat that does not continue the current stream as a
  sender restart and resets that board's sequence tracking;
- ignores a heartbeat older than data already seen;
- logs heartbeats to `fpga_NN_heartbeats.csv`, never to the data `.bin` or
  `_metadata.csv`, and prints a per-board summary at exit. A board whose last
  heartbeat is not `stopped` is flagged, because its tail loss may be undercounted.

