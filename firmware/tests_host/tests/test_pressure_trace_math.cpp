#include "CppUTest/TestHarness.h"
#include "PressureTraceRecorder.h"

TEST_GROUP(PressureTraceMath)
{
    void setup() {
        PressureTraceRecorder::instance().reset();
        PressureTraceConfig cfg{};
        PressureTraceRecorder::instance().configure(cfg);
    }

    void teardown() {
        PressureTraceRecorder::instance().reset();
    }

    PressureTraceSample sample(uint16_t dtMs, uint16_t rawPressure = 2000u) {
        PressureTraceSample s{};
        s.dtMs = dtMs;
        s.rawPressure = rawPressure;
        return s;
    }

    void start(PressureTraceConfig cfg) {
        PressureTraceRecorder::instance().configure(cfg);
        PressureTraceRecorder::instance().arm();
        PressureTraceRecorder::instance().start(100u);
    }
};

TEST(PressureTraceMath, TraceRecordLayoutsRemainStable) {
    UNSIGNED_LONGS_EQUAL(20u, sizeof(PressureTraceSample));
    UNSIGNED_LONGS_EQUAL(8u, sizeof(PressureTraceEvent));
}

TEST(PressureTraceMath, GripperMetadataEventTypesRemainCompact) {
    UNSIGNED_LONGS_EQUAL(15u, static_cast<uint8_t>(PressureTraceEventType::GripperTiming));
    UNSIGNED_LONGS_EQUAL(16u, static_cast<uint8_t>(PressureTraceEventType::GripperRefreshCount));
    const uint16_t gripperEventsPerTrace =
        1u + 2u + 2u + 1u; // trace start, metadata, pulse start/end, trace stop
    CHECK_TRUE(gripperEventsPerTrace < PressureTraceRecorder::kMaxEvents);
    UNSIGNED_LONGS_EQUAL(16u, 2u * sizeof(PressureTraceEvent));
}

TEST(PressureTraceMath, DefaultStrideRecordsEveryAcceptedSample) {
    PressureTraceConfig cfg{};
    cfg.channel = PressureTraceChannel::Print;
    start(cfg);

    auto& recorder = PressureTraceRecorder::instance();
    recorder.recordSample(PressureTraceChannel::Print, sample(0u));
    recorder.recordSample(PressureTraceChannel::Print, sample(5u));
    recorder.recordSample(PressureTraceChannel::Print, sample(10u));

    UNSIGNED_LONGS_EQUAL(3u, recorder.sampleCount());
    UNSIGNED_LONGS_EQUAL(0u, recorder.samples()[0].dtMs);
    UNSIGNED_LONGS_EQUAL(5u, recorder.samples()[1].dtMs);
    UNSIGNED_LONGS_EQUAL(10u, recorder.samples()[2].dtMs);
}

TEST(PressureTraceMath, StrideFiveRecordsFirstAndEveryFifthAcceptedSample) {
    PressureTraceConfig cfg{};
    cfg.channel = PressureTraceChannel::Print;
    cfg.sampleStride = 5u;
    start(cfg);

    auto& recorder = PressureTraceRecorder::instance();
    for (uint16_t idx = 0u; idx < 12u; ++idx) {
        recorder.recordSample(PressureTraceChannel::Print, sample(idx));
    }

    UNSIGNED_LONGS_EQUAL(3u, recorder.sampleCount());
    UNSIGNED_LONGS_EQUAL(0u, recorder.samples()[0].dtMs);
    UNSIGNED_LONGS_EQUAL(5u, recorder.samples()[1].dtMs);
    UNSIGNED_LONGS_EQUAL(10u, recorder.samples()[2].dtMs);
}

TEST(PressureTraceMath, ChannelFilteringDoesNotAdvanceStride) {
    PressureTraceConfig cfg{};
    cfg.channel = PressureTraceChannel::Print;
    cfg.sampleStride = 5u;
    start(cfg);

    auto& recorder = PressureTraceRecorder::instance();
    for (uint16_t idx = 0u; idx < 4u; ++idx) {
        recorder.recordSample(PressureTraceChannel::Refuel, sample(idx));
    }
    recorder.recordSample(PressureTraceChannel::Print, sample(10u));

    UNSIGNED_LONGS_EQUAL(1u, recorder.sampleCount());
    UNSIGNED_LONGS_EQUAL(10u, recorder.samples()[0].dtMs);
}

