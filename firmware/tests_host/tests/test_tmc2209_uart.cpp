#include "CppUTest/TestHarness.h"
#include "Tmc2209Frames.h"
#include "Tmc2209Uart.h"
#include <initializer_list>

TEST_GROUP(Tmc2209Frames) {};
TEST(Tmc2209Frames, KnownDatagramsAndStrictReplyIdentity) {
    const uint8_t gconfRead[] = {5,0,0};
    BYTES_EQUAL(0x48, Tmc2209::crc(gconfRead, 3));
    uint8_t read[4], write[8];
    Tmc2209::readFrame(6, read); Tmc2209::configFrame(0x1c1, write);
    const uint8_t readExpected[] = {5,0,6,0x6f};
    const uint8_t writeExpected[] = {5,0,0x80,0,0,1,0xc1,0x7f};
    MEMCMP_EQUAL(readExpected, read, 4); MEMCMP_EQUAL(writeExpected, write, 8);
    uint8_t response[] = {5,255,6,0x21,0,0,1,0xc8};
    uint32_t value = 0;
    CHECK(Tmc2209::decode(response, 6, value));
    UNSIGNED_LONGS_EQUAL(0x21000001u, value);
    CHECK_FALSE(Tmc2209::decode(response, 2, value));
    response[1] = 0; response[7] = Tmc2209::crc(response, 7);
    CHECK_FALSE(Tmc2209::decode(response, 6, value));
    response[1] = 255; response[7] = Tmc2209::crc(response, 7) ^ 1;
    CHECK_FALSE(Tmc2209::decode(response, 6, value));
}
namespace {
// Synthetic carrier clock is independent of the receiver's sampling phase.
// When both ends release the wire, the carrier pulldown reads LOW.
struct Wire {
    static constexpr uint32_t bit = 100;
    uint32_t clock = 0xffff0000u, claim = 0, handoff = 0;
    uint32_t delay = 8 * bit, peerBit = bit, failAt = 0, taskWakeDelay = 0;
    uint8_t reply[8] = {5, 255, 6, 0x21, 0, 0, 1, 0xc8};
    unsigned available = 8, count = 0;
    bool output = false, latch = false, released = false;
    bool highPreamble = false, shortLow = false, badStop = false;
    bool bits[80]{};
    uint32_t times[80]{};
    uint32_t now() const { return clock; }
    const char *pause(uint32_t duration) { clock += duration; return nullptr; }
    void startHigh() { CHECK_FALSE(output); claim = clock; output = latch = true; }
    void drive(bool high) {
        CHECK(output); CHECK(count < 80);
        times[count] = clock; bits[count++] = latch = high;
    }
    void release() { if (output) handoff = clock; released = true; output = false; }
    const char *clockFrame(Tmc2209::ClockedFrame &frame, uint32_t quarter, uint32_t &late) {
        for (unsigned i = 0; i < 1600; ++i, clock += quarter) {
            if (failAt && clock == failAt) {
                late = quarter;
                release();
                return frame.transmitting() ? "tx_time" : "rx_time";
            }
            if (frame.tick(*this)) { clock += taskWakeDelay; return nullptr; }
        }
        return "timer_timeout";
    }
    bool level() const {
        if (output) return latch && !shortLow;
        const uint32_t elapsed = clock - handoff;
        if (!released || elapsed < delay) return released && highPreamble;
        const unsigned pos = (elapsed - delay) / peerBit;
        if (pos >= 10 * available) return available == 8 && pos < 84;
        const unsigned b = pos % 10;
        if (b == 0) return false;
        if (b == 9) return !(badStop && pos == 29);
        return (reply[pos / 10] >> (b - 1)) & 1;
    }
    void verifyTx(const uint8_t *bytes, unsigned size) const {
        CHECK_FALSE(output); CHECK(released);
        UNSIGNED_LONGS_EQUAL(size * 10, count);
        CHECK(times[0] - claim >= 80 * bit);
        for (unsigned i = 0; i < count; ++i) {
            UNSIGNED_LONGS_EQUAL(i * bit, times[i] - times[0]);
            const unsigned frame = 0x200u | (unsigned(bytes[i / 10]) << 1);
            LONGS_EQUAL((frame >> (i % 10)) & 1, bits[i]);
        }
        UNSIGNED_LONGS_EQUAL(size * 10 * bit, handoff - times[0]);
    }
};
}
namespace {
struct PauseClock {
    const char *guard = nullptr;
    bool expire = false;
    mutable uint32_t cycles = 0xfffffff0u, ms = 0xfffffff0u;
    const char *service() const { return guard; }
    uint32_t now() const { return cycles++; }
    uint32_t millis() const {
        const uint32_t value = ms;
        if (expire) ms += 25;
        return value;
    }
};

struct FaultWire : Wire {
    unsigned failedWait = 0, lowSample = 0, waits = 0, samples = 0;
    PauseClock pauseClock;
    const char *pause(uint32_t duration) {
        if (++waits == failedWait) return Tmc2209::uartPause(pauseClock, duration);
        return Wire::pause(duration);
    }
    bool level() {
        if (output && ++samples == lowSample) return false;
        return Wire::level();
    }
};
}

