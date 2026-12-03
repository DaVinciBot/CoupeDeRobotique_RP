// The virtual Teensy has one thread: the timer callback runs between two
// calls of loop(), never inside one, so a block has nothing to protect

#ifndef VIRTUAL_UTIL_ATOMIC_H
#define VIRTUAL_UTIL_ATOMIC_H

#define ATOMIC_RESTORESTATE 0
#define ATOMIC_BLOCK(type) \
    for (int atomic_block_once = 1; atomic_block_once; atomic_block_once = 0)

#endif  // VIRTUAL_UTIL_ATOMIC_H
