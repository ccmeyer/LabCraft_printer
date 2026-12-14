#pragma once

#include "MotorUartPolicy.h"
#include "Tmc2209Configuration.h"

// Order is physical socket order. Each address-zero device has a private wire.
namespace SixDriver {
enum Socket : unsigned { Z, Y, Right, Left, Print, Refuel, Count };
struct Counters {
    uint32_t before[Count]{};
    uint32_t after[Count]{};
    unsigned socket = 0;
};

template<class Bus>
const char *checkout(Bus *const (&bus)[Count], Counters &counts) {
    constexpr auto sg = MotorUart::motion;
    constexpr uint8_t thresholds[] = {sg.z, sg.y, sg.x, sg.x, 0, 0};
    auto identify = [](Bus &device, uint32_t &count) {
        uint32_t pins;
        return device.read(6, pins) && Tmc2209::validPins(pins, 0) &&
               device.read(2, count) && count <= 255;
    };
    // A missing, mis-strapped or enabled bridge fails before the first write.
    for (unsigned i = 0; i < Count; ++i) {
        counts.socket = i;
        if (!identify(*bus[i], counts.before[i])) return "initial identity";
    }
    for (unsigned i = 0; i < Count; ++i) {
        counts.socket = i;
        uint32_t count;
        if (!bus[i]->read(2, count) || count != counts.before[i]) return "unexpected peer write";
        // Explicitly zero both StallGuard registers on P and R, including on warm boots.
        if (const char *failure = Tmc2209::configure(*bus[i], 0, thresholds[i], i < Print))
            return failure;
    }
    // Recheck every peer after the last write, including eight-bit IFCNT wrap.
    for (unsigned i = 0; i < Count; ++i) {
        counts.socket = i;
        if (!identify(*bus[i], counts.after[i]) ||
            counts.after[i] != uint8_t(counts.before[i] + 6)) return "final isolation";
    }
    return nullptr;
}

// Application access and the two one-shot qualification scopes are mutually
// exclusive. Neither a handshake nor a queued command reopens a closed lease.
enum class Scope : uint8_t { Cold, Application, Gantry, Regulators, Closed };
class Gate {
    volatile Scope scope = Scope::Cold;
public:
    bool cold() const { return scope == Scope::Cold; }
    bool application() const { return scope == Scope::Application; }
    bool openApplication(bool permitted, bool verified) {
        if (!permitted || !verified || !cold()) return false;
        scope = Scope::Application;
        return true;
    }
    void disableApplication() {
        if (application()) scope = Scope::Cold;
    }
    bool begin(bool regulators, bool verified, bool live) {
        if (!cold() || !verified || !live) return false;
        scope = regulators ? Scope::Regulators : Scope::Gantry;
        return true;
    }
    bool leased(bool regulator) const {
        return scope == (regulator ? Scope::Regulators : Scope::Gantry);
    }
    bool allows(bool regulator) const { return application() || leased(regulator); }
    void close() { scope = Scope::Closed; }
};
}
