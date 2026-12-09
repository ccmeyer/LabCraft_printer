#include "CppUTest/TestHarness.h"
#include "Socket6Config.h"

namespace {
struct Chip {
    uint32_t pins = 0x21000001, config = 0xc1;
    uint8_t counter = 255;
    unsigned writes = 0;
    bool missing = false, dropFirst = false, ambiguous = false, dropRestore = false, staleCount = false;
    bool read(uint8_t reg, uint32_t &value) {
        if (missing) return false;
        switch (reg) {
        case 6: value = pins; break;
        case 0: value = config; break;
        case 2: value = counter; break;
        default: return false;
        }
        return true;
    }
    bool writeConfig(uint32_t value) {
        ++writes;
        if (writes == 2 && dropRestore) return false;
        if (writes == 1 && dropFirst) return true;
        config = value;
        if (!staleCount) ++counter;
        return !(writes == 1 && ambiguous);
    }
};
}
TEST_GROUP(Socket6Config) { Chip chip; Socket6::Result result; };
TEST(Socket6Config, KnownDatagramsAndStrictReplyIdentity) {
    const uint8_t gconfRead[] = {5,0,0};
    BYTES_EQUAL(0x48, Socket6::crc(gconfRead, 3));
    uint8_t read[4], write[8];
    Socket6::readFrame(6, read); Socket6::configFrame(0x1c1, write);
    const uint8_t readExpected[] = {5,0,6,0x6f};
    const uint8_t writeExpected[] = {5,0,0x80,0,0,1,0xc1,0x7f};
    MEMCMP_EQUAL(readExpected, read, 4); MEMCMP_EQUAL(writeExpected, write, 8);
    uint8_t response[] = {5,255,6,0x21,0,0,1,0xc8};
    uint32_t value = 0;
    CHECK(Socket6::decode(response, 6, value));
    UNSIGNED_LONGS_EQUAL(0x21000001u, value);
    CHECK_FALSE(Socket6::decode(response, 2, value));
    response[1] = 0; response[7] = Socket6::crc(response, 7);
    CHECK_FALSE(Socket6::decode(response, 6, value));
    response[1] = 255; response[7] = Socket6::crc(response, 7) ^ 1;
    CHECK_FALSE(Socket6::decode(response, 6, value));
}
TEST(Socket6Config, VerifiesChangeWrapAndRestoresTheOriginalSettings) {
    CHECK(Socket6::check(chip, result));
    LONGS_EQUAL(0x1c1, result.observed); LONGS_EQUAL(0xc1, chip.config);
    LONGS_EQUAL(0, result.after); LONGS_EQUAL(1, result.finalCount);
    CHECK(result.restored); LONGS_EQUAL(2, chip.writes);
}
TEST(Socket6Config, AbsentWrongFamilyEnabledWrongAddressStepOrDiagPreventsWrites) {
    const uint32_t bad[] = {0x20000001, 0x21000000, 0x21000005, 0x21000009, 0x21000081, 0x21000011};
    for (auto pins : bad) {
        chip.pins = pins;
        CHECK_FALSE(Socket6::check(chip, result)); LONGS_EQUAL(0, chip.writes);
    }
    chip.missing = true; CHECK_FALSE(Socket6::check(chip, result)); LONGS_EQUAL(0, chip.writes);
}
TEST(Socket6Config, UnacceptedOrAmbiguousWriteFailsAndRestores) {
    chip.dropFirst = true; CHECK_FALSE(Socket6::check(chip, result)); CHECK(result.restored);
    chip = Chip(); chip.ambiguous = true;
    CHECK_FALSE(Socket6::check(chip, result)); CHECK(result.restored); LONGS_EQUAL(0xc1, chip.config);
}
TEST(Socket6Config, StaleCounterAndFailedRestoreCannotPass) {
    chip.staleCount = true; CHECK_FALSE(Socket6::check(chip, result));
    chip = Chip(); chip.dropRestore = true;
    CHECK_FALSE(Socket6::check(chip, result)); CHECK_FALSE(result.restored); LONGS_EQUAL(2, chip.writes);
}
