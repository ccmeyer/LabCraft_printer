#include "CppUTest/TestHarness.h"
#include "PressureRejection.h"
#include "RefuelExitGuard.h"

namespace {
// The sensor task owns each acquisition. Exercise the same R conversion
// against both the production guard and the v4 first-error recorder.
struct ExitCapture {
    PressureChannel channel{};
    RefuelExitGuard guard{};
    PressurePerformance::FirstRejection first{};
    PressurePerformance::Measurements data{};
    uint32_t ms = UINT32_MAX - 24u;

    ExitCapture() {
        guard.serial = UINT32_MAX - 2u;
        read(1638);
        guard.startRead(); // in flight when the command arrives
        guard.begin(true, false, 7, 9, channel.sample, ms);
        finish(1638);
    }

    void finish(uint16_t word, unsigned dt = 10, bool selectFailed = false) {
        ms += dt;
        const bool vacuum = !guard.monitored() || guard.approaching();
        if (selectFailed) channel.reject(PressureChannel::Reason::Acquisition);
        else channel.observe(true, word, ms, pressureValidation(1, vacuum, vacuum, false));
        const auto& s = channel.sample;
        guard.finishRead(s, vacuum &&
            PressureRegulatorMath::pressureReadyForRequestedTarget(s.raw, 1638, 8, false));
        const PressurePerformance::Stamp at{ms * 1000u, ms};
        data.sensor(1, s.valid, at);
        first.observe(data, 0, at, 1, s, selectFailed, selectFailed ? 1 : 0, 0, vacuum);
    }

    void read(uint16_t word, unsigned dt = 10, bool selectFailed = false) {
        guard.startRead();
        finish(word, dt, selectFailed);
    }

    bool eligible(unsigned age = 0) const {
        auto snapshot = guard; // observe without taking the transition
        return snapshot.handoff(channel.sample, ms + age);
    }
};
}

TEST_GROUP(HilRefuelExit) {};

TEST(HilRefuelExit, LatestTwoAcquisitionsWinRegardlessOfConsumerSchedule) {
    // Exhaust all six-read histories of lower edge, upper edge, valid
    // excursion and sensor error. Do not poll until the last conversion.
    for (unsigned schedule = 0; schedule < 4096; ++schedule) {
        ExitCapture r;
        const uint16_t words[] = {1630, 1646, 1700, 0x8000};
        bool loss = false;
        for (unsigned i = 0; i < 6; ++i) {
            const auto symbol = (schedule >> (2 * i)) & 3u;
            r.read(words[symbol]);
            loss |= symbol == 3;
        }
        const auto penultimate = (schedule >> 8) & 3u;
        const auto last = schedule >> 10;
        const bool pair = penultimate < 2 && last < 2;
        CHECK_EQUAL(!loss && pair, r.eligible());
        CHECK_EQUAL(loss, r.first.reason != 0);
        r.read(1638);
        r.read(1638);
        CHECK_EQUAL(!loss, r.eligible());
    }
}

TEST(HilRefuelExit, NeitherRequestNorClosureCanBorrowAnOutstandingRead) {
    ExitCapture r;
    r.read(1638);
    CHECK_EQUAL(0u, r.guard.serial);
    CHECK_FALSE(r.eligible());
    CHECK_FALSE(r.eligible());
    r.read(1638, 20);
    CHECK(r.eligible(20));
    CHECK_FALSE(r.eligible(21));
    r.guard.startRead();
    CHECK_FALSE(r.eligible());
    r.finish(1638);
    CHECK(r.guard.handoff(r.channel.sample, r.ms));
    r.read(1638);
    r.guard.startRead();
    r.guard.closed();
    r.finish(1638);
    CHECK_FALSE(r.guard.readyToPublish(r.channel.sample, r.ms));
    for (unsigned i = 0; i < 50; ++i) r.read(1638, 20);
    CHECK(r.guard.readyToPublish(r.channel.sample, r.ms));
    r.guard.startRead();
    CHECK_FALSE(r.guard.readyToPublish(r.channel.sample, r.ms));
    r.finish(1638, 21);
    CHECK_FALSE(r.guard.readyToPublish(r.channel.sample, r.ms));
}

TEST(HilRefuelExit, FirstOrdinaryFailureSurvivesAThousandMillisecondsOfGoodData) {
    for (unsigned i = 0; i < 4; ++i) {
        ExitCapture r;
        r.read(1638);
        r.read(1638);
        CHECK(r.guard.handoff(r.channel.sample, r.ms));
        // +250 is legal. +251, a failed selection and an unobserved
        // 21 ms gap must each veto even a good-looking final sample.
        r.read(i == 1 ? 1889 : 1888, i == 3 ? 21 : 10, i == 2);
        r.guard.closed();
        for (unsigned k = 0; k < 100; ++k) r.read(1638);
        CHECK(r.channel.sample.valid);
        CHECK_EQUAL(i == 0, r.guard.readyToPublish(r.channel.sample, r.ms));
        CHECK_EQUAL(i == 1 || i == 2, r.first.reason != 0);
        CHECK_EQUAL(i == 2, r.first.selectFailed);
    }
}
