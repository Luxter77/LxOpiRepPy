import ctypes
import os
import platform


def restrict_current_process_priority():
    os.setpriority(os.PRIO_PROCESS, 0, 19) # pyright: ignore[reportAttributeAccessIssue]

    arch = platform.machine()
    syscall_numbers = { "x86_64": 251, "aarch64": 30, "i386": 289, "i686": 289 }

    sys_ioprio_set = syscall_numbers.get(arch)

    if sys_ioprio_set is not None:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)

        IOPRIO_WHO_PROCESS = 1
        IOPRIO_CLASS_BE = 2
        IOPRIO_LEVEL_LOWEST = 7
        
        ioprio = (IOPRIO_CLASS_BE << 13) | IOPRIO_LEVEL_LOWEST # what

        if libc.syscall(sys_ioprio_set, IOPRIO_WHO_PROCESS, 0, ioprio) != 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err))


    available_cores = os.sched_getaffinity(0) # pyright: ignore[reportAttributeAccessIssue]
    target_cores = available_cores - {0, 1}
    if target_cores:
        os.sched_setaffinity(0, target_cores) # pyright: ignore[reportAttributeAccessIssue]
    else:
        raise RuntimeError("System does not have more than 2 logical cores to exclude.")