TEST_GROUP(Tmc2209Uart) {};
TEST(Tmc2209Uart, TstepLowLineIsReportedOnlyAfterAnActualLowSample) {
    for (unsigned point : {1u, 2u}) {
        FaultWire wire; wire.lowSample = point;
        Tmc2209::Uart<FaultWire> bus(wire, 25);
        uint32_t value = 1234;
        CHECK_FALSE(bus.read(0x12, value));
        STRCMP_EQUAL("line_low", bus.firstFailure.reason);
        STRCMP_EQUAL(point == 1 ? "rise" : "hold", bus.firstFailure.phase);
        LONGS_EQUAL(0x12, bus.firstFailure.op); LONGS_EQUAL(1234, value);
        LONGS_EQUAL(point, wire.samples); LONGS_EQUAL(0, wire.count); CHECK(wire.released && !wire.output);
        CHECK(bus.writeConfig(0xc1)); // Ordinary cleanup cannot replace the first failure.
        STRCMP_EQUAL("line_low", bus.firstFailure.reason); LONGS_EQUAL(0x12, bus.firstFailure.op);
    }
}
TEST(Tmc2209Uart, GuardAndTimeLimitRetainTheirCauseWithoutSamplingTheLine) {
    const char *phases[] = {"quiet", "rise", "hold"};
    for (unsigned point : {1u, 2u, 3u}) {
        for (bool timing : {false, true}) {
            FaultWire wire; wire.failedWait = point;
            wire.pauseClock.expire = timing;
            wire.pauseClock.guard = timing ? nullptr : "motion_done";
            Tmc2209::Uart<FaultWire> bus(wire, 25);
            uint32_t value = 1234;
            CHECK_FALSE(bus.read(0x12, value));
            STRCMP_EQUAL(timing ? "wait_timeout" : "motion_done", bus.firstFailure.reason);
            STRCMP_EQUAL(phases[point-1], bus.firstFailure.phase); LONGS_EQUAL(0x12, bus.firstFailure.op);
            LONGS_EQUAL(point == 3 ? 1 : 0, wire.samples); LONGS_EQUAL(0, wire.count);
            LONGS_EQUAL(1234, value); CHECK_FALSE(wire.output); CHECK_EQUAL(point != 1, wire.released);
            CHECK(bus.writeConfig(0xc1)); STRCMP_EQUAL(phases[point-1], bus.firstFailure.phase);
        }
    }
    PauseClock healthy;
    CHECK(Tmc2209::uartPause(healthy, 40) == nullptr); // CYCCNT rolls over mid-wait.
}
TEST(Tmc2209Uart, ReadsPulledLowTurnaroundAndHighPreambleAtDifferentPhasesAndBauds) {
    const uint8_t request[] = {5,0,6,0x6f};
    for (bool preamble : {false, true}) for (unsigned delay : {8u, 120u})
        for (unsigned phase : {0u, 7u, 24u, 62u}) for (unsigned period : {99u, 100u, 101u}) {
            Wire wire;
            wire.clock = 0xffff8000u; // cross timer wrap during the transaction
            const uint32_t start = wire.clock;
            wire.highPreamble = preamble; wire.delay = delay * wire.bit + phase;
            wire.peerBit = period;
            wire.taskWakeDelay = 12 * wire.bit; // task wakes well after the interrupt capture
            Tmc2209::Uart<Wire> bus(wire, 25);
            uint32_t value = 0;
            CHECK(bus.read(6, value)); UNSIGNED_LONGS_EQUAL(0x21000001u, value);
            CHECK(wire.claim - start >= 256 * wire.bit);
            wire.verifyTx(request, sizeof(request));
            CHECK(wire.clock - wire.handoff >= wire.delay + 84 * period);
        }
}
TEST(Tmc2209Uart, WriteDrivesEveryBitAndReleasesAtTheFinalStop) {
    Wire wire;
    Tmc2209::Uart<Wire> bus(wire, 25);
    const uint8_t request[] = {5,0,0x80,0,0,1,0xc1,0x7f};
    CHECK(bus.writeConfig(0x1c1));
    wire.verifyTx(request, sizeof(request));
}
TEST(Tmc2209Uart, NextWriteWaitsOutAnAlreadyRequestedLateReply) {
    Wire wire;
    wire.delay = 120 * wire.bit;
    const uint32_t first = wire.now() + (256 + 80) * wire.bit + 25;
    wire.failAt = first + 40 * wire.bit + 25; // abort during reply acquisition
    Tmc2209::Uart<Wire> bus(wire, 25);
    uint32_t value = 0;
    CHECK_FALSE(bus.read(6, value)); CHECK_FALSE(wire.output);
    const uint32_t previousHandoff = wire.handoff;
    wire.count = 0;
    CHECK(bus.writeConfig(0xc1));
    STRCMP_EQUAL("rx_time", bus.firstFailure.reason);
    LONGS_EQUAL(6, bus.firstFailure.op);
    CHECK(wire.claim - previousHandoff > wire.delay + 84 * wire.peerBit);
    CHECK_FALSE(wire.output);
}
TEST(Tmc2209Uart, MissingTruncatedMisframedOrCorruptRepliesLeavePinReleased) {
    for (unsigned fault = 0; fault < 6; ++fault) {
        Wire wire;
        switch (fault) {
        case 0: wire.available = 0; break;
        case 1: wire.available = 4; break;
        case 2: wire.badStop = true; break;
        case 3: wire.reply[0] = 0; break;
        case 4: wire.reply[7] ^= 1; break;
        case 5: wire.reply[2] = 2; wire.reply[7] = Tmc2209::crc(wire.reply, 7); break;
        }
        Tmc2209::Uart<Wire> bus(wire, 25);
        uint32_t value = 0x1234u;
        CHECK_FALSE(bus.read(6, value)); UNSIGNED_LONGS_EQUAL(0x1234u, value);
        CHECK(bus.firstFailure.reason != nullptr);
        if (fault == 0) {
            STRCMP_EQUAL("no_sync", bus.firstFailure.reason);
            LONGS_EQUAL(0, bus.firstFailure.syncHigh);
            LONGS_EQUAL(528, bus.firstFailure.syncLow);
        }
        if (fault == 2) STRCMP_EQUAL("rx_stop", bus.firstFailure.reason);
        if (fault == 4) STRCMP_EQUAL("crc", bus.firstFailure.reason);
        if (fault == 5) STRCMP_EQUAL("header", bus.firstFailure.reason);
        CHECK_FALSE(wire.output);
        CHECK(wire.clock - wire.handoff < 300 * wire.bit);
    }
}
TEST(Tmc2209Uart, FailedHighOrMissedTimerTicksReleaseThePin) {
    for (unsigned fault = 0; fault < 5; ++fault) {
        Wire wire;
        const uint32_t first = wire.now() + (256 + 80) * wire.bit + 25;
        if (fault == 0) wire.shortLow = true;
        if (fault == 1) wire.failAt = first + 12 * wire.bit;
        if (fault == 2) wire.failAt = first + 39 * wire.bit;
        if (fault == 3) wire.failAt = first + 40 * wire.bit;
        if (fault == 4) wire.failAt = first + 40 * wire.bit + 25;
        Tmc2209::Uart<Wire> bus(wire, 25);
        uint32_t value = 0;
        CHECK_FALSE(bus.read(6, value)); CHECK(wire.released);
        const char *reasons[] = {"line_low","tx_time","tx_time","tx_time","rx_time"};
        STRCMP_EQUAL(reasons[fault], bus.firstFailure.reason);
        CHECK_FALSE(wire.output);
        if (wire.shortLow) LONGS_EQUAL(0, wire.count);
    }
}
