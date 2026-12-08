# Temporary Steam Input test

This is an isolated experiment, not part of the bootable image. The artifact
contains the release build of Extest 1.0.5 from the pinned upstream commit
f4455a815faf3b366fff149a9dcf3ff194e0b879, both ELF architectures, and a launcher.

Download and unzip the extest-test artifact into your home directory. Start
Steam normally in Tessel, then run `bash test-steam.sh` from the extracted
directory in a local Tessel terminal. The script selects the architecture
of the current Steam process, checks access to the library and uinput in
the sandbox, and asks before restarting Steam for a single test invocation.

No device permissions, groups, persistent environment, desktop launchers,
or Game Mode configuration are changed. LD_PRELOAD can be inherited by
Steam subprocesses during this test. If Steam fails to start or a game
misbehaves, exit Steam and launch it normally. Do not run as root.

Check `sudo libinput debug-events` from SSH while using the controller.
A working Extest should expose an input device named "extest fake device".
