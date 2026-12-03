/**
 * Arduino of the virtual Teensy: only what src/main.cpp and com.cpp use.
 *
 * The serial port is the pseudo-terminal opened by virtual_teensy.cpp, and
 * the time is the simulated time of its loop. See
 * docs/adr/0016-virtual-teensy.md.
 */

#ifndef VIRTUAL_ARDUINO_H
#define VIRTUAL_ARDUINO_H

#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <vector>

typedef uint8_t byte;

// ms of simulated time since start-up
uint32_t millis();

// the virtual motors take the voltage directly: no PWM
inline void analogWriteFrequency(uint8_t, float) {}
inline void analogWriteResolution(uint32_t) {}

// Serial port on the pseudo-terminal. While nobody reads, a frame is dropped
// whole once a few seconds of messages wait, as when nobody reads the USB
// port: the pseudo-terminal never fills, so no frame is ever cut.
class Stream {
   public:
    void begin(uint32_t) {}
    int available();
    int read();
    size_t write(const uint8_t* data, size_t size);
    void flush() {}

    int fd = -1;  // master side of the pseudo-terminal, -1 once unplugged
    std::vector<uint8_t> input;  // received, not read yet
    size_t next = 0;             // next byte of input to read
};

class usb_serial_class : public Stream {};
class HardwareSerial : public Stream {};

extern usb_serial_class Serial;

// Writing the key in this register restarts the Teensy. The virtual Teensy
// stops instead: the link is lost, and a restart with a new boot_id is not
// simulated.
struct ResetRegister {
    void operator=(uint32_t value);
};
extern ResetRegister SCB_AIRCR;

#endif  // VIRTUAL_ARDUINO_H
