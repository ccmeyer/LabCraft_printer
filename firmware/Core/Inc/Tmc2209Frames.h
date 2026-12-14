#pragma once
#include <stdint.h>

namespace Tmc2209 {
// TMC2209 single-wire UART, strapped address 0. CRC consumes each byte LSB first.
inline uint8_t crc(const uint8_t *data, unsigned size) {
    uint8_t result = 0;
    while (size--) {
        uint8_t byte = *data++;
        for (unsigned bit = 0; bit < 8; ++bit) {
            const bool mix = ((result >> 7) ^ byte) & 1;
            result = uint8_t((result << 1) ^ (mix ? 7 : 0));
            byte >>= 1;
        }
    }
    return result;
}

inline bool decode(const uint8_t *reply, uint8_t reg, uint32_t &value) {
    if (reply[0] != 5 || reply[1] != 0xff || reply[2] != reg || reply[7] != crc(reply, 7)) return false;
    value = uint32_t(reply[3]) << 24 | uint32_t(reply[4]) << 16 | uint32_t(reply[5]) << 8 | reply[6];
    return true;
}

inline void readFrame(uint8_t reg, uint8_t (&frame)[4], uint8_t address = 0) {
    frame[0] = 5; frame[1] = address; frame[2] = reg; frame[3] = crc(frame, 3);
}

enum class WriteReg : uint8_t { Config = 0x00, Chop = 0x6c, HoldRunCurrent = 0x10, StallThreshold = 0x40, CoolThreshold = 0x14 };
inline void registerFrame(WriteReg reg, uint32_t value, uint8_t (&frame)[8], uint8_t address = 0) {
    frame[0] = 5; frame[1] = address; frame[2] = uint8_t(reg) | 0x80;
    for (unsigned i = 0; i < 4; ++i) frame[3+i] = uint8_t(value >> (24 - 8*i));
    frame[7] = crc(frame, 7);
}

inline void configFrame(uint32_t value, uint8_t (&frame)[8], bool chop = false) {
    registerFrame(chop ? WriteReg::Chop : WriteReg::Config, value, frame);
}

inline bool validPins(uint32_t pins, uint8_t address = 0) {
    // IOIN bits 2 and 3 reflect MS1 and MS2, respectively.
    return address < 4 && (pins & 0xff00009du) == (0x21000001u | (uint32_t(address) << 2));
}

}
