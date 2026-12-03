// Random numbers of the virtual Teensy, for the boot_id

#ifndef VIRTUAL_ENTROPY_H
#define VIRTUAL_ENTROPY_H

#include <stdint.h>
#include <random>

class EntropyClass {
   public:
    void Initialize() {}
    uint32_t random() { return std::random_device()(); }
};

extern EntropyClass Entropy;

#endif  // VIRTUAL_ENTROPY_H