TEST(PressureTraceMath, ResetClearsStrideState) {
    PressureTraceConfig cfg{};
    cfg.channel = PressureTraceChannel::Print;
    cfg.sampleStride = 5u;
    start(cfg);

    auto& recorder = PressureTraceRecorder::instance();
    recorder.recordSample(PressureTraceChannel::Print, sample(0u));
    recorder.recordSample(PressureTraceChannel::Print, sample(1u));
    recorder.reset();

    start(cfg);
    recorder.recordSample(PressureTraceChannel::Print, sample(20u));

    UNSIGNED_LONGS_EQUAL(1u, recorder.sampleCount());
    UNSIGNED_LONGS_EQUAL(20u, recorder.samples()[0].dtMs);
}

TEST(PressureTraceMath, ConfigureNormalizesZeroStrideAndYield) {
    PressureTraceConfig cfg{};
    cfg.sampleStride = 0u;
    cfg.exportYieldMs = 0u;
    PressureTraceRecorder::instance().configure(cfg);

    const auto& normalized = PressureTraceRecorder::instance().config();
    UNSIGNED_LONGS_EQUAL(1u, normalized.sampleStride);
    UNSIGNED_LONGS_EQUAL(1u, normalized.exportYieldMs);
}

TEST(PressureTraceMath, FullCaptureKeepsFirstAndLastRecordsWhenMoreArrive) {
    auto& recorder = PressureTraceRecorder::instance();
    const auto channel = PressureTraceChannel::Print;
    start(PressureTraceConfig{});
    for (uint16_t i = 0; i <= PressureTraceRecorder::kMaxSamples; ++i) {
        recorder.recordSample(channel, sample(i));
        recorder.recordEvent(channel, {i, static_cast<uint8_t>(PressureTraceEventType::PulseStart), 0, i, 0});
    }
    recorder.stop(2000u);

    CHECK_TRUE(recorder.isComplete());
    UNSIGNED_LONGS_EQUAL(512u, recorder.sampleCount());
    UNSIGNED_LONGS_EQUAL(192u, recorder.eventCount());
    UNSIGNED_LONGS_EQUAL(0u, recorder.samples()[0].dtMs);
    UNSIGNED_LONGS_EQUAL(511u, recorder.samples()[511].dtMs);
    UNSIGNED_LONGS_EQUAL(static_cast<uint8_t>(PressureTraceEventType::TraceStart), recorder.events()[0].type);
    UNSIGNED_LONGS_EQUAL(190u, recorder.events()[191].value0);
}

TEST(PressureTraceMath, RearmedCaptureExposesOnlyNewRecordsInExportLayout) {
    auto& recorder = PressureTraceRecorder::instance();
    const auto print = PressureTraceChannel::Print;
    const auto refuel = PressureTraceChannel::Refuel;
    start(PressureTraceConfig{});
    for (uint16_t i = 0; i < 10u; ++i) {
        recorder.recordSample(print, sample(i));
        recorder.recordEvent(print, {i, 2u, 0u, i, i});
    }
    recorder.stop(200u);

    PressureTraceConfig cfg{};
    cfg.channel = refuel;
    start(cfg);
    recorder.recordSample(print, sample(99u));
    recorder.recordSample(refuel, {0x0102, 3, 4, 5, 6, -2, -3, 7, 8, 9, 10});
    recorder.recordEvent(refuel, {1u, static_cast<uint8_t>(PressureTraceEventType::PulseEnd), 0u,
                                  0x1234u, 0xABCDu});
    recorder.stop(125u);
    recorder.recordSample(refuel, sample(77u));

    // Diagnostics exports exactly count * sizeof(record) bytes from each pointer.
    const uint8_t expectedSample[] = {2, 1, 3, 0, 4, 0, 5, 0, 6, 0, 0xFE, 0xFF, 0xFD, 0xFF, 7, 0, 8, 0, 9, 10};
    const uint8_t expectedEvents[] = {
        0, 0, 0, 0, 0, 0, 0, 0,
        1, 0, 3, 0, 0x34, 0x12, 0xCD, 0xAB,
        25, 0, 1, 0, 0, 0, 0, 0
    };
    UNSIGNED_LONGS_EQUAL(sizeof(expectedSample), recorder.sampleCount() * sizeof(PressureTraceSample));
    UNSIGNED_LONGS_EQUAL(sizeof(expectedEvents), recorder.eventCount() * sizeof(PressureTraceEvent));
    MEMCMP_EQUAL(expectedSample, recorder.samples(), sizeof(expectedSample));
    MEMCMP_EQUAL(expectedEvents, recorder.events(), sizeof(expectedEvents));
}
