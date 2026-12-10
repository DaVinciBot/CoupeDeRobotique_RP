/**
 * Virtual motor Teensy (TODO 13.5): the firmware of src/main.cpp on a PC,
 * behind a pseudo-terminal, with the simulated wheels of plant.h.
 *
 * Usage: virtual_teensy LINK RECEIVED
 * - LINK: fixed path of the serial port, a symbolic link to the pseudo-terminal.
 * - RECEIVED: file where every byte received from the brain is copied.
 * - stdout: the path of the serial port, then nothing else.
 * - stdin: "unplug" closes the pseudo-terminal and removes the link, as a
 *   pulled USB cable, while the firmware keeps running; "replug" opens a new
 *   pseudo-terminal behind the same link; the end of stdin stops the program,
 *   so that it never outlives the process that started it.
 *
 * Real time with one thread: the timer callback runs at each period, between
 * two calls of loop(). Linux only. Built by dvb_sim.virtual_teensy; see
 * docs/adr/0016-virtual-teensy.md.
 */

#include <Arduino.h>
#include <Entropy.h>
#include <TimerOne.h>
#include <errno.h>
#include <fcntl.h>
#include <motors_driver.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <termios.h>
#include <unistd.h>
#include <chrono>
#include <string>

#include "../simulation/plant.h"

// copied before config.h, which defines TRACK_WIDTH as a macro
namespace {
const double PLANT_TICK_DISTANCE = sim::TICK_DISTANCE;
const double PLANT_TRACK_WIDTH = sim::TRACK_WIDTH;
}  // namespace

#include <config.h>

// Firmware of src/main.cpp
void setup();
void loop();
extern Motor left_motor;
extern Motor right_motor;

usb_serial_class Serial;
TimerOne Timer1;
EntropyClass Entropy;
ResetRegister SCB_AIRCR;

namespace {

using Clock = std::chrono::steady_clock;

uint64_t simulated_us = 0;  // simulated time since start-up
// slave side kept open: without a reader, the master side would fail each
// time the brain closes the port
int slave_fd = -1;
// messages waiting for the brain, at most: about 5 s of statuses
const size_t MAX_WAITING = 4000;  // bytes
std::string link_path;     // fixed path of the serial port
FILE* received = nullptr;  // copy of the bytes received from the brain

}  // namespace

uint32_t millis() {
    return (uint32_t)(simulated_us / 1000);
}

int Stream::available() {
    return (int)(this->input.size() - this->next);
}

int Stream::read() {
    if (this->next >= this->input.size()) {
        return -1;
    }
    int data = this->input[this->next++];
    if (this->next == this->input.size()) {
        this->input.clear();
        this->next = 0;
    }
    return data;
}

size_t Stream::write(const uint8_t* data, size_t size) {
    // bytes not read yet by the brain, kept under the 4096 bytes of the line
    // discipline: the pseudo-terminal always takes a whole frame
    int waiting = 0;
    if (this->fd < 0 || ioctl(slave_fd, FIONREAD, &waiting) != 0 ||
        waiting + size > MAX_WAITING) {
        return 0;
    }
    ssize_t sent = ::write(this->fd, data, size);
    return sent > 0 ? (size_t)sent : 0;
}

void ResetRegister::operator=(uint32_t value) {
    // VECTKEY and SYSRESETREQ of the Cortex-M7
    if (value == 0x05FA0004) {
        fprintf(stderr, "virtual Teensy: RESET_TEENSY, stopped\n");
        exit(0);
    }
}

