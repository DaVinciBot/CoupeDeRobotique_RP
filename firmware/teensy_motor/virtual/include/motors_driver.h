/**
 * Virtual wheel: keeps the voltage asked by the controller and gives the
 * encoder count of the simulated wheel. virtual_teensy.cpp moves the
 * simulated wheels between two periods.
 */

#ifndef MOTORS_DRIVER_H
#define MOTORS_DRIVER_H

#include <Arduino.h>

class Motor {
   public:
    Motor(byte, byte, byte, byte, int, double u_max) : u_max(u_max) {}

    void init() { this->voltage = 0.0; }

    // same limits as the real driver: +/- u_max, nothing without a battery
    void set_voltage(double u, double vbat) {
        this->voltage = vbat > 0.05 ? fmax(-this->u_max, fmin(u, this->u_max))
                                    : 0.0;
    }

    int32_t ticks() { return this->count; }

    double u_max;          // V
    double voltage = 0.0;  // V, applied to the simulated wheel
    int32_t count = 0;     // encoder count of the simulated wheel
};

#endif  // MOTORS_DRIVER_H
