#include "../fpga_udp_bridge.h"
#include <assert.h>
#include <stdio.h>

int main(void) {
    uint8_t payload[] = {0x12, 0x34, 0xab, 0xcd};
    uint8_t packet[30];
    struct fpga_udp_identity id = { .fpga_id = 7, .packet_type = 1, .next_sequence = 42 };
    assert(fpga_udp_build_packet(&id, 99, payload, sizeof payload, packet, sizeof packet) == sizeof packet);
    /* Entire expected wire image generated independently by src/packet.py,
       including big-endian CRC 0xf447e588. */
    const uint8_t expected[] = {
        0x46,0x50,0x47,0x41,1,7,1,0,0,0,0,42,0,0,0,0,0,0,0,99,0,4,
        0xf4,0x47,0xe5,0x88,0x12,0x34,0xab,0xcd
    };
    for (unsigned i = 0; i < sizeof expected; ++i) assert(packet[i] == expected[i]);
    assert(id.next_sequence == 43);

    /* Heartbeat: sequence field carries the NEXT data sequence and must not consume it. */
    uint8_t beat[38];
    id.next_sequence = 42;
    assert(fpga_udp_build_heartbeat(&id, FPGA_UDP_HEARTBEAT_STOPPED, 5, 0, beat, sizeof beat) == sizeof beat);
    assert(id.next_sequence == 42 && id.packet_type == 1);
    /* Expected image generated independently by src/packet.py encode_heartbeat(7, 42, 3, 5). */
    const uint8_t expected_beat[] = {
        0x46,0x50,0x47,0x41,1,7,3,0,0,0,0,42,0,0,0,0,0,0,0,0,0,12,
        0x76,0xf2,0x7a,0x89,3,0,0,0,0,0,0,0,0,0,0,5
    };
    for (unsigned i = 0; i < sizeof expected_beat; ++i) assert(beat[i] == expected_beat[i]);
    assert(fpga_udp_build_heartbeat(&id, 9, 0, 0, beat, sizeof beat) == 0);
    assert(fpga_udp_build_heartbeat(&id, FPGA_UDP_HEARTBEAT_RUNNING, 0, 0, beat, sizeof beat - 1) == 0);
    puts("bridge packet self-test passed");
    return 0;
}