namespace {

bool same(double a, double b) {
    return fabs(a - b) <= 1e-9 * fabs(b);
}

// Master side of a new pseudo-terminal, -1 on failure; path: the slave side,
// the serial port of the brain
int open_pseudo_terminal(std::string& path) {
    int master = posix_openpt(O_RDWR | O_NOCTTY);
    if (master < 0 || grantpt(master) != 0 || unlockpt(master) != 0) {
        perror("virtual Teensy: pseudo-terminal");
        return -1;
    }
    path = ptsname(master);
    slave_fd = open(path.c_str(), O_RDWR | O_NOCTTY);
    termios settings;
    if (slave_fd < 0 || tcgetattr(slave_fd, &settings) != 0) {
        perror("virtual Teensy: pseudo-terminal");
        return -1;
    }
    // raw bytes: no echo, no line editing, no translated byte
    cfmakeraw(&settings);
    tcsetattr(slave_fd, TCSANOW, &settings);
    // a full pseudo-terminal must not stop the loop
    fcntl(master, F_SETFL, fcntl(master, F_GETFL) | O_NONBLOCK);
    return master;
}

// Points the link at a new pseudo-terminal; false on failure
bool plug() {
    std::string path;
    int master = open_pseudo_terminal(path);
    if (master < 0) {
        return false;
    }
    // the new link replaces the old one in one step (rename)
    std::string next = link_path + ".new";
    unlink(next.c_str());
    if (symlink(path.c_str(), next.c_str()) != 0 ||
        rename(next.c_str(), link_path.c_str()) != 0) {
        perror("virtual Teensy: link");
        close(master);
        close(slave_fd);
        slave_fd = -1;
        return false;
    }
    Serial.fd = master;
    return true;
}

// A pulled USB cable: the port of the brain fails, the firmware goes on
// without heartbeat. The link goes too: the number of the pseudo-terminal
// may be given to another one.
void unplug() {
    if (Serial.fd < 0) {
        return;
    }
    unlink(link_path.c_str());
    close(Serial.fd);
    close(slave_fd);
    Serial.fd = -1;
    slave_fd = -1;
}

// Runs the commands read on stdin; false at its end
bool read_commands(std::string& pending) {
    char buffer[64];
    ssize_t size = ::read(STDIN_FILENO, buffer, sizeof(buffer));
    if (size < 0 && errno == EINTR) {
        return true;
    }
    if (size <= 0) {
        return false;
    }
    pending.append(buffer, size);
    size_t end;
    while ((end = pending.find('\n')) != std::string::npos) {
        std::string command = pending.substr(0, end);
        pending.erase(0, end + 1);
        if (command == "unplug") {
            unplug();
        } else if (command == "replug") {
            if (Serial.fd < 0 && !plug()) {
                fprintf(stderr, "virtual Teensy: replug failed\n");
            }
        } else {
            fprintf(stderr, "virtual Teensy: unknown command '%s'\n",
                    command.c_str());
        }
    }
    return true;
}

void receive() {
    uint8_t buffer[4096];
    ssize_t size = ::read(Serial.fd, buffer, sizeof(buffer));
    if (size > 0) {
        Serial.input.insert(Serial.input.end(), buffer, buffer + size);
        fwrite(buffer, 1, (size_t)size, received);
        fflush(received);
    }
}

// One period of the timer: the wheels turn during the period that ends,
// then the firmware reads the encoders and sets the next voltages
void run_period(sim::Plant& plant, unsigned long period_us) {
    plant.apply({left_motor.voltage, right_motor.voltage}, period_us * 1e-6);
    simulated_us += period_us;
    motion::Inputs inputs = plant.inputs();
    left_motor.count = inputs.left_ticks;
    right_motor.count = inputs.right_ticks;
    Timer1.callback();
}

timespec until(Clock::time_point deadline) {
    auto wait = deadline - Clock::now();
    long long ns =
        wait > Clock::duration::zero()
            ? std::chrono::duration_cast<std::chrono::nanoseconds>(wait).count()
            : 0;
    return {(time_t)(ns / 1000000000), (long)(ns % 1000000000)};
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 3) {
        fprintf(stderr, "usage: virtual_teensy LINK RECEIVED\n");
        return 1;
    }
    link_path = argv[1];
    received = fopen(argv[2], "wb");
    if (received == nullptr) {
        perror("virtual Teensy: received file");
        return 1;
    }

    // the firmware turns counts into metres with config.h: other simulated
    // wheels would make the odometry drift without notice
    if (!same(PLANT_TICK_DISTANCE,
              motion::kPi * ENCODER_WHEEL_DIAMETER / ENCODER_RESOLUTION) ||
        !same(PLANT_TRACK_WIDTH, TRACK_WIDTH)) {
        fprintf(stderr,
                "virtual Teensy: the wheels of plant.h differ from config.h\n");
        return 1;
    }

    if (!plug()) {
        return 1;
    }
    printf("%s\n", link_path.c_str());
    fflush(stdout);

    setup();
    sim::Plant plant;
    std::string commands;
    unsigned long period_us = Timer1.period;
    Clock::time_point next = Clock::now() + std::chrono::microseconds(period_us);

    while (true) {
        pollfd fds[2] = {{STDIN_FILENO, POLLIN, 0}, {Serial.fd, POLLIN, 0}};
        timespec timeout = until(next);
        int ready = ppoll(fds, 2, &timeout, nullptr);
        if (ready < 0 && errno != EINTR) {
            perror("virtual Teensy: ppoll");
            return 1;
        }
        if (ready > 0) {
            if (fds[0].revents != 0 && !read_commands(commands)) {
                return 0;
            }
            if (Serial.fd >= 0 && (fds[1].revents & POLLIN)) {
                receive();
                while (Serial.available() > 0) {
                    loop();
                }
            }
        }

        Clock::time_point now = Clock::now();
        if (now >= next) {
            run_period(plant, period_us);
            loop();
            period_us = Timer1.period;
            next += std::chrono::microseconds(period_us);
            // PC late by a whole period: the simulated time waits instead of
            // running the missed periods in a row, which would count the
            // heartbeats received meanwhile as late
            if (next <= now) {
                next = now + std::chrono::microseconds(period_us);
            }
        }
    }
}
