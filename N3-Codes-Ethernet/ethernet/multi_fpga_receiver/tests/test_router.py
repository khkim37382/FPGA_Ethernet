import unittest
import time

from src.packet import decode_packet, encode_packet
from src.router import FpgaRouter


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.router = FpgaRouter({i: f"192.168.1.{100+i}" for i in range(1, 13)}, 3)

    def test_interleaved_twelve_streams_are_independent(self):
        for sequence in range(3):
            for fpga_id in (1, 7, 2, 12, 4, 9, 3, 10, 5, 11, 6, 8):
                p = decode_packet(encode_packet(fpga_id, sequence, sequence, bytes([fpga_id])))
                self.router.route(p, f"192.168.1.{100+fpga_id}")
        for fpga_id, state in self.router.states.items():
            self.assertEqual(state.packets_received, 3)
            self.assertEqual(bytes(state.payload_buffer[-1]), bytes([fpga_id]))

    def test_loss_duplicate_out_of_order_and_bounded_buffer(self):
        state = self.router.states[1]
        for seq in (100, 101, 104, 104, 103, 105, 106):
            self.router.route(decode_packet(encode_packet(1, seq, 0, b"x")), "192.168.1.101")
        self.assertEqual(state.packets_lost, 2)
        self.assertEqual(state.duplicates, 1)
        self.assertEqual(state.out_of_order, 1)
        self.assertEqual(len(state.payload_buffer), 3)
        self.assertGreater(state.application_drops, 0)

    def test_mismatched_source_is_recorded_but_stream_is_routed_by_id(self):
        self.router.route(decode_packet(encode_packet(5, 0, 0, b"x")), "192.168.1.109")
        self.assertEqual(self.router.states[5].packets_received, 1)
        self.assertEqual(self.router.states[5].ip_mismatches, 1)

    def test_offline_and_high_rate_state_accounting(self):
        state = self.router.states[2]
        now = time.monotonic()
        for sequence in range(10_000):
            state.accept(sequence, sequence, memoryview(b"1234"), now)
        self.assertEqual(state.packets_received, 10_000)
        self.assertTrue(state.active(2.0, now + 1.9))
        self.assertFalse(state.active(2.0, now + 2.1))


class HeartbeatRouterTests(unittest.TestCase):
    def setUp(self):
        self.router = FpgaRouter({i: f"192.168.1.{100+i}" for i in range(1, 13)}, 16)

    def data(self, seq, fpga_id=1):
        self.router.route(decode_packet(encode_packet(fpga_id, seq, 0, b"x")), f"192.168.1.{100+fpga_id}")

    def beat(self, next_seq, state, records=0, fpga_id=1):
        from src.packet import decode_heartbeat, encode_heartbeat
        packet = decode_packet(encode_heartbeat(fpga_id, next_seq, state, records))
        return self.router.heartbeat(packet, decode_heartbeat(packet.payload), f"192.168.1.{100+fpga_id}")

    def test_stopped_heartbeat_counts_lost_tail(self):
        from src.packet import HEARTBEAT_START, HEARTBEAT_STOPPED
        self.beat(0, HEARTBEAT_START)
        for seq in (0, 1, 2):
            self.data(seq)
        state = self.beat(6, HEARTBEAT_STOPPED, 300)  # 3, 4, 5 were sent but never arrived
        self.assertEqual(state.packets_lost, 3)
        self.assertEqual(state.packets_received, 3)  # heartbeats are not data packets
        self.assertTrue(state.sender_stopped)
        self.assertEqual(state.records_reported, 300)
        self.beat(6, HEARTBEAT_STOPPED, 300)  # repeated end marker adds nothing
        self.assertEqual(state.packets_lost, 3)

    def test_start_heartbeat_reveals_loss_of_first_packets(self):
        from src.packet import HEARTBEAT_START
        self.beat(10, HEARTBEAT_START)
        self.data(13)  # 10, 11, 12 lost before the first received packet
        self.assertEqual(self.router.states[1].packets_lost, 3)

    def test_quiet_board_stays_active_without_data(self):
        from src.packet import HEARTBEAT_RUNNING
        now = time.monotonic()
        state = self.router.states[2]
        state.observe_heartbeat(0, HEARTBEAT_RUNNING, 0, now)
        self.assertTrue(state.active(2.0, now + 1.0))
        self.assertEqual(state.packets_received, 0)
        self.assertEqual(state.rates(now)[0], 0.0)

    def test_stale_heartbeat_is_ignored_and_restart_resets_tracking(self):
        from src.packet import HEARTBEAT_RUNNING, HEARTBEAT_START
        for seq in range(5):
            self.data(seq)
        state = self.beat(3, HEARTBEAT_RUNNING)  # older than data already seen
        self.assertEqual(state.packets_lost, 0)
        self.beat(0, HEARTBEAT_START)  # new sender process restarting at 0
        self.data(0)
        self.data(1)
        self.assertEqual((state.sender_restarts, state.duplicates, state.packets_lost), (1, 0, 0))

    def test_start_continuing_a_stream_is_not_a_restart(self):
        from src.packet import HEARTBEAT_START, HEARTBEAT_STOPPED
        for i in range(3):  # one process per packet, as in a paced replay loop
            self.beat(i, HEARTBEAT_START)
            self.data(i)
            self.beat(i + 1, HEARTBEAT_STOPPED)
        state = self.router.states[1]
        self.assertEqual((state.sender_restarts, state.packets_lost, state.packets_received), (0, 0, 3))
