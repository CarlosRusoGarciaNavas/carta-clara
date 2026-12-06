"""Child process that parses one PDF under a memory limit: `python -m carta_clara.pdf_worker`.

A small PDF can expand to gigabytes or keep the parser busy for minutes, so `ingest.from_pdf`
runs this module in a separate process and kills it when its time is over. The PDF arrives
through stdin and the answer (JSON) leaves through stdout: the letter never touches the disk.
Nothing is logged here; failures are described without exception messages, which may quote
the letter.

Only the standard library is imported at module level: the memory limit must be set before
loading the parser.
"""

import json
import os
import sys

OUT_OF_MEMORY_EXIT_CODE = 86
"""Exit code when the memory limit is hit: answering in JSON would need more memory."""


def limit_memory(max_bytes: int) -> None:
    """Cap the memory of this process. Raises `OSError` or `ValueError` if it cannot be set.

    macOS does not reliably enforce the limit; it is not a deployment target.
    """
    if sys.platform == "win32":
        _limit_memory_windows(max_bytes)
    else:
        import resource

        # A core dump would write the letter to disk.
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_AS, (max_bytes, max_bytes))


def _limit_memory_windows(max_bytes: int) -> None:
    """Put this process in a job object with a memory limit (there is no `setrlimit`)."""
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    limit_process_memory = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    extended_limit_information = 9  # JobObjectExtendedLimitInformation

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    limits = ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = limit_process_memory
    limits.ProcessMemoryLimit = max_bytes
    job = kernel32.CreateJobObjectW(None, None)
    if (
        not job
        or not kernel32.SetInformationJobObject(
            job, extended_limit_information, ctypes.byref(limits), ctypes.sizeof(limits)
        )
        or not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess())
    ):
        raise ctypes.WinError(ctypes.get_last_error())


def answer(data: bytes, limits: dict[str, int]) -> dict[str, object]:
    """Parse the PDF and describe the outcome: `document`, `error` or `unexpected`.

    `MemoryError` propagates.
    """
    from carta_clara.ingest import IngestError, IngestLimits, parse_pdf
    from carta_clara.logs import locations

    try:
        document = parse_pdf(data, IngestLimits(**limits))
    except IngestError as exc:
        # The attributes of these errors are numbers, named as the arguments that build them.
        return {"error": type(exc).__name__, "details": vars(exc)}
    except MemoryError:
        raise
    except Exception as exc:
        return {"unexpected": type(exc).__name__, "stack": locations(exc)}
    return {"document": document.model_dump(mode="json")}


def main() -> None:
    """Read the PDF from stdin and write the answer to stdout."""
    limits = json.loads(sys.argv[1])
    limit_memory(limits["max_pdf_memory_bytes"])
    try:
        output = json.dumps(answer(sys.stdin.buffer.read(), limits)).encode()
    except MemoryError:
        os._exit(OUT_OF_MEMORY_EXIT_CODE)  # at once: a normal exit may need memory
    sys.stdout.buffer.write(output)


if __name__ == "__main__":
    main()
