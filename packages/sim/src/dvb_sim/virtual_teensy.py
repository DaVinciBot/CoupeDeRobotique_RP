"""Virtual motor Teensy (TODO 13.5): the motor firmware built for a PC, on a pseudo-terminal.

The program runs src/main.cpp of firmware/teensy_motor unchanged, on fake Arduino headers, with
the simulated wheels of simulation/plant.h, in real time (docs/adr/0016-virtual-teensy.md).
Linux only: Windows has no pseudo-terminal, WSL has.
"""

import contextlib
import select
import subprocess
from pathlib import Path
from types import TracebackType
from typing import IO, Self

_REPOSITORY = Path(__file__).resolve().parents[4]
FIRMWARE_DIR = _REPOSITORY / "firmware" / "teensy_motor"
USB_COM_DIR = _REPOSITORY / "packages" / "usb_com" / "cpp"
# hardware access, replaced by virtual/include/motors_driver.h (lib_ignore of platformio.ini)
_HARDWARE_LIBRARIES = {"motors_driver"}

START_TIMEOUT = 5.0  # s
STOP_TIMEOUT = 2.0  # s


def build(out_dir: Path) -> Path:
    """Compile the virtual Teensy in out_dir and return the program; errors go to stderr."""
    libraries = [
        library
        for library in sorted((FIRMWARE_DIR / "lib").iterdir())
        if library.name not in _HARDWARE_LIBRARIES
    ]
    sources = [
        FIRMWARE_DIR / "src" / "main.cpp",
        FIRMWARE_DIR / "virtual" / "virtual_teensy.cpp",
        *(source for library in libraries for source in sorted((library / "src").glob("*.cpp"))),
        USB_COM_DIR / "src" / "com.cpp",
        USB_COM_DIR / "src" / "codec.cpp",
    ]
    # The fake Arduino headers come first. All of them after the system headers (-idirafter): g++
    # then never looks for <vector> and the like here, which takes a minute on /mnt/c in WSL.
    includes = [
        FIRMWARE_DIR / "virtual" / "include",
        FIRMWARE_DIR / "include",
        *(library / "include" for library in libraries),
        USB_COM_DIR / "include",
    ]
    program = out_dir / "virtual_teensy"
    subprocess.run(
        [
            "g++",
            "-std=gnu++17",
            "-Wall",
            "-DARDUINO=1",
            *(arg for path in includes for arg in ("-idirafter", str(path))),
            *(str(source) for source in sources),
            "-o",
            str(program),
        ],
        check=True,
    )
    return program


class VirtualTeensy:
    """The virtual Teensy on a new pseudo-terminal: open `port` as the serial port of the board.

    The program stops with close(), or at the end of a `with` block.
    """

    def __init__(self, program: Path) -> None:
        # stdin stays open: the program stops at its end, even if this process is killed
        self._process = subprocess.Popen(
            [program], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        )
        commands, output = self._process.stdin, self._process.stdout
        assert commands is not None and output is not None  # opened as pipes
        self._commands: IO[str] = commands
        ready, _, _ = select.select([output], [], [], START_TIMEOUT)
        line = output.readline() if ready else ""
        output.close()
        if not line:
            self.close()
            raise RuntimeError(f"the virtual Teensy gave no serial port within {START_TIMEOUT} s")
        self.port = line.strip()

    def unplug(self) -> None:
        """Pull the USB cable: the serial port fails, the firmware goes on without heartbeat."""
        self._commands.write("unplug\n")
        self._commands.flush()

    def close(self) -> None:
        """Stop the program: it ends with its standard input."""
        # a program already stopped (RESET_TEENSY) may leave an unsent command
        with contextlib.suppress(BrokenPipeError):
            self._commands.close()
        try:
            self._process.wait(STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
