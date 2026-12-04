#pragma once

#include <cstddef>
#include <cstdint>

// Each case is independently bounded and restores normal round-robin sampling.
bool runPressureFreshnessCase(uint16_t id, const volatile bool& abortRequested,
                              char* metrics, size_t size);

// Observe normal acquisition independently on both ports. No focus or fault injection.
bool runPassivePressureDiagnostic(uint16_t id, const volatile bool& abortRequested,
                                  char* metrics, size_t size);
