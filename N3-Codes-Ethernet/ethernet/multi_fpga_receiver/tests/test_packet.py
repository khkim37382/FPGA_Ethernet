import unittest

from src.packet import HEADER_SIZE, PacketError, decode_packet, encode_packet


class PacketTests(unittest.TestCase):
    def test_round_trip(self):
        raw = encode_packet(12, 99, 123456789, b"\x01\x02")
        packet = decode_packet(raw)
        self.assertEqual((packet.fpga_id, packet.sequence_number, packet.timestamp, bytes(packet.payload)),
                         (12, 99, 123456789, b"\x01\x02"))
        self.assertEqual(HEADER_SIZE, 26)

    def test_invalid_magic_id_length_and_crc_rejected(self):
        raw = bytearray(encode_packet(1, 0, 0, b"abc"))
        raw[0] ^= 1
        with self.assertRaises(PacketError): decode_packet(raw)
        with self.assertRaises(PacketError): encode_packet(13, 0, 0, b"")
        with self.assertRaises(PacketError): decode_packet(encode_packet(1, 0, 0, b"abc")[:-1])
        raw = bytearray(encode_packet(1, 0, 0, b"abc")); raw[-1] ^= 1
        with self.assertRaises(PacketError): decode_packet(raw)


class HeartbeatPacketTests(unittest.TestCase):
    def test_round_trip_does_not_change_header_layout(self):
        from src.packet import (HEARTBEAT_STOPPED, PACKET_TYPE_HEARTBEAT, decode_heartbeat,
                                encode_heartbeat)
        packet = decode_packet(encode_heartbeat(4, 1234, HEARTBEAT_STOPPED, 2**40 + 5))
        self.assertEqual((packet.fpga_id, packet.packet_type, packet.sequence_number, len(packet.payload)),
                         (4, PACKET_TYPE_HEARTBEAT, 1234, 12))
        beat = decode_heartbeat(packet.payload)
        self.assertEqual((beat.state, beat.state_name, beat.records_sent), (HEARTBEAT_STOPPED, "stopped", 2**40 + 5))

    def test_bad_heartbeat_payloads_rejected(self):
        from src.packet import HEARTBEAT_RUNNING, decode_heartbeat, encode_heartbeat
        with self.assertRaises(PacketError): encode_heartbeat(1, 0, 9, 0)
        with self.assertRaises(PacketError): decode_heartbeat(bytes(11))
        with self.assertRaises(PacketError): decode_heartbeat(bytes([9]) + bytes(11))
        with self.assertRaises(PacketError): decode_heartbeat(bytes([HEARTBEAT_RUNNING, 0, 1, 0]) + bytes(8))
