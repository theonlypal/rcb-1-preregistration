"""Bounded proposal worker. The only writable destinations are inherited output pipes."""
import ctypes
import json
import os
import resource
import sys


def confine():
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.platform == "darwin":
        lib = ctypes.CDLL("/usr/lib/libsandbox.dylib")
        init = lib.sandbox_init
        init.argtypes = [ctypes.c_char_p, ctypes.c_uint64, ctypes.POINTER(ctypes.c_char_p)]
        error = ctypes.c_char_p()
        if init(b"(version 1)(deny default)", 0, ctypes.byref(error)) != 0:
            raise RuntimeError("failed to enter macOS sandbox")
        return "darwin-deny-default"
    if sys.platform == "linux":
        # Resolve the standard Linux library before installing the confinement filter.
        lib = ctypes.CDLL("libseccomp.so.2")
        lib.seccomp_init.argtypes = [ctypes.c_uint32]
        lib.seccomp_init.restype = ctypes.c_void_p
        lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
        lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
        lib.seccomp_load.argtypes = [ctypes.c_void_p]
        libc = ctypes.CDLL(None)
        if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
            raise RuntimeError("cannot set no_new_privs")
        ctx = lib.seccomp_init(0x00050001)  # return EPERM for any other syscall
        if not ctx:
            raise RuntimeError("cannot create seccomp filter")
        for name in (b"write", b"exit", b"exit_group", b"brk", b"mmap", b"mmap2",
                     b"munmap", b"mremap", b"rt_sigreturn", b"getpid", b"clock_gettime",
                     b"futex", b"close"):
            nr = lib.seccomp_syscall_resolve_name(name)
            if nr >= 0 and lib.seccomp_rule_add(ctx, 0x7fff0000, nr, 0) != 0:
                raise RuntimeError("cannot configure seccomp rule")
        if lib.seccomp_load(ctx) != 0:
            raise RuntimeError("cannot install seccomp filter")
        return "linux-seccomp-deny-default"
    raise RuntimeError("unsupported worker confinement platform")


def emit(message):
    os.write(1, (json.dumps(message, sort_keys=True, separators=(",", ":")) + "\n").encode())


def main():
    # Read only fixed dispatcher-generated fixture data; never execute a model's text.
    raw = sys.stdin.buffer.read(32769)
    if len(raw) > 32768:
        raise ValueError("input limit")
    task = json.loads(raw)
    pid = os.getpid()
    protection = confine()
    info = {"nonce": task["nonce"], "slot": task["slot"], "pid": pid}
    emit(dict(info, event="worker_started", confinement=protection))
    component = task["component"]
    if component not in ("fault-localization", "patch-generation"):
        raise ValueError("component")
    for case in task["fixtures"]:
        if case["diagnostic"] in task["table"]:
            continue
        scale, offset = case["program"]["scale"], case["program"]["offset"]
        # The frozen toy programs should implement y = 2*x + 3.
        if scale != 2 and offset == 3:
            fault, repair = "scale.factor", "set-scale-2"
        elif offset != 3 and scale == 2:
            fault, repair = "bias.offset", "set-offset-3"
        else:
            raise ValueError("ambiguous or absent defect")
        edit = {"op": "add", "component": component, "diagnostic": case["diagnostic"],
                "decision": fault if component == "fault-localization" else repair}
        emit(dict(info, event="proposal", fixture=case["id"], candidate=edit))
        return
    raise ValueError("no remaining fixture")


if __name__ == "__main__":
    main()
