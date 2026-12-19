#pragma once

#include <cstddef>
#include <cstdint>

#if defined(__GNUC__) && defined(__arm__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize ("Os")
#endif

// Small task stacks cannot afford the normal logger's printf call chain.
// Keep a complete line in caller-owned storage until the ring copy finishes.
class FaultLine {
public:
  FaultLine(const char* text) { append(text); }
  FaultLine& append(const char* text) {
    while (*text && used < sizeof(bytes)) bytes[used++] = *text++;
    return *this;
  }
  FaultLine& number(uint16_t value) {
    char digits[5];
    unsigned n = 0;
    do {
      digits[n++] = char('0' + value % 10u);
      value /= 10u;
    } while (value);
    while (n && used < sizeof(bytes)) bytes[used++] = digits[--n];
    return *this;
  }
  const char* data() const { return bytes; }
  size_t size() const { return used; }

private:
  char bytes[80];
  size_t used = 0;
};

#if defined(__GNUC__) && defined(__arm__) && !defined(__clang__)
#pragma GCC pop_options
#endif
