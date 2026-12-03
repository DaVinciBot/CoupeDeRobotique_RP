// Timer of the virtual Teensy: virtual_teensy.cpp calls the callback at each
// period of simulated time

#ifndef VIRTUAL_TIMER_ONE_H
#define VIRTUAL_TIMER_ONE_H

class TimerOne {
   public:
    void initialize(unsigned long microseconds) { this->period = microseconds; }
    void setPeriod(unsigned long microseconds) { this->period = microseconds; }
    void attachInterrupt(void (*isr)()) { this->callback = isr; }

    unsigned long period = 0;  // us
    void (*callback)() = nullptr;
};

extern TimerOne Timer1;

#endif  // VIRTUAL_TIMER_ONE_H
