#pragma once
#include "CommCodec.h"

namespace DiagnosticControl {
constexpr uint8_t Get = 0x70, Reset = 0x71, Ack = 0x72;

inline bool request(uint8_t opcode) { return opcode == Get || opcode == Reset; }

// Exact build_frame form only. Check lengths before the general TLV decoder.
inline bool canonical(const uint8_t* b, uint8_t n) {
  return n == 20 && request(b[0]) && b[1] == b[4] &&
      b[2] == CommCodec::TAG_SEQ32 && b[3] == 4 && (b[7] & 0x80) &&
      b[8] == CommCodec::TAG_P1 && b[9] == 4 &&
      b[14] == CommCodec::TAG_P2 && b[15] == 4 &&
      (b[16] == 0 || (b[0] == Get && b[16] == 1)) && !b[17] && !b[18] && !b[19];
}

// One reservation, owned by its ACK until drained or enqueue fails.
// ISR and task accesses share the FreeRTOS interrupt mask.
struct Slot {
  uint32_t owner = 0, last = 0, received = 0;
  bool pending = false, canceled = false, reset = false, full = false;

  void hello(uint32_t session) {
    if (session && session != owner) {
      owner = session;
      last = 0;
    }
    canceled = true;
  }

  bool reserve(uint32_t session, uint32_t sequence, bool idle, bool clear,
               bool scan, uint32_t now) {
    if (!session || session != owner || sequence <= last) return false;
    last = sequence; // BUSY is terminal too. A retry needs a new sequence.
    if (!idle || pending) return false;
    pending = true;
    canceled = false;
    received = now;
    reset = clear;
    full = scan;
    return true;
  }

  bool take(uint32_t session, bool idle, uint32_t now) {
    const bool valid = pending && !canceled && idle && session == owner &&
                       uint32_t(now - received) < 100;
    pending = false;
    return valid;
  }
};
}
